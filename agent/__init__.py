"""Voice-controlled computer-use agent for Windows 11.

Importing this package first makes the process DPI aware, so that screenshot
pixels (mss), UI Automation rectangles and mouse coordinates (pyautogui) all
use the same physical pixels, even at 125% display scaling.
"""
import ctypes
import sys

# COM multi-threaded mode for the main thread too (must be set before comtypes loads).
# Microsoft's guidance for UI Automation clients: in single-threaded mode an element found
# by one thread can only be used by another while the first pumps messages, which froze
# the pipeline when checking a window of our own process (see CHALLENGES_LOG.md #23).
sys.coinit_flags = 0  # COINIT_MULTITHREADED


def _make_dpi_aware() -> None:
    try:  # Windows 10 1703+: per-monitor aware v2
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        ctypes.windll.user32.SetProcessDPIAware()


_make_dpi_aware()
