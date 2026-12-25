"""Offline check of downscaled fallback screenshots (no Gemini, no quota).

Opens a large no-name test window, shrinks its screenshot the way the agent does, finds each
shape in the SMALL image (as Gemini would see it), turns that into 0-1000 coordinates, and
lets the real executor click. Reports image size before and after.
Run from the project folder:  .venv\\Scripts\\python tests\\check_downscale.py
It really clicks inside the test window: don't touch the mouse while it runs."""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import xy_guard  # test-only confirmation: yes only for the no-name test window
from agent import config, uia
from agent.executor import Executor
from agent.safety import Safety
from agent.timing import Trace
from agent.watcher import grab

xy_guard.install()
CLICKS = Path(tempfile.gettempdir()) / "downscale_clicks.txt"
COLOURS = {"green circle": (0x00, 0xb8, 0x94), "orange square": (0xf4, 0x72, 0x30), "blue triangle": (0x25, 0x7d, 0xe0)}
results = []


def find(frame, rgb):
    """Centre of the pixels of one colour, in this frame's own pixel coordinates."""
    xs, ys = [], []
    for y in range(frame.height):
        row = y * frame.width * 4
        for x in range(frame.width):
            b, g, r = frame.raw[row + x * 4: row + x * 4 + 3]
            if abs(r - rgb[0]) < 12 and abs(g - rgb[1]) < 12 and abs(b - rgb[2]) < 12:
                xs.append(x); ys.append(y)
    return (sum(xs) / len(xs), sum(ys) / len(ys)) if xs else None


def one_run(size):
    out = open(CLICKS, "w")
    win = subprocess.Popen([sys.executable, "-u", str(HERE / "noname_target.py"), "60",
                            "No-name target test", "100", "60", size], stdout=out)
    rows = []
    try:
        time.sleep(1.5)
        snap = uia.snapshot()
        frame = grab()
        crop = frame.crop(*snap.rect)
        t = time.perf_counter()
        small = crop.downscaled(config.SCREENSHOT_MAX_SIDE)
        png_small = small.png()
        ms = (time.perf_counter() - t) * 1000
        png_full = crop.png()
        print(f"  window {size} (logical): screenshot {crop.width}x{crop.height} = {len(png_full):,} bytes PNG"
              f" -> sent {small.width}x{small.height} = {len(png_small):,} bytes ({ms:.0f} ms to shrink + encode)")
        shot = (crop.left, crop.top, crop.width, crop.height)
        ex = Executor(Safety())
        for name, rgb in COLOURS.items():
            c = find(small, rgb)
            if c is None:
                rows.append((name, False, "shape not visible in the small image"))
                continue
            act = {"a": "click_xy", "x": round(c[0] * 1000 / small.width), "y": round(c[1] * 1000 / small.height)}
            before = CLICKS.read_text()
            r = ex.run([act], f"click the {name}", snap, frame, Trace("offline"), shot)
            time.sleep(0.4)
            hit = f"CLICKED {name}" in CLICKS.read_text()[len(before):]
            rows.append((name, hit, f"0-1000 point {act['x']},{act['y']} -> result {r}"))
    finally:
        win.terminate(); win.wait(); out.close()
    return rows, (crop.width, crop.height, len(png_full), small.width, small.height, len(png_small))


sizes = {}
for size in ("520x320", "1200x780"):
    rows, sizes[size] = one_run(size)
    for name, hit, detail in rows:
        results.append(hit)
        print(f"{'PASS' if hit else 'FAIL'}  {size}: {name} clicked\n      {detail}")

# a full-screen crop, for the size of the largest possible fallback screenshot
full = grab()
t = time.perf_counter()
small = full.downscaled(config.SCREENSHOT_MAX_SIDE)
png_small = small.png()
ms = (time.perf_counter() - t) * 1000
print(f"  full screen: {full.width}x{full.height} = {len(full.png()):,} bytes PNG -> sent "
      f"{small.width}x{small.height} = {len(png_small):,} bytes ({ms:.0f} ms to shrink + encode)")
print(f"\n{sum(results)}/{len(results)} passed")
