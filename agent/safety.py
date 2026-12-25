"""Esc stops everything. Delete/send-type actions need a spoken or Y/N confirmation."""
from __future__ import annotations

import os
import threading
import winsound
from typing import Callable

import keyboard

from . import config


class Stopped(Exception):
    """Raised when the user pressed Esc."""


# ---- what was said while a confirmation question was open
_YES_WORDS = {"yes", "yeah", "yep", "confirm", "go", "ahead"}
_NO_WORDS = {"no", "nope", "cancel", "stop", "don't", "dont"}
_FILLER = {"please", "um", "uh", "hmm", "ah", "er", "oh"}


def classify_answer(text: str, speech_ms: float) -> tuple[str, str]:
    """Returns (kind, command_text). kind is:
    'yes'      only yes-words: the ONLY thing that approves
    'no'       only no-words
    'command'  a clear new command (>= 2 words, normal length, no yes-word); a leading
               "no"/"cancel" is dropped ("no, open calculator" -> "open calculator")
    'unclear'  anything else, e.g. noise, one odd word, or "yes" mixed with other words.
               Unclear speech approves nothing and starts nothing."""
    words = [w for w in text.lower().replace(",", " ").split() if w not in _FILLER]
    if not words:
        return "unclear", ""
    if set(words) <= _YES_WORDS and ("go" not in words or "ahead" in words) and set(words) != {"ahead"}:
        return "yes", ""
    if set(words) <= _NO_WORDS:
        return "no", ""
    rest = list(words)
    while rest and rest[0] in _NO_WORDS:
        rest.pop(0)
    command = " ".join(rest)
    if (len(rest) >= 2 and not set(rest) & {"yes", "yeah", "yep", "confirm"}
            and speech_ms >= config.MIN_SPEECH_MS and len(command) >= config.MIN_TRANSCRIPT_CHARS):
        return "command", command
    return "unclear", ""


class Safety:
    def __init__(self, auto_answer: bool | None = None, auto_ask: bool | None = None):
        self.stop = threading.Event()
        self.auto_answer = auto_answer   # for risky steps: delete, send, terminal, Enter
        self.auto_ask = auto_ask         # for "Did you mean ...?" questions (benchmark only)
        # callable(done_event) -> True / False / None ; set by the app when a mic is available
        self.voice_confirm: Callable[[threading.Event], bool | None] | None = None
        keyboard.add_hotkey("esc", self._on_esc)

    def _on_esc(self):
        if self.stop.is_set():
            return
        self.stop.set()
        print("\n[ESC] Stopping everything.", flush=True)
        t = threading.Timer(config.HARD_STOP_S, self._hard_exit)
        t.daemon = True  # if we exit cleanly first, this never fires
        t.start()

    @staticmethod
    def _hard_exit():
        print("[ESC] Forced exit (a step did not stop in time).", flush=True)
        os._exit(130)

    def check(self):
        if self.stop.is_set():
            raise Stopped()

    def sleep(self, seconds: float):
        if self.stop.wait(seconds):
            raise Stopped()

    def confirm(self, what: str, kind: str = "risk", cancelled: Callable[[], bool] | None = None) -> bool:
        """kind 'risk' = delete/send/terminal/Enter; kind 'ask' = the planner checking what you meant.
        If cancelled() becomes True (a newer command arrived), the question ends at once with no."""
        cancelled = cancelled or (lambda: False)
        if cancelled():
            return False
        print(f"\n[{'QUESTION' if kind == 'ask' else 'CONFIRM'}] {what if kind == 'ask' else 'About to: ' + what}\n"
              f'  Say "yes" or press Y to go ahead. Say "no" or press N to cancel. '
              f"(No answer in {config.CONFIRM_TIMEOUT_S:.0f}s = cancel.)", flush=True)
        try:
            winsound.MessageBeep()
        except RuntimeError:
            pass
        auto = self.auto_ask if kind == "ask" else self.auto_answer
        if kind == "ask" and auto is None:
            auto = self.auto_answer
        if callable(auto):  # benchmark: decide per question (yes only if it is about the task)
            auto = bool(auto(what))
        if auto is not None:
            print(f"  (automatic answer: {'yes' if auto else 'no'})")
            return auto

        answer: dict[str, bool | None] = {"v": None}
        done = threading.Event()

        def decide(v: bool | None):
            if v is not None and answer["v"] is None:
                answer["v"] = v
                done.set()

        hooks = [keyboard.add_hotkey("y", lambda: decide(True), suppress=True),
                 keyboard.add_hotkey("n", lambda: decide(False), suppress=True)]
        if self.voice_confirm is not None:
            threading.Thread(target=lambda: decide(self.voice_confirm(done)), daemon=True).start()
        try:
            waited = 0.0
            while not done.is_set() and waited < config.CONFIRM_TIMEOUT_S:
                self.check()
                if cancelled():
                    print("  -> question dropped: a newer command arrived", flush=True)
                    return False
                done.wait(0.05)
                waited += 0.05
        finally:
            done.set()  # tells the voice thread to give up
            for h in hooks:
                keyboard.remove_hotkey(h)
        ok = answer["v"] is True
        print("  -> confirmed" if ok else "  -> cancelled", flush=True)
        return ok
