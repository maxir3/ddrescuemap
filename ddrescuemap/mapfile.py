"""Parsing and analysis of GNU ddrescue mapfiles.

A mapfile looks like this (comments start with '#'):

    # Mapfile. Created by GNU ddrescue version 1.30
    # Command line: ddrescue /dev/sdb disk.img disk.map
    # Start time:   2026-11-22 21:15:19
    # Current time: 2026-11-22 21:15:42
    # Copying non-tried blocks... Pass 1 (forwards)
    # current_pos  current_status  current_pass
    0x02013C00     ?               1
    #      pos        size  status
    0x00000000  0x01000000  +
    0x01000000  0x00010000  -

The first non-comment line is the status line, all following lines are
blocks. ``current_pass`` is missing in mapfiles of older ddrescue versions.

This module has no GUI dependencies.
"""

from __future__ import annotations

import bisect
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import NamedTuple

# Block statuses as used in the mapfile.
NON_TRIED = "?"
NON_TRIMMED = "*"
NON_SCRAPED = "/"
BAD_SECTOR = "-"
FINISHED = "+"
# Internal status for areas excluded by a domain mapfile (not a ddrescue char).
OUTSIDE_DOMAIN = "o"

BLOCK_STATUSES = (FINISHED, NON_TRIED, NON_TRIMMED, NON_SCRAPED, BAD_SECTOR)
ALL_STATUSES = BLOCK_STATUSES + (OUTSIDE_DOMAIN,)

STATUS_NAMES = {
    FINISHED: "Rescued",
    NON_TRIED: "Non-tried",
    NON_TRIMMED: "Non-trimmed",
    NON_SCRAPED: "Non-scraped",
    BAD_SECTOR: "Bad sectors",
    OUTSIDE_DOMAIN: "Outside domain",
}

# Meaning of current_status in the status line.
PHASE_NAMES = {
    "?": "Copying non-tried blocks",
    "*": "Trimming non-trimmed blocks",
    "/": "Scraping non-scraped blocks",
    "-": "Retrying bad sectors",
    "F": "Filling specified blocks",
    "G": "Generating approximate mapfile",
    "+": "Finished",
}

# Bit per status, used for the per-cell presence masks.
STATUS_BITS = {s: 1 << i for i, s in enumerate(ALL_STATUSES)}


class MapfileError(ValueError):
    """The file is not a valid ddrescue mapfile."""


class IncompleteMapfileError(MapfileError):
    """The file looks truncated, e.g. because ddrescue is just writing it."""


def parse_number(token: str) -> int:
    """Parse a number like ddrescue writes it (C ``strtoll`` with base 0)."""
    t = token.strip().replace("_", "")
    if not t:
        raise ValueError("empty number")
    if t[0] in "+-":
        raise ValueError(f"signed number not allowed: {token!r}")
    low = t.lower()
    if low.startswith("0x"):
        return int(t[2:], 16)
    if len(t) > 1 and t[0] == "0":
        return int(t[1:], 8)
    return int(t, 10)


class Block(NamedTuple):
    pos: int
    size: int
    status: str

    @property
    def end(self) -> int:
        return self.pos + self.size


@dataclass
class Mapfile:
    blocks: list[Block]
    current_pos: int = 0
    current_status: str = "?"
    current_pass: int | None = None
    version: str | None = None
    command_line: str | None = None
    start_time: str | None = None
    current_time: str | None = None
    path: str | None = None
    mtime: float | None = None   # modification time if read from a file
    totals: dict[str, int] = field(init=False)
    bad_areas: int = field(init=False)
    _starts: list[int] = field(init=False, repr=False)
    _ends: list[int] = field(init=False, repr=False)
    _bits: list[int] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        _ensure_sorted(self.blocks)
        self._starts = [b.pos for b in self.blocks]
        # parallel lists for the hot loop in cell_masks()
        self._ends = [b.pos + b.size for b in self.blocks]
        self._bits = [STATUS_BITS[b.status] for b in self.blocks]
        self.totals = {s: 0 for s in ALL_STATUSES}
        self.bad_areas = 0
        prev: Block | None = None
        for b in self.blocks:
            self.totals[b.status] += b.size
            # adjacent bad blocks count as one area, like ddrescue does
            if b.status == BAD_SECTOR and not (
                prev and prev.status == BAD_SECTOR and prev.end == b.pos
            ):
                self.bad_areas += 1
            prev = b

    # -- basic properties -------------------------------------------------

    @property
    def start(self) -> int:
        return self.blocks[0].pos if self.blocks else 0

    @property
    def end(self) -> int:
        return self.blocks[-1].end if self.blocks else 0

    @property
    def size(self) -> int:
        """Size of the area covered by the mapfile (the input size)."""
        return self.end - self.start

    @property
    def domain_size(self) -> int:
        return self.size - self.totals[OUTSIDE_DOMAIN]

    @property
    def rescued_fraction(self) -> float:
        d = self.domain_size
        return self.totals[FINISHED] / d if d else 0.0

    @property
    def pending(self) -> int:
        """Bytes that are not yet rescued (inside the domain)."""
        return self.domain_size - self.totals[FINISHED]

    @property
    def phase(self) -> str:
        return PHASE_NAMES.get(self.current_status, f"Status {self.current_status!r}")

    @property
    def finished(self) -> bool:
        return self.current_status == "+"

    @property
    def current_timestamp(self) -> float | None:
        """The "Current time" header as Unix time (local time zone)."""
        if not self.current_time:
            return None
        try:
            dt = datetime.strptime(self.current_time, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
        return dt.timestamp()

    @property
    def saved_timestamp(self) -> float | None:
        """When ddrescue saved this state, as Unix time.

        The file's modification time if known: the "Current time" header is
        local time without a time zone and jumps by an hour when daylight
        saving time begins or ends, which would distort rates and history
        during long rescues.
        """
        return self.mtime if self.mtime is not None else self.current_timestamp

    # -- queries ----------------------------------------------------------

    def _first_index(self, pos: int) -> int:
        """Index of the first block that ends after ``pos``."""
        i = bisect.bisect_right(self._starts, pos) - 1
        return max(i, 0)

    def stats_in_range(self, start: int, end: int) -> dict[str, int]:
        """Bytes per status within [start, end)."""
        result = {s: 0 for s in ALL_STATUSES}
        if end <= start:
            return result
        for i in range(self._first_index(start), len(self.blocks)):
            b = self.blocks[i]
            if b.pos >= end:
                break
            overlap = min(b.end, end) - max(b.pos, start)
            if overlap > 0:
                result[b.status] += overlap
        return result

    def areas(self, statuses: str) -> list[Block]:
        """Contiguous areas with one of the given statuses, in order.

        Adjacent blocks with the same status are merged into one area.
        """
        result: list[Block] = []
        for b in self.blocks:
            if b.status not in statuses:
                continue
            if result and result[-1].status == b.status \
                    and result[-1].pos + result[-1].size == b.pos:
                last = result[-1]
                result[-1] = Block(last.pos, last.size + b.size, b.status)
            else:
                result.append(b)
        return result

    def cell_masks(self, start: int, end: int, ncells: int) -> bytearray:
        """Status presence bit masks for ``ncells`` equal cells in [start, end).

        Cell ``i`` covers ``[cell_start(i), cell_start(i + 1))`` (see
        :func:`cell_start`). Every bit in a mask stands for a status that is
        present somewhere in the cell (see ``STATUS_BITS``).
        """
        masks = bytearray(ncells)
        span = end - start
        if ncells <= 0 or span <= 0:
            return masks
        starts, ends, bits = self._starts, self._ends, self._bits
        for i in range(self._first_index(start), len(starts)):
            a = starts[i]
            if a >= end:
                break
            z = ends[i]
            if a < start:
                a = start
            if z > end:
                z = end
            if z <= a:
                continue
            bit = bits[i]
            c0 = (a - start) * ncells // span        # cell_of(a)
            c1 = (z - 1 - start) * ncells // span    # cell_of(z - 1)
            masks[c0] |= bit
            if c1 > c0:
                masks[c1] |= bit
                if c1 - c0 > 1:
                    # blocks don't overlap, so inner cells contain only this block
                    masks[c0 + 1:c1] = bytes((bit,)) * (c1 - c0 - 1)
        return masks
        for i in range(self._first_index(start), len(self.blocks)):
            b = self.blocks[i]
            if b.pos >= end:
                break
            a = max(b.pos, start)
            z = min(b.end, end)
            if z <= a:
                continue
            bit = STATUS_BITS[b.status]
            c0 = cell_of(a, start, span, ncells)
            c1 = cell_of(z - 1, start, span, ncells)
            masks[c0] |= bit
            if c1 > c0:
                masks[c1] |= bit
                if c1 - c0 > 1:
                    # blocks don't overlap, so inner cells contain only this block
                    masks[c0 + 1:c1] = bytes((bit,)) * (c1 - c0 - 1)
        return masks


def cell_of(pos: int, start: int, span: int, ncells: int) -> int:
    """Index of the cell that contains byte ``pos``."""
    return (pos - start) * ncells // span


def cell_start(i: int, start: int, span: int, ncells: int) -> int:
    """First byte of cell ``i`` (the inverse of :func:`cell_of`)."""
    return start + (i * span + ncells - 1) // ncells


def parse(text: str, path: str | None = None) -> Mapfile:
    """Parse the contents of a mapfile."""
    if text and not text.endswith("\n"):
        raise IncompleteMapfileError("file does not end with a newline")
    status_line: list[str] | None = None
    blocks: list[Block] = []
    meta: dict[str, str] = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            _parse_comment(line[1:].strip(), meta)
            continue
        fields = line.split()
        if status_line is None:
            if len(fields) not in (2, 3):
                raise MapfileError(f"line {lineno}: invalid status line")
            status_line = fields
            continue
        if len(fields) != 3 or fields[2] not in BLOCK_STATUSES:
            raise MapfileError(f"line {lineno}: invalid block line")
        p, z = fields[0], fields[1]
        try:
            if p[:2] == "0x" and z[:2] == "0x":  # fast path: what ddrescue writes
                pos, size = int(p, 16), int(z, 16)
            else:
                pos, size = parse_number(p), parse_number(z)
        except ValueError as e:
            raise MapfileError(f"line {lineno}: {e}") from None
        if size > 0:
            blocks.append(Block(pos, size, fields[2]))
    if status_line is None:
        raise IncompleteMapfileError("no status line found")
    try:
        current_pos = parse_number(status_line[0])
        current_pass = int(status_line[2]) if len(status_line) == 3 else None
    except ValueError as e:
        raise MapfileError(f"invalid status line: {e}") from None
    _check_blocks(blocks)
    return Mapfile(
        blocks=blocks,
        current_pos=current_pos,
        current_status=status_line[1],
        current_pass=current_pass,
        version=meta.get("version"),
        command_line=meta.get("command_line"),
        start_time=meta.get("start_time"),
        current_time=meta.get("current_time"),
        path=path,
    )


def _parse_comment(c: str, meta: dict[str, str]) -> None:
    prefix = "Mapfile. Created by GNU ddrescue version "
    if c.startswith(prefix):
        meta["version"] = c[len(prefix):].strip()
    for key, label in (("command_line", "Command line:"),
                       ("start_time", "Start time:"),
                       ("current_time", "Current time:")):
        if c.startswith(label):
            meta[key] = c[len(label):].strip()


def _ensure_sorted(blocks: list[Block]) -> None:
    """Sort by position; ddrescue writes them sorted, so usually a no-op."""
    if any(a.pos > b.pos for a, b in zip(blocks, blocks[1:])):
        blocks.sort(key=lambda b: b.pos)


def _check_blocks(blocks: list[Block]) -> None:
    _ensure_sorted(blocks)
    for prev, cur in zip(blocks, blocks[1:]):
        if cur.pos < prev.pos + prev.size:
            raise MapfileError(
                f"overlapping blocks at 0x{prev.pos:X} and 0x{cur.pos:X}")


def load(path: str | os.PathLike[str]) -> Mapfile:
    """Read and parse a mapfile.

    ddrescue rewrites the mapfile in place, so a read can catch it half
    written. Raises :class:`IncompleteMapfileError` if the file changed
    while it was read.
    """
    with open(path, "rb") as f:
        before = os.fstat(f.fileno())
        data = f.read()
        after = os.fstat(f.fileno())
    if (len(data) != after.st_size
            or (before.st_mtime_ns, before.st_size)
            != (after.st_mtime_ns, after.st_size)):
        raise IncompleteMapfileError("the file changed while it was read")
    m = parse(data.decode("ascii", errors="replace"), os.fspath(path))
    m.mtime = after.st_mtime_ns / 1e9
    return m


def looks_truncated(old: Mapfile, new: Mapfile) -> bool:
    """True if ``new`` may be a partial read of a newer version of ``old``.

    During a rescue a mapfile never gets shorter and the rescued amount
    never shrinks. A read that ends exactly at a line break while ddrescue
    is writing the file passes all syntax checks but lacks the last blocks.
    """
    return new.end < old.end or new.totals[FINISHED] < old.totals[FINISHED]


def restrict_to_domain(mapfile: Mapfile, domain: Mapfile) -> Mapfile:
    """Mark everything outside the finished blocks of ``domain`` as outside.

    This is what ddrescue does with ``--domain-mapfile``: only areas marked
    finished ('+') in the domain mapfile belong to the rescue domain.
    """
    ranges = [(b.pos, b.end) for b in domain.blocks if b.status == FINISHED]
    out: list[Block] = []
    for b in mapfile.blocks:
        pos = b.pos
        for r0, r1 in ranges:
            if r1 <= pos or r0 >= b.end:
                continue
            if r0 > pos:
                out.append(Block(pos, r0 - pos, OUTSIDE_DOMAIN))
                pos = r0
            z = min(r1, b.end)
            out.append(Block(pos, z - pos, b.status))
            pos = z
        if pos < b.end:
            out.append(Block(pos, b.end - pos, OUTSIDE_DOMAIN))
    return Mapfile(
        blocks=_merge(out),
        current_pos=mapfile.current_pos,
        current_status=mapfile.current_status,
        current_pass=mapfile.current_pass,
        version=mapfile.version,
        command_line=mapfile.command_line,
        start_time=mapfile.start_time,
        current_time=mapfile.current_time,
        path=mapfile.path,
        mtime=mapfile.mtime,
    )


def _merge(blocks: list[Block]) -> list[Block]:
    merged: list[Block] = []
    for b in blocks:
        if merged and merged[-1].status == b.status and merged[-1].end == b.pos:
            last = merged.pop()
            b = Block(last.pos, last.size + b.size, b.status)
        merged.append(b)
    return merged
