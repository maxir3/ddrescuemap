"""Progress history of a rescue, kept across restarts of ddrescuemap.

One sample is recorded each time ddrescue saves the mapfile, with the
time the mapfile was written. Samples are stored per mapfile in
``~/.cache/ddrescuemap/history``.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass

MAX_SAMPLES = 5000


@dataclass(frozen=True)
class Sample:
    time: float      # Unix time the mapfile was written
    rescued: int     # bytes
    bad: int         # bytes in bad sectors
    size: int        # rescue domain size


def _cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "ddrescuemap", "history")


def cache_path(mapfile_path: str) -> str:
    key = hashlib.sha256(os.path.abspath(mapfile_path).encode()).hexdigest()[:24]
    return os.path.join(_cache_dir(), key + ".json")


class History:
    def __init__(self, samples: list[Sample] | None = None) -> None:
        self.samples: list[Sample] = samples or []

    def add(self, time: float, rescued: int, bad: int, size: int) -> bool:
        """Record a sample. Returns False if it was ignored as a duplicate.

        A shrinking rescued count or a different size means that the
        mapfile now belongs to another rescue: the history starts again.
        """
        if self.samples:
            last = self.samples[-1]
            if time <= last.time:
                return False
            if size != last.size or rescued < last.rescued:
                self.samples.clear()
        self.samples.append(Sample(time, rescued, bad, size))
        self._thin()
        return True

    def _thin(self) -> None:
        if len(self.samples) > MAX_SAMPLES:
            # keep the first and the latest samples at full resolution and
            # thin out the middle part
            s = self.samples
            self.samples = s[:1] + s[1:-1000:2] + s[-1000:]

    def merge(self, other: "History") -> None:
        """Add the samples another window recorded for the same mapfile.

        Several ddrescuemap windows may show the same mapfile and save the
        same history file. Without merging, each save would drop the
        samples of the other window. Only samples of the same rescue (same
        size, not before our first sample) are taken over.
        """
        if not self.samples:
            return
        first, size = self.samples[0].time, self.samples[-1].size
        by_time = {s.time: s for s in other.samples
                   if s.size == size and s.time >= first}
        by_time.update((s.time, s) for s in self.samples)
        self.samples = sorted(by_time.values(), key=lambda s: s.time)
        self._thin()

    def rates(self) -> list[tuple[float, float]]:
        """(time, bytes per second) between consecutive samples."""
        out = []
        for a, b in zip(self.samples, self.samples[1:]):
            dt = b.time - a.time
            if dt > 0:
                out.append((b.time, (b.rescued - a.rescued) / dt))
        return out

    def average_rate(self) -> float | None:
        if len(self.samples) < 2:
            return None
        a, b = self.samples[0], self.samples[-1]
        return (b.rescued - a.rescued) / (b.time - a.time)

    # -- persistence ------------------------------------------------------

    @classmethod
    def load(cls, path: str) -> "History":
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return cls([Sample(*row) for row in data["samples"]])
        except (OSError, ValueError, KeyError, TypeError):
            return cls()

    def save(self, path: str) -> None:
        self.merge(History.load(path))
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"samples": [[s.time, s.rescued, s.bad, s.size]
                                       for s in self.samples]}, f)
            os.replace(tmp, path)
        except OSError:
            pass  # history is a convenience, never an error
