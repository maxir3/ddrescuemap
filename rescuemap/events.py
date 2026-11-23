"""Noteworthy changes of a rescue, for notifications."""

from __future__ import annotations

from dataclasses import dataclass

from . import mapfile as mf
from .units import format_percent, format_size

# statuses that mean "could not be read (yet)"
PROBLEM = (mf.NON_TRIMMED, mf.NON_SCRAPED, mf.BAD_SECTOR)


@dataclass(frozen=True)
class Event:
    kind: str        # "finished", "stopped", "phase" or "errors"
    title: str
    body: str
    urgent: bool = False


def problem_bytes(m: mf.Mapfile) -> int:
    return sum(m.totals[s] for s in PROBLEM)


def _result(m: mf.Mapfile, binary: bool) -> str:
    bad = m.totals[mf.BAD_SECTOR]
    text = f"{format_percent(m.rescued_fraction)} rescued"
    if bad:
        n = m.bad_areas
        text += (f", {format_size(bad, binary)} in {n} bad "
                 f"area{'s' if n != 1 else ''}")
    else:
        text += ", no bad sectors"
    return text


def compare(old: mf.Mapfile, new: mf.Mapfile, binary: bool = False) -> list[Event]:
    """Events between two consecutive states of the same mapfile."""
    events = []
    if new.finished and not old.finished:
        events.append(Event("finished", "Rescue finished",
                            _result(new, binary), urgent=True))
    elif new.current_status != old.current_status and not new.finished:
        pass_ = f" (pass {new.current_pass})" if new.current_pass else ""
        events.append(Event("phase", f"ddrescue: {new.phase}{pass_}",
                            _result(new, binary)))
    return events


def new_errors(m: mf.Mapfile, notified: int, binary: bool = False) -> Event | None:
    """Event if more bytes are unreadable than at the last notification
    (``notified`` bytes), so that throttled notifications add up."""
    now = problem_bytes(m)
    if now <= notified:
        return None
    return Event("errors", "New read errors",
                 f"{format_size(now - notified, binary)} more could not be "
                 f"read; {format_size(now, binary)} unreadable so far.")


def process_ended(m: mf.Mapfile, pid: int, binary: bool = False) -> Event:
    if m.finished:
        return Event("finished", "Rescue finished", _result(m, binary),
                     urgent=True)
    return Event("stopped", f"ddrescue (PID {pid}) stopped",
                 f"Stopped while {m.phase.lower()}: {_result(m, binary)}.",
                 urgent=True)


class ErrorThrottle:
    """Lets an "errors" event through at most every ``interval`` seconds."""

    def __init__(self, interval: float = 300.0) -> None:
        self.interval = interval
        self._last: float | None = None

    def allow(self, now: float) -> bool:
        if self._last is None or now - self._last >= self.interval:
            self._last = now
            return True
        return False

    def reset(self) -> None:
        self._last = None
