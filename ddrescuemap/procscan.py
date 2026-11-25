"""Find running GNU ddrescue processes and their mapfiles via /proc.

ddrescue is invoked as ``ddrescue [options] infile outfile [mapfile]``. The
command line of a process is world-readable in /proc even if the process
runs as root, so the mapfile can be found without privileges. Only relative
paths need the process' working directory (``/proc/<pid>/cwd``), which is
not accessible for processes of other users.

This module has no GUI dependencies.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass

# Options of ddrescue 1.30 that take an argument (``ddrescue --help``).
SHORT_WITH_ARG = set("abceEFHiKmorsTxXZ")
SHORT_OPTIONAL_ARG = set("P")  # only attached: -P5
LONG_WITH_ARG = {
    "min-read-rate", "sector-size", "cluster-size", "max-bad-areas",
    "max-error-rate", "fill-mode", "test-mode", "input-position", "skip-size",
    "domain-mapfile", "output-position", "retry-passes", "size", "timeout",
    "extend-outfile", "max-read-errors", "max-read-rate", "bad-sector-data",
    "continue-on-errno", "cpass", "delay-slow", "log-events", "log-rates",
    "log-reads", "mapfile-interval", "max-slow-reads", "pause-on-error",
    "pause-on-pass",
    # older spellings
    "max-errors", "logfile-size",
}
LONG_OPTIONAL_ARG = {"data-preview"}
LONG_NO_ARG = {
    "help", "version", "try-again", "binary-prefixes", "complete-only",
    "idirect", "odirect", "force", "generate-mode", "check-input-size",
    "check-on-error", "loose-domain", "retrim", "no-scrape", "no-sweep",
    "no-trim", "reopen-on-error", "preallocate", "quiet", "reverse", "sparse",
    "truncate", "unidirectional", "verbose", "ignore-write-errors",
    "compare-before-write", "synchronous", "ask", "command-mode",
    "reset-slow", "same-file",
}
SHORT_TO_LONG = {"m": "domain-mapfile", "H": "test-mode"}


@dataclass(frozen=True)
class ParsedArgs:
    positional: list[str]
    options: dict[str, str]  # long option name -> value (last one wins)


def _match_long(name: str) -> str:
    """Resolve an abbreviated long option like GNU ddrescue's arg parser."""
    known = LONG_WITH_ARG | LONG_OPTIONAL_ARG | LONG_NO_ARG
    if name in known:
        return name
    candidates = [k for k in known if k.startswith(name)]
    return candidates[0] if len(candidates) == 1 else name


def parse_args(argv: list[str]) -> ParsedArgs:
    """Split a ddrescue command line (without argv[0]) into its parts."""
    positional: list[str] = []
    options: dict[str, str] = {}
    i = 0
    while i < len(argv):
        arg = argv[i]
        i += 1
        if arg == "--":
            positional.extend(argv[i:])
            break
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            name = _match_long(name)
            if name in LONG_WITH_ARG and not eq:
                value = argv[i] if i < len(argv) else ""
                i += 1
            options[name] = value
        elif arg.startswith("-") and len(arg) > 1:
            j = 1
            while j < len(arg):
                c = arg[j]
                j += 1
                if c in SHORT_WITH_ARG:
                    if j < len(arg):
                        value = arg[j:]
                    else:
                        value = argv[i] if i < len(argv) else ""
                        i += 1
                    options[SHORT_TO_LONG.get(c, c)] = value
                    break
                if c in SHORT_OPTIONAL_ARG:
                    options[c] = arg[j:]
                    break
                options[c] = ""
        else:
            positional.append(arg)
    return ParsedArgs(positional, options)


@dataclass(frozen=True)
class RescueProcess:
    pid: int
    uid: int
    infile: str | None
    outfile: str | None
    mapfile: str | None          # absolute if it could be resolved
    domain_mapfile: str | None
    cwd: str | None              # None if not accessible
    cmdline: str
    # --mapfile-interval save interval in seconds; None: automatic
    # (30 s to 5 min depending on the mapfile size)
    mapfile_interval: float | None = None
    # checked once by the scan; on a network share busy with ddrescue's
    # writes, every file access can take seconds
    mapfile_readable: bool = False

    @property
    def has_mapfile(self) -> bool:
        return self.mapfile is not None

    @property
    def mapfile_resolved(self) -> bool:
        return self.mapfile is not None and os.path.isabs(self.mapfile)

    @property
    def problem(self) -> str | None:
        """Why the mapfile of this process cannot be shown, or None."""
        if not self.has_mapfile:
            return "started without a mapfile"
        if not self.mapfile_resolved:
            return ("relative path; the working directory of this process "
                    "is not accessible – open the file manually")
        if not self.mapfile_readable:
            return f"{self.mapfile} is not readable"
        return None


def _split_cmdline(raw: bytes) -> list[str]:
    parts = raw.split(b"\0")
    if parts and parts[-1] == b"":
        parts.pop()
    return [p.decode(errors="surrogateescape") for p in parts]


def _resolve(path: str | None, cwd: str | None) -> str | None:
    if path is None or os.path.isabs(path):
        return path
    if cwd is None:
        return path  # stays relative: cannot be resolved
    return os.path.normpath(os.path.join(cwd, path))


def read_process(pid: int, proc_root: str = "/proc") -> RescueProcess | None:
    """Return the ddrescue process with this PID, or None."""
    base = f"{proc_root}/{pid}"
    try:
        with open(f"{base}/comm", encoding="utf-8", errors="replace") as f:
            if f.read().strip() != "ddrescue":
                return None
        with open(f"{base}/cmdline", "rb") as f:
            argv = _split_cmdline(f.read())
        uid = os.stat(base).st_uid
    except OSError:
        return None
    if not argv:
        return None  # zombie or kernel thread
    try:
        cwd: str | None = os.readlink(f"{base}/cwd")
    except OSError:
        cwd = None
    args = parse_args(argv[1:])
    pos = args.positional
    mapfile = _resolve(pos[2], cwd) if len(pos) > 2 else None
    return RescueProcess(
        pid=pid,
        uid=uid,
        infile=_resolve(pos[0], cwd) if len(pos) > 0 else None,
        outfile=_resolve(pos[1], cwd) if len(pos) > 1 else None,
        mapfile=mapfile,
        domain_mapfile=_resolve(args.options.get("domain-mapfile"), cwd),
        cwd=cwd,
        cmdline=" ".join(argv),
        mapfile_interval=save_interval(args.options.get("mapfile-interval")),
        mapfile_readable=(mapfile is not None and os.path.isabs(mapfile)
                          and os.access(mapfile, os.R_OK)),
    )


# Any user can start a process named ddrescue with any command line: keep
# the numbers short, so they can neither overflow nor take long to convert.
_INTERVAL = re.compile(r"(\d{1,9})(?:/(\d{1,9})|\.(\d{1,9}))?([smhd]?)")
_UNIT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_interval(text: str) -> float | None:
    """Parse an interval like ddrescue: ``30``, ``1.5m``, ``1/2h``, ``2d``."""
    m = _INTERVAL.fullmatch(text.strip())
    if not m:
        return None
    num, den, frac, unit = m.groups()
    value = float(f"{num}.{frac}") if frac else int(num)
    if den:
        if int(den) == 0:
            return None
        value = int(num) / int(den)
    return value * _UNIT[unit]


def save_interval(option: str | None) -> float | None:
    """Save interval of ``--mapfile-interval=[SAVE][,SYNC]``; None: auto."""
    if option is None:
        return None
    save = option.split(",")[0].strip()
    if save in ("", "-1"):
        return None
    return parse_interval(save)


@dataclass(frozen=True)
class ProcessStatus:
    state: str          # "R", "S", "D" (uninterruptible I/O), "T" (stopped), …
    start_time: float   # Unix time


def process_status(pid: int, proc_root: str = "/proc") -> ProcessStatus | None:
    """Scheduler state and start time of a process, or None if it is gone."""
    try:
        with open(f"{proc_root}/{pid}/stat", encoding="utf-8",
                  errors="replace") as f:
            stat = f.read()
        # the command name may contain spaces and parentheses
        fields = stat[stat.rindex(")") + 2:].split()
        with open(f"{proc_root}/stat", encoding="utf-8") as f:
            btime = next(int(line.split()[1]) for line in f
                         if line.startswith("btime "))
        start = btime + int(fields[19]) / os.sysconf("SC_CLK_TCK")
        return ProcessStatus(fields[0], start)
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def find_rescues(proc_root: str = "/proc") -> list[RescueProcess]:
    """All running ddrescue processes, sorted by PID.

    Checks whether each mapfile is readable, which can take seconds on a
    busy network share: the window calls this outside the main loop.
    """
    result = []
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return result
    for name in entries:
        if name.isdigit():
            try:
                p = read_process(int(name), proc_root)
            except Exception as e:  # noqa: BLE001
                # the command line comes from any user; one odd process
                # must not break the detection of all others
                print(f"ddrescuemap: skipping process {name}: {e!r}",
                      file=sys.stderr)
                continue
            if p is not None:
                result.append(p)
    return sorted(result, key=lambda p: p.pid)


def is_running(pid: int, proc_root: str = "/proc") -> bool:
    """True if a ddrescue process with this PID still exists."""
    try:
        with open(f"{proc_root}/{pid}/comm", encoding="utf-8",
                  errors="replace") as f:
            return f.read().strip() == "ddrescue"
    except OSError:
        return False
