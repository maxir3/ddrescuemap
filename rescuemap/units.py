"""Formatting of sizes and durations, and read rate estimation."""

from __future__ import annotations

import os
import time
from collections import deque

_SI = ("B", "kB", "MB", "GB", "TB", "PB", "EB")
_IEC = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB")


def format_size(n: int | float, binary: bool = False) -> str:
    """Human readable size, e.g. ``1.61 GB`` or ``1.50 GiB``."""
    base = 1024 if binary else 1000
    units = _IEC if binary else _SI
    value = float(n)
    i = 0
    while abs(value) >= base and i < len(units) - 1:
        value /= base
        i += 1
    if i == 0:
        return f"{int(n)} B"
    digits = 2 if value < 10 else 1 if value < 100 else 0
    return f"{value:.{digits}f} {units[i]}"


def format_rate(bytes_per_s: float, binary: bool = False) -> str:
    return f"{format_size(bytes_per_s, binary)}/s"


def format_duration(seconds: float) -> str:
    """Compact duration: ``45 s``, ``12 min``, ``3 h 05 min``, ``2 d 4 h``."""
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    m = s // 60
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h} h {m:02d} min"
    d, h = divmod(h, 24)
    return f"{d} d {h} h"


def format_percent(fraction: float) -> str:
    p = fraction * 100
    if 0 < p < 0.01:
        return "<0.01 %"
    if 99.99 < p < 100:
        return ">99.99 %"
    return f"{p:.2f} %"


def format_offset(pos: int) -> str:
    return f"0x{pos:X}"


class RateTracker:
    """Average rescue rate over a sliding time window.

    Fed with the number of rescued bytes each time the mapfile changes,
    together with the time the mapfile was written (its "Current time"
    header). ddrescue saves the mapfile only every few seconds to minutes,
    so the file's own timestamp is more accurate than the time of reading.
    """

    def __init__(self, window: float = 300.0, clock=time.time) -> None:
        self.window = window
        self.clock = clock
        self._samples: deque[tuple[float, int]] = deque()

    def reset(self) -> None:
        self._samples.clear()

    def add(self, rescued: int, timestamp: float | None = None) -> None:
        now = self.clock() if timestamp is None else timestamp
        if self._samples:
            last_t, last_r = self._samples[-1]
            if now <= last_t:
                return  # same mapfile state read again
            if rescued < last_r:
                self._samples.clear()  # different rescue or mapfile reset
        self._samples.append((now, rescued))
        while self._samples and now - self._samples[0][0] > self.window:
            self._samples.popleft()

    def rate(self, min_span: float = 5.0) -> float | None:
        """Bytes per second, or None if there is not enough data yet."""
        if len(self._samples) < 2:
            return None
        (t0, r0), (t1, r1) = self._samples[0], self._samples[-1]
        if t1 - t0 < min_span:
            return None
        return (r1 - r0) / (t1 - t0)


_SUFFIXES = {
    "": 1, "b": 1, "s": 512,
    "k": 1000, "kb": 1000, "m": 1000**2, "mb": 1000**2, "g": 1000**3,
    "gb": 1000**3, "t": 1000**4, "tb": 1000**4,
    "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4,
}


def parse_position(text: str, start: int, size: int) -> int | None:
    """Parse ``0x1234``, ``512 MB``, ``4 GiB``, ``1000s`` or ``50%``.

    Percentages are relative to the range ``[start, start + size)``.
    """
    t = text.strip().lower().replace("_", "").replace(" ", "")
    if not t:
        return None
    try:
        if t.endswith("%"):
            return start + int(float(t[:-1]) / 100 * size)
        if t.startswith("0x"):
            return int(t, 16)
        num = t.rstrip("abcdefghijklmnopqrstuvwxyz")
        unit = t[len(num):]
        if unit not in _SUFFIXES or not num:
            return None
        return int(float(num) * _SUFFIXES[unit])
    except ValueError:
        return None


def display_path(path: str) -> str:
    """Abbreviate the home directory as ~."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def short_path(path: str) -> str:
    """Devices with their full path, regular files with their name only."""
    return path if path.startswith("/dev/") else os.path.basename(path)
