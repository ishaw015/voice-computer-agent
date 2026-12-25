"""Screen capture with mss.

The sequential baseline grabs one frame per command. The concurrent pipeline
(pipeline.py) runs a watcher thread that keeps only the latest frame.
"""
from __future__ import annotations

import threading
from array import array
from dataclasses import dataclass

import mss
from mss import tools

from .timing import now

_MSS = getattr(mss, "MSS", None) or mss.mss  # mss 10 renamed the class
_local = threading.local()


def _sct():
    sct = getattr(_local, "sct", None)  # one mss instance per thread
    if sct is None:
        sct = _local.sct = _MSS()
    return sct


@dataclass
class Frame:
    raw: bytes      # BGRA pixels
    left: int
    top: int
    width: int
    height: int
    t: float        # when it was captured

    def crop(self, left: int, top: int, right: int, bottom: int) -> "Frame":
        """Cut out a rectangle given in screen coordinates (clamped to this frame)."""
        left, top = max(left, self.left), max(top, self.top)
        right = min(right, self.left + self.width)
        bottom = min(bottom, self.top + self.height)
        w, h = max(0, right - left), max(0, bottom - top)
        out = bytearray()
        for y in range(top - self.top, top - self.top + h):
            start = (y * self.width + (left - self.left)) * 4
            out += self.raw[start:start + w * 4]
        return Frame(bytes(out), left, top, w, h, self.t)

    def downscaled(self, max_side: int) -> "Frame":
        """Smaller copy whose long side is at most max_side: keeps every n-th pixel of every
        n-th row (n a whole number, so no blending; fast without numpy or Pillow).
        Only for the image sent to Gemini: left/top stay those of the original crop, and click
        coordinates (0-1000) are converted with the ORIGINAL size."""
        n = -(-max(self.width, self.height) // max_side)  # ceil
        if n <= 1:
            return self
        px = array("I")
        px.frombytes(self.raw)  # one 32-bit number per BGRA pixel
        out = array("I")
        for y in range(0, self.height, n):
            out.extend(px[y * self.width:(y + 1) * self.width:n])
        w, h = -(-self.width // n), -(-self.height // n)
        return Frame(out.tobytes(), self.left, self.top, w, h, self.t)

    def png(self, level: int = 1) -> bytes:
        rgb = bytearray(self.width * self.height * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = self.raw[2::4], self.raw[1::4], self.raw[0::4]
        return tools.to_png(bytes(rgb), (self.width, self.height), level=level)


def grab(region: tuple[int, int, int, int] | None = None) -> Frame:
    """Capture the primary monitor, or a (left, top, right, bottom) region of it."""
    sct = _sct()
    if region is None:
        mon = sct.monitors[1]
    else:
        l, t, r, b = region
        mon = {"left": l, "top": t, "width": max(1, r - l), "height": max(1, b - t)}
    shot = sct.grab(mon)
    return Frame(bytes(shot.raw), shot.left, shot.top, shot.width, shot.height, now())


def patch_diff(a: Frame, b: Frame) -> float:
    """Mean absolute difference (0-255) between two same-sized frames, alpha ignored."""
    if (a.width, a.height) != (b.width, b.height) or not a.raw:
        return 255.0
    total = n = 0
    for i in range(0, len(a.raw), 4):
        total += abs(a.raw[i] - b.raw[i]) + abs(a.raw[i + 1] - b.raw[i + 1]) + abs(a.raw[i + 2] - b.raw[i + 2])
        n += 3
    return total / n
