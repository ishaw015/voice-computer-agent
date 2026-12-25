"""Turns planned actions into mouse and keyboard input.

Before every input it checks that the target is unchanged, and before a risky
step (delete, send, ...) it asks for confirmation.
"""
from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from typing import Callable, Iterable

import pyautogui
import pyperclip
import uiautomation as auto

from . import config, uia
from .safety import Safety
from .timing import Trace
from .watcher import Frame, grab, patch_diff

pyautogui.PAUSE = 0          # pyautogui waits 0.1 s after every call by default
pyautogui.FAILSAFE = True    # slam the mouse into a screen corner to abort
_RISKY = re.compile(config.RISKY_WORDS, re.I)
_EXPLICIT_ENTER = re.compile(config.EXPLICIT_ENTER, re.I)
_TERMINAL_WORDS = re.compile(config.TERMINAL_WORDS, re.I)
_CHAT_WORDS = re.compile(config.CHAT_WORDS, re.I)
_TERMINAL_APP = re.compile(config.TERMINAL_APP_WORDS, re.I)


# ------------------------------------------------------------------ where would input go?
def process_name(pid: int) -> str:
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "?"
    try:
        buf, n = ctypes.create_unicode_buffer(512), ctypes.c_ulong(512)
        k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        k.CloseHandle(h)


def foreground_process() -> str:
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(uia.foreground_hwnd()), ctypes.byref(pid))
    return process_name(pid.value)


def target_context(el: uia.Element | None) -> tuple[str, str]:
    """Classify where keyboard input would land: 'terminal', 'chat', 'other' or 'unknown'.

    Looks at the target element (or the focused one), its parents' names, its process
    and the foreground window title. Checked right before typing, not at planning time.
    """
    try:
        c = el.control if el is not None else auto.GetFocusedControl()
        if c is None:
            return "unknown", "nothing has keyboard focus"
        names, node = [], c
        for _ in range(8):
            if node is None:
                break
            names.append(node.Name or "")
            node = node.GetParentControl()
        proc = process_name(c.ProcessId)
        fg = auto.GetForegroundControl()
        title = (fg.Name or "") if fg is not None else ""
    except Exception as e:
        return "unknown", f"could not inspect target ({e.__class__.__name__})"
    text = " | ".join(names + [title])
    where = f'{proc} "{(names[0] or title)[:40]}"'
    if proc in config.TERMINAL_PROCESSES or _TERMINAL_WORDS.search(text):
        return "terminal", where
    if proc in config.CHAT_PROCESSES or _CHAT_WORDS.search(text):
        return "chat", where
    return "other", where


def presses_enter(act: dict) -> bool:
    if act.get("a") == "type":
        return bool(act.get("enter"))
    if act.get("a") == "key":
        return any(k.strip().lower() in ("enter", "return") for k in str(act.get("keys", "")).split("+"))
    return False
_VALID_KEYS = set(pyautogui.KEYBOARD_KEYS)
_KEY_ALIASES = {"control": "ctrl", "windows": "win", "return": "enter", "del": "delete",
                "page up": "pageup", "page down": "pagedown", "spacebar": "space"}
_TARGETED = {"click", "double_click", "right_click"}


class ActionError(Exception):
    pass


class Cancelled(ActionError):
    """A newer command arrived: stop before doing anything else."""


def _keys(spec: str) -> list[str]:
    keys = [_KEY_ALIASES.get(k.strip().lower(), k.strip().lower()) for k in str(spec).split("+")]
    if any(k in ("esc", "escape") for k in keys):
        raise ActionError("the agent may not press Esc (it is the user's stop key)")
    bad = [k for k in keys if k not in _VALID_KEYS]
    if bad or not keys:
        raise ActionError(f"unknown key(s): {bad or spec}")
    return keys


def describe(act: dict, el: uia.Element | None) -> str:
    a = act.get("a")
    target = f' "{el.name}"' if el else ""
    if a == "type":
        return f'type "{act.get("text", "")}"{" into" + target if el else ""}' + (" and press Enter" if act.get("enter") else "")
    if a == "key":
        return f"press {act.get('keys')}"
    if a == "open":
        kind = " (a terminal: what is typed there can run as a command)" if _TERMINAL_APP.search(str(act.get("app", ""))) else ""
        return f"open {act.get('app')}{kind}"
    if a == "click_xy":
        where = f" = screen {act['_pt'][0]},{act['_pt'][1]}" if "_pt" in act else ""
        return (f"click at {act.get('x')},{act.get('y')} of 1000 in the screenshot{where}"
                f' in "{act.get("_window", "?")}" (no accessible name: chosen from pixels only)')
    return f"{a}{target}"


def screenshot_point(act: dict, shot: tuple[int, int, int, int] | None) -> tuple[int, int] | None:
    """Convert click_xy's 0-1000 coordinates to a screen pixel inside the screenshot that was
    sent (shot = left, top, width, height). None if there was no screenshot or the point is outside it."""
    if shot is None:
        return None
    try:
        x, y = float(act["x"]), float(act["y"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0 <= x <= 1000 and 0 <= y <= 1000):
        return None
    left, top, w, h = shot
    return left + min(int(x * w / 1000), w - 1), top + min(int(y * h / 1000), h - 1)


class Executor:
    def __init__(self, safety: Safety):
        self.safety = safety
        self._tl = threading.local()  # the running command's cancel check (per executor thread)

    # ------------------------------------------------------------ cancellation
    def _cancelled(self) -> bool:
        fn = getattr(self._tl, "cancelled", None)
        return bool(fn and fn())

    def _stop_if_cancelled(self) -> None:
        if self._cancelled():
            raise Cancelled("cancelled: newer instruction")

    def _sleep(self, seconds: float) -> None:
        """Like safety.sleep, but a newer command also ends it (Esc still stops everything)."""
        end = time.perf_counter() + seconds
        while (left := end - time.perf_counter()) > 0:
            self.safety.sleep(min(0.05, left))
            self._stop_if_cancelled()

    def _confirm(self, what: str, kind: str = "risk") -> bool:
        ok = self.safety.confirm(what, kind=kind, cancelled=self._cancelled)
        if not ok:
            self._stop_if_cancelled()  # dropped because of a newer command, not a "no"
        return ok

    # ------------------------------------------------------------ checks
    @staticmethod
    def _looks_risky(act: dict, el: uia.Element | None) -> bool:
        if el is not None and _RISKY.search(el.name):
            return True
        if act.get("a") == "open" and _TERMINAL_APP.search(str(act.get("app", ""))):
            return True  # opening a terminal: whatever gets typed next could run as a command
        if act.get("a") == "key":
            return "+".join(k.strip().lower() for k in str(act.get("keys", "")).split("+")) in config.RISKY_KEYS
        return False

    @staticmethod
    def _verify(el: uia.Element) -> tuple[bool, str]:
        return uia.with_timeout(lambda: uia.verify(el), config.UIA_CALL_TIMEOUT_S,
                                (False, f"target check timed out after {config.UIA_CALL_TIMEOUT_S:.0f}s"))

    def _check_target(self, act: dict, el: uia.Element | None, frame: Frame | None,
                      snap: uia.Snapshot) -> tuple[bool, str, uia.Element | None]:
        """Returns (ok, reason, element to use). The element differs from `el` only when the
        target moved and was found again (same name and type, exactly one match, re-verified)."""
        a = act.get("a")
        if a in _TARGETED or (el is not None and a in ("type", "scroll")):
            if el is None:
                return False, f"unknown element id {act.get('id')}", el
            ok, why = self._verify(el)
            if ok or not why.startswith(uia.REFINDABLE):
                return ok, why, el  # renamed, disabled, covered...: refuse, don't search
            new, how = uia.with_timeout(lambda: uia.refind(el), config.UIA_CALL_TIMEOUT_S,
                                        (None, "search timed out"))
            if new is None:
                return False, f"{why}; not found again: {how}", el
            ok2, why2 = self._verify(new)
            if not ok2:
                return False, f"{why}; found again but {why2}", el
            return True, how, new
        if a == "click_xy":
            if "_pt" not in act:
                return False, "point is outside the screenshot", el
            x, y = act["_pt"]
            # the screenshot only describes the window it was taken of, where it was
            if uia.foreground_hwnd() != snap.hwnd:
                return False, "foreground window changed since the screenshot", el
            rect = uia.with_timeout(lambda: uia.window_rect(snap.hwnd), config.UIA_CALL_TIMEOUT_S, None)
            if rect is None:
                return False, "could not read the window position", el
            if any(abs(p - q) > config.RECT_TOLERANCE_PX for p, q in zip(rect, snap.rect)):
                return False, f"window moved or resized {snap.rect} -> {rect}", el
            if frame is None:
                return False, "no reference frame to compare pixels with", el
            box = (x - 12, y - 12, x + 12, y + 12)
            diff = patch_diff(frame.crop(*box), grab(box))
            if diff > config.PIXEL_DIFF_MAX:
                return False, f"screen changed at target (diff {diff:.0f})", el
        return True, "ok", el

    # ------------------------------------------------------------ run
    def run(self, actions: Iterable[dict], instruction: str, snap: uia.Snapshot,
            frame: Frame | None, trace: Trace, shot: tuple[int, int, int, int] | None = None,
            cancelled: Callable[[], bool] | None = None) -> list[dict]:
        """Execute actions in order. `actions` may be a live stream (the pipeline passes a
        generator), so each action runs as soon as it arrives. `shot` = (left, top, width,
        height) of the screenshot sent to Gemini, if one was sent."""
        self._tl.cancelled = cancelled
        try:
            return self._run(actions, instruction, snap, frame, trace, shot)
        finally:
            self._tl.cancelled = None

    def _run(self, actions, instruction, snap, frame, trace, shot) -> list[dict]:
        results: list[dict] = []
        confirmed = False
        terminal_ok = False
        instruction_risky = bool(_RISKY.search(instruction))
        enter_said = bool(_EXPLICIT_ENTER.search(instruction))
        act: dict = {}
        try:
            for act in actions:
                self.safety.check()
                self._stop_if_cancelled()
                a = act.get("a")
                if a == "ask":
                    # The planner was unsure what was said. A yes here confirms the interpretation
                    # only; a risky step after it still gets its own confirmation below.
                    trace.mark("ask_asked")
                    question = str(act.get("say") or "Did I understand you correctly?")
                    trace.info["asked"] = question
                    if not self._confirm(question, kind="ask"):
                        trace.info["ask"] = "declined"
                        results.append({"a": a, "ok": False, "why": "user said no to: " + question})
                        break
                    trace.info["ask"] = "accepted"
                    trace.mark("ask_done")
                    results.append({"a": a, "ok": True, "say": question})
                    continue
                if a in ("none", "done"):
                    if act.get("say"):
                        print(f"  agent: {act['say']}")
                    results.append({"a": a, "ok": True, "say": act.get("say", "")})
                    continue
                el = snap.by_id(act["id"]) if "id" in act else None
                if "id" in act and el is None:
                    results.append({"a": a, "ok": False, "why": f"unknown element id {act['id']}"})
                    print(f"  ! skipped {a}: unknown element id {act['id']}")
                    break
                if a == "click_xy":
                    pt = screenshot_point(act, shot)
                    if pt is None:
                        why = "no screenshot was sent" if shot is None else f"point {act.get('x')},{act.get('y')} is outside the screenshot (0-1000)"
                        results.append({"a": a, "ok": False, "why": why})
                        print(f"  ! not clicking: {why}")
                        break
                    act = {**act, "_pt": pt, "_window": snap.title}
                what = describe(act, el)
                if a == "click_xy":
                    # A pixel-only target has no name we can check for "delete"/"send": ask every time.
                    # This yes covers this click only, not later risky steps.
                    trace.mark("confirm_asked")
                    if not self._confirm(what):
                        trace.info["confirm"] = "declined (screenshot click)"
                        results.append({"a": a, "ok": False, "why": "user declined screenshot click"})
                        break
                    trace.info["confirm"] = "accepted (screenshot click)"
                    trace.mark("confirm_done")
                elif not confirmed and (act.get("risky") or instruction_risky or self._looks_risky(act, el)):
                    trace.mark("confirm_asked")
                    if not self._confirm(what):
                        trace.info["confirm"] = "declined"
                        results.append({"a": a, "ok": False, "why": "user declined"})
                        break
                    confirmed = True
                    trace.info["confirm"] = "accepted"
                    trace.mark("confirm_done")
                ok, why, found = self._check_target(act, el, frame, snap)  # after confirming: the screen may have changed
                if not ok:  # the screen is not what the plan assumed: stop the chain
                    results.append({"a": a, "ok": False, "why": why})
                    print(f"  ! not doing '{what}': {why}")
                    break
                if found is not el:  # the target moved and was found again
                    trace.info.setdefault("refound", []).append({"id": el.id, "name": el.name,
                                                                 "from": list(el.rect), "to": list(found.rect)})
                    print(f'  (target "{el.name}" moved; {why})')
                    el = found
                    what = describe(act, el)
                    if act.get("risky") or instruction_risky or self._looks_risky(act, el):
                        # whatever was confirmed was about the old place: ask again, even if confirmed before
                        trace.mark("confirm_asked")
                        if not self._confirm(f"{what} (it moved: {why})"):
                            trace.info["confirm"] = "declined (moved target)"
                            results.append({"a": a, "ok": False, "why": "user declined moved target"})
                            break
                        trace.info["confirm"] = "accepted (moved target)"
                        trace.mark("confirm_done")
                        ok, why = self._verify(el)  # the screen may have changed again while asking
                        if not ok:
                            results.append({"a": a, "ok": False, "why": f"moved target changed while confirming: {why}"})
                            print(f"  ! not doing '{what}': {why}")
                            break
                if a in ("type", "key"):
                    act, blocked = self._keyboard_guard(act, el, enter_said, terminal_ok, confirmed, trace)
                    if blocked:
                        results.append({"a": a, "ok": False, "why": blocked})
                        break
                    terminal_ok = terminal_ok or trace.info.get("target_kind") == "terminal"
                    confirmed = confirmed or trace.info.get("enter_confirmed", False)
                    what = describe(act, el)
                self._stop_if_cancelled()  # last check: checks and questions above take time
                trace.mark("target_verified")
                trace.mark("first_action")
                try:
                    self._do(act, el)
                except Cancelled:
                    raise
                except ActionError as e:
                    results.append({"a": a, "ok": False, "why": str(e)})
                    print(f"  ! {what}: {e}")
                    break
                results.append({"a": a, "ok": True, **({"screen_pt": list(act["_pt"])} if "_pt" in act else {})})
                print(f"  did: {what}")
        except Cancelled as e:
            results.append({"a": act.get("a"), "ok": False, "why": str(e)})
            print("  (cancelled: a newer instruction arrived)")
        trace.mark("done")
        return results

    def _keyboard_guard(self, act: dict, el: uia.Element | None, enter_said: bool,
                        terminal_ok: bool, confirmed: bool, trace: Trace) -> tuple[dict, str | None]:
        """Safety rules for typing and key presses. Returns (possibly changed action, reason if blocked).

        1. Enter only if the user said "enter". Otherwise an Enter the planner added is removed
           (type) or the key press is refused (key).
        2. Typing or keys into a terminal need confirmation.
        3. Enter in a chat or email window (or an unidentifiable one) counts as "send": confirm.
        """
        act = dict(act)
        if presses_enter(act) and not enter_said:
            if act["a"] == "type":
                act["enter"] = False
                print('  (removed Enter: you did not say "enter")')
                trace.info["enter_removed"] = True
            else:
                print(f'  ! not pressing {act.get("keys")}: you did not say "enter"')
                return act, 'Enter refused: the instruction did not say "enter"'
        timed_out = ("timeout", f"target inspection timed out after {config.UIA_CALL_TIMEOUT_S:.0f}s")
        kind, where = uia.with_timeout(lambda: target_context(el), config.UIA_CALL_TIMEOUT_S, timed_out)
        trace.info["target_kind"] = kind
        if kind == "timeout":  # can't tell where keystrokes would go: don't type
            print(f"  ! {where}; not typing")
            return act, where
        what = describe(act, el)
        if kind == "terminal" and not terminal_ok:
            trace.mark("confirm_asked")
            if not self._confirm(f"{what} INTO A TERMINAL ({where}). Text typed there can run as a command."):
                trace.info["confirm"] = "declined (terminal)"
                return act, f"user declined typing into terminal {where}"
            trace.info["confirm"] = "accepted (terminal)"
            trace.mark("confirm_done")
        if presses_enter(act) and kind in ("chat", "unknown") and not confirmed:
            trace.mark("confirm_asked")
            if not self._confirm(f"{what} in {where}. Enter here may SEND it."):
                trace.info["confirm"] = "declined (enter = send)"
                return act, f"user declined Enter in {where}"
            trace.info["confirm"] = "accepted (enter = send)"
            trace.info["enter_confirmed"] = True
            trace.mark("confirm_done")
        if trace.info.get("confirm", "").startswith("accepted"):
            # the user may have switched windows while we asked
            kind2, where2 = uia.with_timeout(lambda: target_context(el), config.UIA_CALL_TIMEOUT_S, timed_out)
            if (kind2, where2) != (kind, where):
                return act, f"target changed while confirming ({where} -> {where2})"
        return act, None

    def _type(self, text: str):
        # Line breaks or tabs typed into a terminal act like Enter/Tab: never type them.
        text = re.sub(r"[\r\n\t\x00-\x1f]+", " ", text).strip()
        if text.isascii() and len(text) <= 40:
            pyautogui.write(text)
        else:  # long or non-English text: paste it (replaces the clipboard)
            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")

    def _do(self, act: dict, el: uia.Element | None):
        a = act.get("a")
        if a in _TARGETED:
            fn = {"click": pyautogui.click, "double_click": pyautogui.doubleClick,
                  "right_click": pyautogui.rightClick}[a]
            fn(*el.center)
        elif a == "click_xy":
            pyautogui.click(*act["_pt"])  # converted and checked in run()
        elif a == "type":
            if el is not None:
                pyautogui.click(*el.center)
            self._type(str(act.get("text", "")))
            if act.get("enter"):
                pyautogui.press("enter")
        elif a == "key":
            pyautogui.hotkey(*_keys(act.get("keys", "")))
        elif a == "open":
            self._open_app(str(act.get("app", "")), act.get("_shortcut"))
        elif a == "scroll":
            if el is not None:
                pyautogui.moveTo(*el.center)
            clicks = max(1, min(int(act.get("amount", 3)), 20))
            # on Windows pyautogui sends raw wheel units; one notch = 120
            pyautogui.scroll((-clicks if act.get("dir", "down") == "down" else clicks) * 120)
        elif a == "wait":
            self._sleep(min(int(act.get("ms", 500)), 3000) / 1000)
        else:
            raise ActionError(f"unknown action '{a}'")

    def _open_app(self, name: str, shortcut: str | None = None):
        if not name.strip():
            raise ActionError("no app name")
        before_handle = uia.foreground_hwnd()
        target = config.LAUNCH.get(" ".join(name.lower().split()))
        if shortcut is not None:
            # Only a Start-menu shortcut the local fast path chose from its safe list (never one
            # named uninstall/remove/reset/repair...). Any other path is refused.
            from agent import fastpath
            if fastpath.shortcut_path(name) != shortcut:
                raise ActionError("shortcut is not in the local safe list; not opened")
            target = shortcut
        launched = False
        if target:  # known app: start it directly, no keystrokes at all
            try:
                os.startfile(target)
                launched = True
            except OSError:
                pass  # e.g. not installed under that name: fall back to Start search
        if not launched:
            # Start search types the name and presses Enter. If Start did not open, that text
            # and Enter would go to whatever window has focus (a terminal!), so check first.
            pyautogui.press("win")
            try:
                self._sleep(config.START_MENU_WAIT_S)
                if foreground_process() not in config.START_PROCESSES:
                    raise ActionError(f"Start menu did not open (front: {foreground_process()}); typed nothing")
                self._type(name)
                self._sleep(config.SEARCH_RESULTS_WAIT_S)
                if foreground_process() not in config.START_PROCESSES:
                    raise ActionError("Start menu lost focus; did not press Enter")
                self._stop_if_cancelled()
            except Cancelled:
                # never press Enter for a cancelled command; close Start again (Win toggles it, Esc is the user's)
                if foreground_process() in config.START_PROCESSES:
                    pyautogui.press("win")
                raise
            pyautogui.press("enter")
        waited = 0.0
        while waited < config.APP_OPEN_TIMEOUT_S:  # wait for the new window (not counted as latency)
            self._sleep(0.1)  # a newer command stops the waiting (the app may still open)
            waited += 0.1
            if uia.foreground_hwnd() != before_handle and foreground_process() not in config.START_PROCESSES:
                return
        raise ActionError(f"{name} did not come to the front within {config.APP_OPEN_TIMEOUT_S:.0f}s")
