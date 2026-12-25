"""Local fast path, version 2 (pipeline only; the sequential baseline never uses it).

Parses the FINAL transcript only. It returns actions only when every check passes;
otherwise it returns None and the command goes to Gemini. Every action it returns still
goes through the same Executor, so every normal safety check (target verification,
Enter rules, risky-action confirmation, terminals) still applies.

Handled locally:
  open/launch/start/run X     X = a known app, or a Start-menu shortcut name read from disk
  click/press/tap/hit/select/choose [on] X [button|tab|link|menu|checkbox|box|item]
                              X = the name of exactly one element in the current UI snapshot
  scroll up/down [a bit|a little|a lot|more|N times], page up/down
  press K[+K...] [key]        K = key names the executor accepts (control s, alt tab, ...)
  type/write X                (as in version 1)
  a few fixed phrases         copy, paste, undo, save, ... (as in version 1, matched exactly)

Sent to Gemini instead: "and"/"then", pronouns, positions, ordinals, unknown leftover
words, risky words, weak or close matches, duplicate names, a cut-short snapshot.
"""
from __future__ import annotations

import difflib
import os
import re
from pathlib import Path

from agent import config

# ------------------------------------------------------------------ thresholds (set before testing)
NAME_MIN = 0.85     # fuzzy match needed when the name is not spoken exactly
MARGIN = 0.10       # best match must beat a different runner-up by this much

# ------------------------------------------------------------------ vocab
FILLER = {"please", "now", "the", "a", "an"}
# Words that make a command depend on context or contain more than one step.
CONTEXT_WORDS = {
    "and", "then", "also", "after", "before", "it", "that", "this", "these", "those", "them", "its",
    "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
    "last", "next", "previous", "other", "another", "above", "below", "under", "over", "beside",
    "near", "left", "right", "top", "bottom", "middle", "between", "same",
}
# Never locally: anything that uninstalls, removes, resets or repairs (user rule), plus other
# destructive or closing words. Checked on the transcript, element names and shortcut names.
NEVER_LOCAL = re.compile(
    r"\b(uninstall\w*|remov\w*|reset\w*|repair\w*|delet\w*|eras\w*|wip\w*|format\w*|recover\w*|"
    r"restor\w*|clean\w*|clear\w*|empty|discard\w*|close\w*|exit|quit|shut\w*|restart\w*|"
    r"sign out|log out|logout|sign off)\b", re.I)

APPS = {  # spoken name -> app name passed to the executor (resolved by config.LAUNCH)
    "notepad": "notepad", "calculator": "calculator", "calc": "calculator", "settings": "settings",
    "paint": "paint", "file explorer": "file explorer", "explorer": "file explorer",
    "edge": "microsoft edge", "microsoft edge": "microsoft edge", "chrome": "google chrome",
    "google chrome": "google chrome", "word": "word", "excel": "excel",
    "command prompt": "command prompt", "terminal": "terminal", "task manager": "task manager",
    "snipping tool": "snipping tool", "camera": "camera", "clock": "clock", "photos": "photos",
    "control panel": "control panel",
}
KEY_PHRASES = {  # exact phrases (after filler words are removed)
    "select all": "ctrl+a", "copy": "ctrl+c", "copy that": "ctrl+c", "paste": "ctrl+v",
    "undo": "ctrl+z", "redo": "ctrl+y", "save": "ctrl+s", "save file": "ctrl+s",
    "new tab": "ctrl+t", "go back": "alt+left", "show desktop": "win+d",
    "switch window": "alt+tab", "open start menu": "win", "start menu": "win",
    "click start button": "win", "press start button": "win",
}
# Spoken key words -> executor key names. Single letters a-z are added below.
KEY_WORDS = {
    "control": "ctrl", "ctrl": "ctrl", "shift": "shift", "alt": "alt", "windows": "win", "win": "win",
    "tab": "tab", "enter": "enter", "space": "space", "home": "home", "end": "end",
    "up": "up", "down": "down", "left": "left", "right": "right", "insert": "insert",
    "page up": "pageup", "page down": "pagedown",
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
}
KEY_WORDS.update({c: c for c in "abcdefghijklmnopqrstuvwxyz"})
MODIFIERS = {"ctrl", "shift", "alt", "win"}
# Key combinations that close things: never local (the executor refuses Esc and confirms risky keys).
CLOSING_KEYS = {("alt", "f4"), ("ctrl", "w"), ("ctrl", "f4"), ("ctrl", "q"), ("ctrl", "shift", "w")}

TYPE_WORDS = {  # trailing word -> UI Automation control types it allows
    "button": {"ButtonControl", "SplitButtonControl"},
    "tab": {"TabItemControl"},
    "link": {"HyperlinkControl"},
    "menu": {"MenuItemControl"},
    "checkbox": {"CheckBoxControl"},
    "check box": {"CheckBoxControl"},
    "box": {"EditControl", "ComboBoxControl", "CheckBoxControl"},
    "field": {"EditControl", "ComboBoxControl"},
    "item": {"ListItemControl", "TreeItemControl", "MenuItemControl", "DataItemControl"},
}
CLICK_VERBS = ("click", "press", "tap", "hit", "select", "choose")
SCROLL_AMOUNTS = {"": 5, "a bit": 2, "a little": 2, "little": 2, "bit": 2, "a lot": 10, "lot": 10, "more": 5}
NUMBERS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten".split())}

# ------------------------------------------------------------------ Start-menu shortcuts
_shortcuts: dict[str, str] = {}   # normalized name -> .lnk path (only safe, unambiguous names)
_shortcut_names: dict[str, str] = {}  # normalized name -> display name


def norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower().replace("+", " plus ")).split())


def _squash(s: str) -> str:
    return s.replace(" ", "")


def load_shortcuts(names_to_paths: dict[str, str] | None = None) -> int:
    """Read Start-menu shortcut NAMES (file names of .lnk files). Tests pass a dict instead.
    Excluded: uninstall/remove/reset/repair and other destructive names, terminal-like names,
    and names that occur more than once with different paths."""
    found: dict[str, set[str]] = {}
    display: dict[str, str] = {}
    if names_to_paths is None:
        names_to_paths = {}
        roots = [Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
                 Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"]
        pairs = []
        for root in roots:
            if root.is_dir():
                pairs += [(p.stem, str(p)) for p in root.rglob("*.lnk")]
    else:
        pairs = list(names_to_paths.items())
    for name, path in pairs:
        n = norm(name)
        if not n or NEVER_LOCAL.search(n) or re.search(config.TERMINAL_APP_WORDS, n, re.I):
            continue
        found.setdefault(n, set()).add(path)
        display[n] = name
    _shortcuts.clear()
    _shortcut_names.clear()
    for n, paths in found.items():
        if len(paths) == 1:
            _shortcuts[n] = next(iter(paths))
            _shortcut_names[n] = display[n]
    return len(_shortcuts)


def shortcut_path(name: str) -> str | None:
    """The .lnk path for a shortcut the fast path chose (None if not in the safe list)."""
    return _shortcuts.get(norm(name))


# ------------------------------------------------------------------ helpers
def _strip_filler(words: list[str]) -> list[str]:
    return [w for w in words if w not in FILLER]


def _ranked(query: str, options: dict[str, str]) -> tuple[str | None, float, float, str]:
    """options: candidate key -> target. Returns (target, score, runner_up_score, why).
    target is None unless the best match is strong and clearly ahead of any DIFFERENT target."""
    if not options:
        return None, 0.0, 0.0, "nothing to match"
    exact = {t for k, t in options.items() if k == query}
    if len(exact) == 1:
        others = [difflib.SequenceMatcher(None, query, k).ratio()
                  for k, t in options.items() if t not in exact]
        return next(iter(exact)), 1.0, round(max(others, default=0.0), 2), ""
    if len(exact) > 1:
        return None, 1.0, 1.0, "same name for different targets"
    scored = sorted(((difflib.SequenceMatcher(None, query, k).ratio(), t) for k, t in options.items()),
                    reverse=True)
    best, target = scored[0]
    runner = max((s for s, t in scored[1:] if t != target), default=0.0)
    if best < NAME_MIN:
        return None, round(best, 2), round(runner, 2), "weak match"
    if best - runner < MARGIN:
        return None, round(best, 2), round(runner, 2), "close runner-up"
    return target, round(best, 2), round(runner, 2), ""


# ------------------------------------------------------------------ parsers (each returns (acts, info) or None)
def _parse_type(t: str):
    m = re.fullmatch(r"(?:please )?(?:type|write) (.+)", t)
    if m:
        return [{"a": "type", "text": m.group(1)}], {"kind": "type"}
    return None


def _parse_fixed(words: list[str]):
    phrase = " ".join(words)
    if phrase in KEY_PHRASES:
        return [{"a": "key", "keys": KEY_PHRASES[phrase]}], {"kind": "phrase", "match": phrase}
    return None


def _parse_scroll(words: list[str]):
    s = " ".join(words)
    m = re.fullmatch(r"page (up|down)", s)
    if m:
        return [{"a": "key", "keys": "page" + m.group(1)}], {"kind": "page"}
    m = re.fullmatch(r"scroll (up|down)(?: (.+))?", s)
    if not m:
        return None
    rest = m.group(2) or ""
    if rest in SCROLL_AMOUNTS:
        amount = SCROLL_AMOUNTS[rest]
    else:
        n = re.fullmatch(r"(\w+) times?", rest)
        if not n or n.group(1) not in NUMBERS or NUMBERS[n.group(1)] == 0:
            return "leftover"
        amount = min(3 * NUMBERS[n.group(1)], 20)
    return [{"a": "scroll", "dir": m.group(1), "amount": amount}], {"kind": "scroll"}


def _parse_keys(rest: list[str]) -> list[str] | None:
    """'control shift t' -> ['ctrl','shift','t']. None if any word is not a key."""
    if rest and rest[-1] == "key":
        rest = rest[:-1]
    keys, i = [], 0
    while i < len(rest):
        two = " ".join(rest[i:i + 2])
        if two in KEY_WORDS and i + 1 < len(rest):
            keys.append(KEY_WORDS[two]); i += 2
        elif rest[i] in KEY_WORDS:
            keys.append(KEY_WORDS[rest[i]]); i += 1
        else:
            return None
    if not keys or len(set(keys)) != len(keys):
        return None
    if any(k in MODIFIERS for k in keys[-1:]) and len(keys) > 1:
        return None  # "press t control": odd order, let Gemini read it
    if any(k not in MODIFIERS for k in keys[:-1]):
        return None  # two non-modifier keys ("press a b"): not one combination
    return keys


def _key_action(keys: list[str]):
    combo = "+".join(keys)
    if combo in config.RISKY_KEYS or tuple(keys) in CLOSING_KEYS:
        return None, "risky or closing key"
    if len(keys) == 1 and len(keys[0]) == 1 and keys[0].isalpha():
        return None, "single letter: probably meant to type"
    return [{"a": "key", "keys": combo}], ""


def _parse_open(words: list[str]):
    if not words or words[0] not in ("open", "launch", "start", "run"):
        return None
    rest = words[1:]
    while rest and rest[-1] in ("app", "application", "program"):
        rest = rest[:-1]
    if not rest:
        return "leftover"
    query = _squash(" ".join(rest))
    options = {_squash(k): ("app", v) for k, v in APPS.items()}
    for n in _shortcuts:
        options.setdefault(_squash(n), ("lnk", n))  # a known app wins over a shortcut of the same name
    target, score, runner, why = _ranked(query, options)
    info = {"kind": "open", "query": " ".join(rest), "score": score, "runner_up": runner}
    if target is None:
        info["handover"] = why
        return None, info
    kind, value = target
    if kind == "app":
        info["match"] = value
        return [{"a": "open", "app": value}], info
    info["match"] = _shortcut_names[value]
    return [{"a": "open", "app": _shortcut_names[value], "_shortcut": _shortcuts[value]}], info


def _parse_click(words: list[str], snap):
    if not words or words[0] not in CLICK_VERBS:
        return None
    rest = words[1:]
    if rest and rest[0] == "on":
        rest = rest[1:]
    types = None
    for tw in sorted(TYPE_WORDS, key=lambda s: -len(s.split())):
        tws = tw.split()
        if len(rest) > len(tws) and rest[-len(tws):] == tws:
            types, rest = TYPE_WORDS[tw], rest[:-len(tws)]
            break
    if not rest:
        return "leftover"
    query = " ".join(rest)
    info = {"kind": "click", "query": query, "type": sorted(types) if types else None}
    if snap is None:
        info["handover"] = "no UI snapshot"
        return None, info
    if getattr(snap, "truncated", False):
        info["handover"] = "UI snapshot cut short: cannot prove the name is unique"
        return None, info
    named = [e for e in snap.elements
             if e.name and e.name.strip() and (types is None or e.ctype in types)]
    by_name: dict[str, list] = {}
    for e in named:
        by_name.setdefault(norm(e.name), []).append(e)
    options = {n: n for n in by_name if n}
    target, score, runner, why = _ranked(query, options)
    info.update(score=score, runner_up=runner)
    if target is None:
        info["handover"] = why
        return None, info
    hits = by_name[target]
    if len(hits) != 1:
        info["handover"] = f"{len(hits)} elements named '{hits[0].name}'"
        return None, info
    el = hits[0]
    if NEVER_LOCAL.search(target) or re.search(config.RISKY_WORDS, target, re.I):
        info["handover"] = "risky element name"
        return None, info
    info.update(match=el.name, ctype=el.ctype, id=el.id)
    return [{"a": "click", "id": el.id}], info


# ------------------------------------------------------------------ entry point
def plan(text: str, snap=None) -> tuple[list[dict] | None, dict]:
    """(actions, info). actions is None when the command must go to Gemini; info says why."""
    t = norm(text)
    if not t:
        return None, {"handover": "empty"}
    if re.search(config.RISKY_WORDS, t, re.I) or NEVER_LOCAL.search(t):
        return None, {"handover": "risky or destructive word"}
    typed = _parse_type(t)
    if typed:
        return typed
    words = t.split()
    while words and words[0] in ("please", "now"):
        words = words[1:]
    while words and words[-1] in ("please", "now"):
        words = words[:-1]
    core = _strip_filler(words)
    fixed = _parse_fixed(core)  # exact fixed phrases first ("copy that" contains a context word)
    if fixed:
        return fixed
    if any(w in CONTEXT_WORDS for w in words) and not (words and words[0] in ("scroll", "press", "hit")):
        return None, {"handover": "depends on context or has several steps"}

    scroll = _parse_scroll(core)
    if scroll == "leftover":
        return None, {"kind": "scroll", "handover": "unparsed words"}
    if scroll:
        return scroll

    # "press X": keys and element names can collide ("press home" in Settings): hand over if both match.
    key_acts, key_info = None, None
    if core and core[0] in ("press", "hit"):
        keys = _parse_keys(core[1:])
        if keys is not None:
            key_acts, why = _key_action(keys)
            key_info = {"kind": "key", "keys": "+".join(keys)}
            if key_acts is None:
                key_info["handover"] = why
                return None, key_info
    if any(w in CONTEXT_WORDS for w in core[1:]):
        if key_acts:
            return key_acts, key_info  # "press up" / "press right": the words are keys here
        return None, {"handover": "depends on context or has several steps"}

    opened = _parse_open(core)
    if opened == "leftover":
        return None, {"kind": "open", "handover": "no app name"}
    if opened:
        acts, info = opened
        if acts or core[0] != "start":
            return acts, info

    clicked = _parse_click(core, snap)
    if clicked == "leftover":
        clicked = None
    if key_acts:
        if clicked and clicked[0]:
            return None, {"kind": "key", "handover": f"'{' '.join(core[1:])}' is both a key and an element"}
        return key_acts, key_info
    if clicked:
        return clicked
    return None, {"handover": "not a recognised command"}
