"""Windows UI Automation: list what can be clicked or typed into, and re-check a target before acting."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field

import uiautomation as auto

from . import config
from .timing import now

auto.SetGlobalSearchTimeout(1.0)


class MTA:
    """Run UI Automation in a worker thread in COM's multi-threaded mode.

    In the default single-threaded mode, an element found by one thread may only be used
    by another thread if the first one is pumping messages. Our watcher thread sleeps
    instead, so checking an element of a window in our own process (the benchmark pad)
    froze forever. In multi-threaded mode any thread can use any element.
    """

    def __enter__(self):
        import comtypes
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        return self

    def __exit__(self, *exc):
        import comtypes
        comtypes.CoUninitialize()


def with_timeout(fn, timeout: float, on_timeout):
    """Call fn() in a helper thread; give up after `timeout` s instead of hanging forever."""
    import threading
    box = {}

    def run():
        with MTA():
            box["v"] = fn()
    t = threading.Thread(target=run, daemon=True, name="uia-call")
    t.start()
    t.join(timeout)
    return box["v"] if "v" in box else on_timeout

INTERACTIVE = {
    "ButtonControl", "SplitButtonControl", "MenuItemControl", "HyperlinkControl",
    "EditControl", "DocumentControl", "CheckBoxControl", "RadioButtonControl",
    "ComboBoxControl", "ListItemControl", "TabItemControl", "TreeItemControl",
    "DataItemControl", "SliderControl",
}
# Children of these are rarely useful targets, so we don't walk into them (saves time).
LEAVES = {"ButtonControl", "HyperlinkControl", "CheckBoxControl", "RadioButtonControl",
          "EditControl", "SliderControl"}


def _screen_size() -> tuple[int, int]:
    u = ctypes.windll.user32
    return u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def _name(c) -> str:
    name = (c.Name or c.AutomationId or "").strip().replace("\r", " ").replace("\n", " ")
    return name[:config.MAX_NAME_CHARS]


@dataclass
class Element:
    id: int
    ctype: str
    name: str
    rect: tuple[int, int, int, int]   # left, top, right, bottom (physical pixels)
    runtime_id: tuple
    control: object = field(repr=False, compare=False)
    top_hwnd: int = 0                 # top-level window the element belongs to

    @property
    def center(self) -> tuple[int, int]:
        l, t, r, b = self.rect
        return (l + r) // 2, (t + b) // 2

    def line(self) -> str:
        x, y = self.center
        return f'{self.id} {self.ctype.removesuffix("Control")} "{self.name}" @{x},{y}'


@dataclass
class Snapshot:
    title: str
    window_class: str
    rect: tuple[int, int, int, int]
    focused: str
    elements: list[Element]
    truncated: bool
    screen: tuple[int, int]
    t: float
    ms: float
    hwnd: int = 0                     # foreground window handle when taken

    def by_id(self, i) -> Element | None:
        try:
            i = int(i)
        except (TypeError, ValueError):
            return None
        return self.elements[i - 1] if 1 <= i <= len(self.elements) else None

    def as_text(self) -> str:
        lines = [f'Foreground window: "{self.title}" [{self.window_class}]',
                 f"Focused: {self.focused or 'unknown'}",
                 f"Screen: {self.screen[0]}x{self.screen[1]}",
                 'Visible elements (id type "name" @centre x,y):']
        lines += [e.line() for e in self.elements] or ["(none found)"]
        if self.truncated:
            lines.append("(list truncated)")
        return "\n".join(lines)


def _collect(root, out: list[Element], deadline: float, max_depth: int,
             max_elements: int = config.MAX_UI_ELEMENTS) -> bool:
    """Depth-first walk that skips invisible subtrees. Returns True if cut short."""
    try:
        top_hwnd = root.NativeWindowHandle or 0
    except Exception:
        top_hwnd = 0
    stack = [(root, 0)]
    while stack:
        if now() > deadline or len(out) >= max_elements:
            return True
        c, depth = stack.pop()
        try:
            if depth > 0:
                r = c.BoundingRectangle
                if r.width() <= 0 or r.height() <= 0:
                    continue  # invisible: skip it and everything inside it
                ctype = c.ControlTypeName
                if ctype in INTERACTIVE and not c.IsOffscreen:
                    name = _name(c)
                    if name or ctype in ("EditControl", "DocumentControl"):
                        out.append(Element(len(out) + 1, ctype, name,
                                           (r.left, r.top, r.right, r.bottom),
                                           tuple(c.GetRuntimeId()), c, top_hwnd))
                if ctype in LEAVES:
                    continue
            if depth >= max_depth:
                continue
            kids = []
            child = c.GetFirstChildControl()
            while child is not None:
                kids.append(child)
                child = child.GetNextSiblingControl()
            stack.extend((k, depth + 1) for k in reversed(kids))
        except Exception:  # element vanished while we looked at it
            continue
    return False


def snapshot() -> Snapshot:
    t0 = now()
    elements: list[Element] = []
    title = cls = focused = ""
    rect = (0, 0, 0, 0)
    truncated = False
    hwnd = foreground_hwnd()
    fg = auto.GetForegroundControl()
    if fg is not None:
        try:
            title, cls = _name(fg), fg.ClassName
            r = fg.BoundingRectangle
            rect = (r.left, r.top, r.right, r.bottom)
        except Exception:
            pass
        truncated = _collect(fg, elements, t0 + config.UIA_TIME_BUDGET_S, config.UIA_MAX_DEPTH)
    if config.INCLUDE_TASKBAR and cls != "Shell_TrayWnd":
        tray_hwnd = ctypes.windll.user32.FindWindowW("Shell_TrayWnd", None)
        if tray_hwnd:
            tray = auto.ControlFromHandle(tray_hwnd)
            _collect(tray, elements, now() + config.TASKBAR_TIME_BUDGET_S, 8)
    try:
        f = auto.GetFocusedControl()
        if f is not None:
            focused = f'{f.ControlTypeName.removesuffix("Control")} "{_name(f)}"'
    except Exception:
        pass
    return Snapshot(title, cls, rect, focused, elements, truncated, _screen_size(),
                    now(), round((now() - t0) * 1000, 1), hwnd)


_CAPTION = {"System", "Minimize", "Maximize", "Restore", "Close"}


def content_elements(snap: Snapshot) -> list[Element]:
    """Elements of the foreground window itself, without its title-bar buttons or the taskbar."""
    return [e for e in snap.elements if e.top_hwnd == snap.hwnd and e.name not in _CAPTION]


def needs_screenshot(snap: Snapshot) -> bool:
    """Send a screenshot when UI Automation sees too little of the window's own content.
    (Counting the taskbar too meant this never triggered: 0 of 144 logged commands.)"""
    return len(content_elements(snap)) < config.MIN_ELEMENTS_BEFORE_SCREENSHOT


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Current rectangle of a top-level window, measured the same way snapshot() measures it."""
    try:
        r = auto.ControlFromHandle(hwnd).BoundingRectangle
        return r.left, r.top, r.right, r.bottom
    except Exception:
        return None


def foreground_hwnd() -> int:
    ctypes.windll.user32.GetForegroundWindow.restype = ctypes.c_void_p
    return ctypes.windll.user32.GetForegroundWindow() or 0


def _is_target_or_inside(hit, runtime_id: tuple, rect: tuple) -> bool:
    c = hit
    for _ in range(8):  # the hit may be a child of the target (e.g. text inside a button)
        if c is None:
            return False
        try:
            if tuple(c.GetRuntimeId()) == runtime_id:
                return True
            r = c.BoundingRectangle
            if (r.left, r.top, r.right, r.bottom) == rect and _name(c) == "":
                return True  # same-sized unnamed wrapper around the target
            c = c.GetParentControl()
        except Exception:
            return False
    return False


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _root_window_at(x: int, y: int) -> int:
    """Handle of the top-level window that is really on top at (x, y), asked from Windows itself."""
    u = ctypes.windll.user32
    u.WindowFromPoint.restype = ctypes.c_void_p
    u.GetAncestor.restype = ctypes.c_void_p
    u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    hwnd = u.WindowFromPoint(_POINT(x, y))
    return u.GetAncestor(hwnd, 2) or 0 if hwnd else 0  # GA_ROOT = 2


CONTAINERS = {"PaneControl", "GroupControl", "DocumentControl", "WindowControl", "CustomControl"}


def _container_fallback(hit, el: Element) -> bool:
    """Chromium apps (VS Code, Chrome, Teams...) answer hit-tests in the title bar with a
    window-sized pane instead of the button. Accept that only if the pane fully contains the
    target AND Windows says the window on top at that point is the target's own window."""
    try:
        if hit.ControlTypeName not in CONTAINERS:
            return False
        r = hit.BoundingRectangle
        l, t, rr, b = el.rect
        if not (r.left <= l and r.top <= t and r.right >= rr and r.bottom >= b):
            return False
    except Exception:
        return False
    return bool(el.top_hwnd) and _root_window_at(*el.center) == el.top_hwnd


REFINDABLE = ("target moved", "target gone", "target no longer visible")


def _own_hwnd(c) -> int:
    """Window handle of the element itself (standard Windows controls have one; web/XAML content doesn't)."""
    try:
        return c.NativeWindowHandle or 0
    except Exception:
        return 0


def _hidden_native(c) -> bool:
    """A hidden standard control keeps reporting its old rectangle as visible: ask Windows instead."""
    h = _own_hwnd(c)
    return bool(h) and not ctypes.windll.user32.IsWindowVisible(ctypes.c_void_p(h))


def refind(el: Element) -> tuple[Element | None, str]:
    """Look for a target that moved: same name and type, in the same top-level window.
    Exactly one match, or nothing: missing, ambiguous or an incomplete search all refuse."""
    if not el.name:
        return None, "it has no name to search by"
    if not el.top_hwnd:
        return None, "its window is unknown"
    try:
        root = auto.ControlFromHandle(el.top_hwnd)
        if root is None:
            return None, "its window is gone"
    except Exception:
        return None, "its window is gone"
    found: list[Element] = []
    cut = _collect(root, found, now() + config.REFIND_TIME_BUDGET_S, config.UIA_MAX_DEPTH,
                   config.REFIND_MAX_ELEMENTS)
    matches = [e for e in found if e.name == el.name and e.ctype == el.ctype and not _hidden_native(e.control)]
    if cut:
        return None, f"window too large to search completely ({len(found)} elements checked)"
    if not matches:
        return None, f'no {el.ctype.removesuffix("Control")} "{el.name}" in the window any more'
    if len(matches) > 1:
        return None, f'ambiguous: {len(matches)} {el.ctype.removesuffix("Control")}s named "{el.name}"'
    m = matches[0]
    m.id = el.id
    return m, f"found again: moved {el.rect} -> {m.rect}"


def verify(el: Element) -> tuple[bool, str]:
    """Is the target still there, unchanged, enabled and actually on top at its centre?"""
    c = el.control
    try:
        r = c.BoundingRectangle
        rect = (r.left, r.top, r.right, r.bottom)
        name, offscreen, enabled = _name(c), c.IsOffscreen, c.IsEnabled
    except Exception as e:
        return False, f"target gone ({e.__class__.__name__})"
    if r.width() <= 0 or r.height() <= 0 or offscreen:
        return False, "target no longer visible"
    if _hidden_native(c):
        return False, "target no longer visible (hidden)"
    if any(abs(a - b) > config.RECT_TOLERANCE_PX for a, b in zip(rect, el.rect)):
        return False, f"target moved {el.rect} -> {rect}"
    if name != el.name:
        return False, f'target renamed "{el.name}" -> "{name}"'
    if not enabled:
        return False, "target disabled"
    x, y = el.center
    try:
        hit = auto.ControlFromPoint(x, y)
    except Exception:
        hit = None
    if hit is None:
        return False, "nothing at target point"
    if _is_target_or_inside(hit, el.runtime_id, el.rect):
        return True, "ok"
    # The fallback is for web/XAML content (no window handle of its own), where hit tests are
    # coarse. A standard control's own hit test is exact, so a miss there is a real miss.
    if not _own_hwnd(c) and _container_fallback(hit, el):
        return True, "ok (window on top is the target's own)"
    return False, f'target covered by {hit.ControlTypeName} "{_name(hit)}"'
