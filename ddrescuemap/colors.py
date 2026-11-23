"""Status colors and blending of cells that contain several statuses."""

from __future__ import annotations

import sys
from functools import lru_cache

from .mapfile import (ALL_STATUSES, BAD_SECTOR, FINISHED, NON_SCRAPED,
                      NON_TRIED, NON_TRIMMED, OUTSIDE_DOMAIN, STATUS_BITS)

RGB = tuple[float, float, float]


def _hex(h: str) -> RGB:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


# GNOME HIG palette. Non-tried and outside-domain adapt to the color scheme
# so that they stay distinguishable from the background.
_COLORS = {
    False: {  # light
        FINISHED: "#2ec27e",
        NON_TRIED: "#c0bfbc",
        NON_TRIMMED: "#f5c211",
        NON_SCRAPED: "#3584e4",
        BAD_SECTOR: "#e01b24",
        OUTSIDE_DOMAIN: "#f6f5f4",
    },
    True: {  # dark
        FINISHED: "#2ec27e",
        NON_TRIED: "#5e5c64",
        NON_TRIMMED: "#f5c211",
        NON_SCRAPED: "#3584e4",
        BAD_SECTOR: "#ed333b",
        OUTSIDE_DOMAIN: "#2a2a2e",
    },
}

# How strongly a status dominates the color of a cell in which it occurs,
# independent of how many bytes it covers. Same defaults as ddrescueview,
# so that a single bad sector in a large cell remains visible.
WEIGHTS = {
    OUTSIDE_DOMAIN: 1,
    NON_TRIED: 3,
    FINISHED: 5,
    NON_TRIMMED: 12,
    NON_SCRAPED: 20,
    BAD_SECTOR: 80,
}


def status_color(status: str, dark: bool) -> RGB:
    return _hex(_COLORS[dark][status])


def status_hex(status: str, dark: bool) -> str:
    return _COLORS[dark][status]


@lru_cache(maxsize=256)
def mask_color(mask: int, dark: bool) -> RGB | None:
    """Blended color for a cell mask, None for an empty cell."""
    r = g = b = 0.0
    total = 0
    for status in ALL_STATUSES:
        if mask & STATUS_BITS[status]:
            w = WEIGHTS[status]
            cr, cg, cb = status_color(status, dark)
            r += w * cr
            g += w * cg
            b += w * cb
            total += w
    if not total:
        return None
    return (r / total, g / total, b / total)


@lru_cache(maxsize=2)
def pixel_table(dark: bool) -> tuple[bytes, ...]:
    """Pixel for every possible cell mask in cairo's ARGB32 memory layout
    (native-endian 32-bit premultiplied ARGB, i.e. B, G, R, A bytes on
    little-endian machines). Empty cells are transparent."""
    table = []
    for mask in range(256):
        rgb = mask_color(mask, dark)
        if rgb is None:
            table.append(bytes(4))
            continue
        r, g, b = (round(c * 255) for c in rgb)
        argb = (0xFF << 24) | (r << 16) | (g << 8) | b
        table.append(argb.to_bytes(4, sys.byteorder))
    return tuple(table)


def mask_pixels(masks: bytes | bytearray, dark: bool) -> bytearray:
    """One ARGB32 pixel per cell mask (see :func:`pixel_table`)."""
    return bytearray(b"".join(map(pixel_table(dark).__getitem__, masks)))
