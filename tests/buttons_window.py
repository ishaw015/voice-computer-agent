"""Test window with real, named Windows buttons (UI Automation sees them).
Buttons: "Save", "Apply" (+ a hidden second "Apply"), "Delete file", and an unnamed text box.
Tests move, hide, show or rename them from outside. Clicks are printed as "CLICKED <name>".
Usage: buttons_window.py [seconds_open]"""
import ctypes
import sys
from ctypes import wintypes as w

u, k = ctypes.windll.user32, ctypes.windll.kernel32
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
u.DefWindowProcW.restype = LRESULT
u.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u.CreateWindowExW.restype = w.HWND
u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]

WS_OVERLAPPEDWINDOW, WS_VISIBLE, WS_CHILD, WS_BORDER = 0x00CF0000, 0x10000000, 0x40000000, 0x00800000
WM_DESTROY, WM_COMMAND, WM_TIMER, BN_CLICKED = 0x0002, 0x0111, 0x0113, 0
TITLE = "Refind test"


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                ("lpszClassName", w.LPCWSTR)]


def text_of(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(128)
    u.GetWindowTextW(hwnd, buf, 128)
    return buf.value


@WNDPROC
def proc(hwnd, msg, wp, lp):
    if msg == WM_COMMAND and (wp >> 16) == BN_CLICKED and lp:
        print(f"CLICKED {text_of(w.HWND(lp))}", flush=True)
        return 0
    if msg == WM_TIMER:
        u.DestroyWindow(hwnd)
        return 0
    if msg == WM_DESTROY:
        u.PostQuitMessage(0)
        return 0
    return u.DefWindowProcW(hwnd, msg, wp, lp)


def main():
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    hinst = k.GetModuleHandleW(None)
    wc = WNDCLASSW(lpfnWndProc=proc, hInstance=hinst, hbrBackground=w.HBRUSH(6),  # COLOR_WINDOW+1
                   lpszClassName="RefindTestWindow", hCursor=u.LoadCursorW(None, w.LPCWSTR(32512)))
    u.RegisterClassW(ctypes.byref(wc))
    top = u.CreateWindowExW(0, "RefindTestWindow", TITLE, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                            300, 200, 560, 320, None, None, hinst, None)
    for text, x, y, visible in [("Save", 20, 20, True), ("Apply", 140, 20, True),
                                ("Apply", 260, 20, False), ("Delete file", 20, 80, True)]:
        u.CreateWindowExW(0, "BUTTON", text, WS_CHILD | (WS_VISIBLE if visible else 0),
                          x, y, 100, 30, top, None, hinst, None)
    u.CreateWindowExW(0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_BORDER, 20, 140, 200, 26, top, None, hinst, None)
    u.SetForegroundWindow(top)
    u.SetTimer(top, 1, seconds * 1000, None)
    msg = w.MSG()
    while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))


if __name__ == "__main__":
    main()
