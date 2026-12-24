"""Test-only confirmation: answers yes ONLY if the window in front is the no-name test window
and the screen point being clicked lies inside it. Anything else gets no."""
import ctypes
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # project folder
from agent import uia
from agent.safety import Safety

TEST_TITLE = "No-name target test"
LOG: list[str] = []


def _title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, 256)
    return buf.value


def guarded_confirm(self, what: str, kind: str = "risk", cancelled=None) -> bool:
    hwnd = uia.foreground_hwnd()
    title = _title(hwnd)
    rect = uia.window_rect(hwnd)
    m = re.search(r"screen (\d+),(\d+)", what)
    inside = bool(m and rect and rect[0] <= int(m[1]) < rect[2] and rect[1] <= int(m[2]) < rect[3])
    ok = kind == "risk" and title == TEST_TITLE and inside
    note = (f"[test confirm] {'YES' if ok else 'NO'}: front window \"{title}\" {rect}, "
            f"point {m.group(0) if m else 'none'} inside={inside} | asked: {what}")
    LOG.append(note)
    print("  " + note, flush=True)
    return ok


def install():
    Safety.confirm = guarded_confirm
