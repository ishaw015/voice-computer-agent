"""Offline check of screenshot clicks (no Gemini): conversion, outside point, confirmation,
window changed, window moved, and a real click on the green circle.

Run from the project folder:  .venv\\Scripts\\python tests\\check_screenshot_click.py
It opens small test windows and really clicks inside them: don't touch the mouse while it runs."""
import ctypes
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # project folder
sys.path.insert(0, str(HERE))
import xy_guard
from agent import uia
from agent.executor import Executor, screenshot_point
from agent.safety import Safety
from agent.timing import Trace
from agent.watcher import grab

PY = sys.executable
TARGET = str(HERE / "noname_target.py")
CLICKS = Path(tempfile.gettempdir()) / "noname_offline_clicks.txt"  # what the test window reports
results = []


def check(name, cond, detail=""):
    results.append(cond)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


# 1. conversion (pure)
shot = (100, 200, 670, 449)
check("0,0 -> top-left", screenshot_point({"x": 0, "y": 0}, shot) == (100, 200))
check("1000,1000 -> last pixel", screenshot_point({"x": 1000, "y": 1000}, shot) == (769, 648))
check("500,500 -> middle", screenshot_point({"x": 500, "y": 500}, shot) == (435, 424))
for bad in ({"x": -1, "y": 5}, {"x": 5, "y": 1001}, {"x": "a", "y": 1}, {"y": 3}):
    check(f"outside/invalid {bad} -> refused", screenshot_point(bad, shot) is None)
check("no screenshot -> refused", screenshot_point({"x": 5, "y": 5}, None) is None)

# 2. live window, executor with the guarded confirmation
xy_guard.install()
ex = Executor(Safety())


def open_window(*args):
    out = open(CLICKS, "w")
    p = subprocess.Popen([PY, "-u", TARGET, "60", *args], stdout=out)
    time.sleep(1.5)
    return p, out


def green_point(frame, rect):
    """0-1000 coordinates of the green circle, found from pixels (#00b894)."""
    crop = frame.crop(*rect)
    xs, ys = [], []
    for y in range(0, crop.height, 3):
        for x in range(0, crop.width, 3):
            i = (y * crop.width + x) * 4
            b, g, r = crop.raw[i:i + 3]
            if r < 30 and 160 < g < 200 and 130 < b < 170:
                xs.append(x); ys.append(y)
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    return (crop.left, crop.top, crop.width, crop.height), round(cx * 1000 / crop.width), round(cy * 1000 / crop.height)


def run_case(name, act_xy=None, before_click=None, expect_click=False, expect_why=None):
    p, out = open_window()
    try:
        frame, snap = grab(), uia.snapshot()
        shot, gx, gy = green_point(frame, snap.rect)
        act = {"a": "click_xy", "x": gx, "y": gy} if act_xy is None else {"a": "click_xy", **act_xy}
        if before_click:
            before_click(snap)
        res = ex.run([act], "click the green circle", snap, frame, Trace("offline"), shot)
        time.sleep(0.4)
    finally:
        p.terminate(); p.wait(); out.close()
    clicked = "CLICKED green circle" in CLICKS.read_text()
    why = res[-1].get("why", "") if res else ""
    ok = clicked == expect_click and (expect_why is None or expect_why in why)
    check(name, ok, f"clicked={clicked} result={res}")


run_case("green circle at converted point: confirmed and clicked", expect_click=True)
run_case("point 1200,300 outside screenshot: refused before asking", act_xy={"x": 1200, "y": 300},
         expect_why="outside the screenshot")

SWP = ctypes.windll.user32.SetWindowPos


def move(snap):
    SWP(ctypes.c_void_p(snap.hwnd), None, snap.rect[0] + 80, snap.rect[1] + 40, 0, 0, 0x0001 | 0x0004)
    time.sleep(0.3)


run_case("window moved after screenshot: refused", before_click=move, expect_why="moved")

other = {}


def cover(snap):
    other["p"] = subprocess.Popen([PY, TARGET, "20", "Other window", "700", "380"])
    time.sleep(1.5)


try:
    run_case("another window in front before asking: test confirm says no", before_click=cover,
             expect_why="declined")
finally:
    if "p" in other:
        other["p"].terminate()

# the user switches windows WHILE being asked: confirm says yes, then the executor must refuse
other.clear()


def yes_then_cover(self, what, kind="risk", cancelled=None):
    ok = xy_guard.guarded_confirm(self, what, kind)
    cover(None)
    return ok


Safety.confirm = yes_then_cover
try:
    run_case("window changed during the question: executor refuses", expect_why="foreground window changed")
finally:
    xy_guard.install()
    if "p" in other:
        other["p"].terminate()

print(f"\n{sum(results)}/{len(results)} passed")
