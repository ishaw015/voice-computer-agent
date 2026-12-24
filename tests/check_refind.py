"""Offline check of finding a moved target again (no Gemini).

Run from the project folder:  .venv\\Scripts\\python tests\\check_refind.py
It opens a small test window and really clicks its buttons: don't touch the mouse while it runs."""
import ctypes
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # project folder
from agent import uia
from agent.executor import Executor
from agent.safety import Safety
from agent.timing import Trace

PY, WINDOW = sys.executable, str(HERE / "buttons_window.py")
CLICKS = Path(tempfile.gettempdir()) / "refind_clicks.txt"
u = ctypes.windll.user32
u.FindWindowW.restype = u.FindWindowExW.restype = ctypes.c_void_p
u.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
results = []

# scripted confirmation: answers from a list, records every question
answers: list[bool] = []
asked: list[str] = []


def scripted_confirm(self, what, kind="risk", cancelled=None):
    asked.append(what)
    ok = answers.pop(0) if answers else False
    print(f"    [confirm] {'YES' if ok else 'NO'}: {what}")
    return ok


Safety.confirm = scripted_confirm
ex = Executor(Safety())


def child(top, name, nth=0):
    h = None
    for _ in range(nth + 1):
        h = u.FindWindowExW(top, h, "Button", name)
    return h


def move(h, dx, dy):
    r = (ctypes.c_long * 4)()
    u.GetWindowRect(ctypes.c_void_p(h), r)
    pt = (ctypes.c_long * 2)(r[0], r[1])
    u.ScreenToClient(ctypes.c_void_p(u.GetParent(ctypes.c_void_p(h))), pt)
    u.SetWindowPos(ctypes.c_void_p(h), None, pt[0] + dx, pt[1] + dy, 0, 0, 0x0001 | 0x0004)  # NOSIZE|NOZORDER


def case(name, target, instruction="click it", change=None, reply=(), act="click",
         expect_click=None, expect_why=None, expect_asked=0, expect_refound=False):
    out = open(CLICKS, "w")
    p = subprocess.Popen([PY, "-u", WINDOW, "60"], stdout=out)
    try:
        time.sleep(1.2)
        top = u.FindWindowW(None, "Refind test")
        snap = uia.snapshot()
        el = next(e for e in snap.elements if e.name == target[0] and e.ctype == target[1])
        if change:
            change(top)
            time.sleep(0.3)
        answers[:] = list(reply)
        asked.clear()
        trace = Trace("offline")
        action = {"a": act, "id": el.id, **({"text": "abc"} if act == "type" else {})}
        res = ex.run([action], instruction, snap, None, trace, None)
        time.sleep(0.4)
    finally:
        p.terminate(); p.wait(); out.close()
    clicked = CLICKS.read_text().strip().replace("CLICKED ", "") or None
    why = res[-1].get("why", "") if res else ""
    refound = "refound" in trace.info
    ok = (clicked == expect_click and len(asked) == expect_asked and refound == expect_refound
          and (expect_why is None or expect_why in why))
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}\n      clicked={clicked} asked={len(asked)} "
          f"refound={trace.info.get('refound')} result={res}")


SAVE, APPLY, DELETE, EDIT = ("Save", "ButtonControl"), ("Apply", "ButtonControl"), \
    ("Delete file", "ButtonControl"), ("", "EditControl")

case("unchanged target: clicked, no search", SAVE, expect_click="Save")
case("moved target: found again and clicked at the new place", SAVE,
     change=lambda t: move(child(t, "Save"), 150, 40), expect_click="Save", expect_refound=True)
case("target hidden (missing): refused", SAVE,
     change=lambda t: u.ShowWindow(ctypes.c_void_p(child(t, "Save")), 0),
     expect_why="not found again")
case("moved, and a second 'Apply' appeared (ambiguous): refused", APPLY,
     change=lambda t: (move(child(t, "Apply"), 0, 160), u.ShowWindow(ctypes.c_void_p(child(t, "Apply", 1)), 5)),
     expect_why="ambiguous")
case("renamed in place: refused without searching", SAVE,
     change=lambda t: u.SetWindowTextW(ctypes.c_void_p(child(t, "Save")), "Save as"),
     expect_why="renamed")
case("moved AND renamed: old name not found, refused", SAVE,
     change=lambda t: (move(child(t, "Save"), 150, 40), u.SetWindowTextW(ctypes.c_void_p(child(t, "Save")), "Save as")),
     expect_why="not found again")
case("unnamed text box moved: refused (no name to search by)", EDIT, act="type",
     change=lambda t: u.SetWindowPos(ctypes.c_void_p(u.FindWindowExW(t, None, "Edit", None)), None, 250, 200, 0, 0, 5),
     expect_why="no name to search by")
case("risky target moved, yes then yes: asked twice, clicked", DELETE, instruction="click delete file",
     change=lambda t: move(child(t, "Delete file"), 200, 60), reply=(True, True),
     expect_click="Delete file", expect_asked=2, expect_refound=True)
case("risky target moved, yes then no: asked twice, not clicked", DELETE, instruction="click delete file",
     change=lambda t: move(child(t, "Delete file"), 200, 60), reply=(True, False),
     expect_asked=2, expect_refound=True, expect_why="declined moved target")
case("risky target unchanged: asked once, clicked", DELETE, instruction="click delete file",
     reply=(True,), expect_click="Delete file", expect_asked=1)

print(f"\n{sum(results)}/{len(results)} passed")
