"""Offline test (b) for the local fast path on real windows. No Gemini requests.

Part 1 (really clicks, only inside the small test window from buttons_window.py):
  duplicate names hand over, risky names hand over, a hidden button is never clicked,
  an unnamed box is never matched, a plain named button is clicked.
Part 2 (match only, nothing is clicked): opens Settings and File Explorer, takes a UI snapshot
  of each (the taskbar is part of every snapshot), and for EVERY named element asks the fast
  path to plan "click <name>". A planned click must point to an element with exactly that name;
  names that occur more than once must hand over. Afterwards it closes only the windows it opened.

Run from the project folder:  .venv\\Scripts\\python tests\\check_fastpath_windows.py
Don't touch the mouse or keyboard while it runs."""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("GEMINI_API_KEY", "offline-test-key")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agent import fastpath, uia  # noqa: E402
from agent.executor import Executor  # noqa: E402
from agent.safety import Safety  # noqa: E402
from agent.timing import Trace  # noqa: E402

PY, WINDOW = sys.executable, str(HERE / "buttons_window.py")
CLICKS = Path(tempfile.gettempdir()) / "fastpath_clicks.txt"
u = ctypes.windll.user32
u.FindWindowW.restype = u.FindWindowExW.restype = ctypes.c_void_p
u.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
u.GetForegroundWindow.restype = ctypes.c_void_p
asked: list[str] = []


def refuse_confirm(self, what, kind="risk", cancelled=None):
    asked.append(what)
    print(f"    [confirm] NO: {what}")
    return False  # tests never approve anything


Safety.confirm = refuse_confirm
ex = Executor(Safety())
results: list[tuple[str, bool]] = []


def child(top, name, nth=0):
    h = None
    for _ in range(nth + 1):
        h = u.FindWindowExW(top, h, "Button", name)
    return h


def case(name, phrase, prepare=None, expect_click=None, expect_local=None):
    """expect_click: the button text that must be clicked (None = nothing clicked).
    expect_local: True/False if the plan must (not) be local; None = either."""
    out = open(CLICKS, "w")
    p = subprocess.Popen([PY, "-u", WINDOW, "60"], stdout=out)
    try:
        time.sleep(1.2)
        top = u.FindWindowW(None, "Refind test")
        if prepare:
            prepare(top)
            time.sleep(0.3)
        snap = uia.snapshot()
        acts, info = fastpath.plan(phrase, snap)
        res = None
        if acts:
            asked.clear()
            res = ex.run(iter(acts), phrase, snap, None, Trace("offline-fast"), None)
            time.sleep(0.4)
    finally:
        p.terminate(); p.wait(); out.close()
    clicked = CLICKS.read_text().strip().replace("CLICKED ", "") or None
    allowed = expect_click if isinstance(expect_click, tuple) else (expect_click,)
    ok = clicked in allowed and (expect_local is None or bool(acts) == expect_local)
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}: '{phrase}'\n      plan={acts or 'Gemini'} "
          f"info={info} clicked={clicked} result={res}")


SW_HIDE, SW_SHOW = 0, 5
case("named button is clicked", "click save", expect_click="Save", expect_local=True)
# If the hidden Apply is in the snapshot this must hand over (nothing clicked); if only the
# visible one is, clicking that one is correct. The printout shows which happened.
case("Apply with a hidden twin: never a wrong click", "click apply",
     expect_click=(None, "Apply"), expect_local=None)
case("both Apply buttons visible: hands over", "click apply",
     prepare=lambda top: u.ShowWindow(ctypes.c_void_p(child(top, "Apply", 1)), SW_SHOW),
     expect_click=None, expect_local=False)
case("risky name: hands over", "click delete file", expect_click=None, expect_local=False)
case("hidden button is never clicked", "click save",
     prepare=lambda top: u.ShowWindow(ctypes.c_void_p(child(top, "Save")), SW_HIDE),
     expect_click=None)
case("unnamed box is not matched", "click the edit box", expect_click=None, expect_local=False)


# ---------------------------------------------------------------- part 2: match only
def windows() -> set[int]:
    found = []
    cb = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(
        lambda h, _: (found.append(h) or True) if u.IsWindowVisible(ctypes.c_void_p(h)) else True)
    u.EnumWindows(cb, 0)
    return set(found)


def match_only(label, target):
    before = windows()
    os.startfile(target)
    time.sleep(3.0)
    fg = u.GetForegroundWindow()
    snap = uia.snapshot()
    names = Counter(fastpath.norm(e.name) for e in snap.elements if e.name and e.name.strip())
    local = handed = wrong = 0
    for e in snap.elements:
        if not (e.name and e.name.strip()):
            continue
        for phrase in (f"click {e.name}", f"click the {e.name} {'button' if 'Button' in e.ctype else 'item'}"):
            acts, info = fastpath.plan(phrase, snap)
            if not acts:
                handed += 1
                continue
            got = acts[0]
            if got.get("a") != "click":
                local += 1  # e.g. a fixed phrase ("click start button" -> Win key): not a click
                continue
            el = snap.by_id(got["id"])
            # strict: the clicked element must carry exactly the spoken name, and be the only one
            if fastpath.norm(el.name) != fastpath.norm(e.name) or names[fastpath.norm(el.name)] != 1:
                wrong += 1
                print(f"   WRONG: '{phrase}' -> {el.ctype} '{el.name}' info={info}")
            else:
                local += 1
    ok = wrong == 0
    results.append((f"match only: {label}", ok))
    dups = sum(1 for n, c in names.items() if c > 1)
    print(f"{'PASS' if ok else 'FAIL'}  match only: {label}  elements={len(snap.elements)} "
          f"truncated={snap.truncated} duplicate names={dups}  local={local} handed over={handed} wrong={wrong}")
    if fg and fg not in before:
        u.PostMessageW(ctypes.c_void_p(fg), 0x0010, 0, 0)  # WM_CLOSE, only a window this test opened
        time.sleep(1.0)


match_only("Settings + taskbar", "ms-settings:")
match_only("File Explorer + taskbar", "explorer.exe")

print("\n" + "\n".join(f"{'PASS' if ok else 'FAIL'}  {n}" for n, ok in results))
print(f"\n{sum(ok for _, ok in results)}/{len(results)} passed")
sys.exit(0 if all(ok for _, ok in results) else 1)
