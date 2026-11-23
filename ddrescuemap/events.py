"""Noteworthy changes of a rescue, for notifications."""

from __future__ import annotations

from dataclasses import dataclass

from . import mapfile as mf
from .units import format_duration, format_percent, format_size

# longest automatic save interval of ddrescue's --mapfile-interval
AUTO_SAVE_INTERVAL = 300.0

# statuses that mean "could not be read (yet)"
PROBLEM = (mf.NON_TRIMMED, mf.NON_SCRAPED, mf.BAD_SECTOR)


@dataclass(frozen=True)
class Event:
    kind: str        # "finished", "stopped", "phase", "errors" or "stalled"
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


def stall_threshold(save_interval: float | None) -> float:
    """Seconds without a mapfile save after which ddrescue seems stuck."""
    s = AUTO_SAVE_INTERVAL if save_interval is None else save_interval
    return max(120.0, 2 * s + 60)


class StallWatch:
    """Notices a ddrescue that stopped saving its mapfile.

    ddrescue saves the mapfile at least every save interval while it is
    working. A drive that stops responding keeps ddrescue in an
    uninterruptible read (state "D") for good; a process stopped with
    Ctrl+Z or SIGSTOP is in state "T".
    """

    def __init__(self) -> None:
        self.notified = False

    def reset(self) -> None:
        self.notified = False

    def check(self, age: float, state: str | None, pid: int,
              save_interval: float | None) -> tuple[str | None, Event | None]:
        """Banner text (None: all fine) and a notification, at most one per
        stall. ``age``: seconds since the mapfile was saved or ddrescue was
        started, whichever is later."""
        stalled = age > stall_threshold(save_interval)
        if state != "T" and not stalled:
            self.notified = False
            return None, None
        if state == "T":
            text = (f"ddrescue (PID {pid}) is stopped (Ctrl+Z or SIGSTOP). "
                    f"Continue it with fg in its terminal or kill -CONT {pid}.")
        elif state == "D":
            text = (f"No mapfile save for {format_duration(age)}. ddrescue is "
                    "waiting for the drive (uninterruptible I/O); the drive "
                    "may have stopped responding.")
        else:
            text = (f"No mapfile save for {format_duration(age)}, although "
                    f"ddrescue (PID {pid}) is still running.")
        event = None
        if stalled and not self.notified:
            self.notified = True
            event = Event("stalled", "ddrescue seems stuck", text, urgent=True)
        return text, event
