"""Live check of finding a moved target again. USES ONE GEMINI REQUEST PER RUN.
Opens tests/buttons_window.py, runs "click save", and moves the Save button the moment the
request is sent, so the plan points at the old place. From the project folder:
    .venv\\Scripts\\python tests\\refind_live.py sequential|pipeline
Risky confirmations are answered no automatically."""
import ctypes
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # project folder
from agent import planner

u = ctypes.windll.user32
u.FindWindowW.restype = u.FindWindowExW.restype = ctypes.c_void_p
u.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
CLICKS = Path(tempfile.gettempdir()) / "refind_live_clicks.txt"


def move_save(dx=150, dy=40):
    top = u.FindWindowW(None, "Refind test")
    h = u.FindWindowExW(top, None, "Button", "Save")
    r = (ctypes.c_long * 4)()
    u.GetWindowRect(ctypes.c_void_p(h), r)
    pt = (ctypes.c_long * 2)(r[0], r[1])
    u.ScreenToClient(ctypes.c_void_p(top), pt)
    u.SetWindowPos(ctypes.c_void_p(h), None, pt[0] + dx, pt[1] + dy, 0, 0, 0x0001 | 0x0004)
    print(f"  [test] moved Save by {dx},{dy} as the request was sent", flush=True)


_orig = planner.Planner.stream


def stream_and_move(self, contents, trace=None, cancelled=None):
    move_save()
    yield from _orig(self, contents, trace, cancelled)


planner.Planner.stream = stream_and_move

mod = sys.argv[1]
out = open(CLICKS, "w")
win = subprocess.Popen([sys.executable, "-u", str(HERE / "buttons_window.py"), "40"], stdout=out)
time.sleep(1.5)
args = ["--text", "click save", "--delay", "1", "--tag", "refind-live", "--auto-confirm", "no"]
try:
    if mod == "pipeline":
        from agent.pipeline import main
        args.append("--no-fast-path")
    else:
        from agent.sequential import main
    main(args)
    time.sleep(0.5)
finally:
    win.terminate(); win.wait(); out.close()
print("window reported:", CLICKS.read_text().strip() or "no click")
