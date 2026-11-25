"""Reading mapfiles in a worker thread.

Large mapfiles of badly damaged disks have hundreds of thousands of lines
and take a noticeable time to parse. ddrescue rewrites them every few
seconds, so parsing in the main loop would freeze the window regularly.
"""

from __future__ import annotations

import os
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable

from gi.repository import GLib

from . import mapfile as mf


def describe_error(e: BaseException) -> str:
    if isinstance(e, PermissionError):
        return "permission denied"
    if isinstance(e, FileNotFoundError):
        return "file not found"
    if isinstance(e, OSError):
        return e.strerror or str(e)
    return str(e)


def file_signature(path: str) -> tuple[int, int]:
    """Changes whenever ddrescue rewrites the file."""
    st = os.stat(path)
    return (st.st_mtime_ns, st.st_size)


@dataclass
class LoadResult:
    path: str
    domain_path: str | None
    sig: tuple[int, int] | None = None      # None if the file can't be stat'ed
    mapfile: mf.Mapfile | None = None
    error: BaseException | None = None
    warning: str | None = None              # e.g. domain mapfile ignored
    unchanged: bool = False                 # sig equals known_sig; not read

    @property
    def incomplete(self) -> bool:
        """The file was caught while ddrescue was writing it."""
        return isinstance(self.error, mf.IncompleteMapfileError)


def read(path: str, domain_path: str | None,
         known_sig: tuple[int, int] | None = None) -> LoadResult:
    """Read and parse a mapfile (and its domain mapfile). Never raises.

    If the file's signature equals ``known_sig``, it is not read again and
    the result is marked ``unchanged``.
    """
    result = LoadResult(path, domain_path)
    try:
        result.sig = file_signature(path)
        if known_sig is not None and result.sig == known_sig:
            result.unchanged = True
            return result
        mapfile = mf.load(path)
        if not mapfile.blocks:
            raise mf.MapfileError("the mapfile contains no blocks")
    except (OSError, mf.MapfileError) as e:
        result.error = e
        return result
    if domain_path:
        try:
            mapfile = mf.restrict_to_domain(mapfile, mf.load(domain_path))
        except (OSError, mf.MapfileError) as e:
            result.warning = f"Domain mapfile ignored: {describe_error(e)}"
    result.mapfile = mapfile
    return result


class Loader:
    """Runs :func:`read` in a worker thread, one file at a time.

    ``callback(result, token)`` is called in the GLib main loop. A request
    made while another one runs is queued; only the newest queued request
    is kept.

    Even checking whether a file changed is done in the thread: on a network
    filesystem busy with ddrescue's writes, a single stat call can take
    seconds, and the window would freeze while it waits.
    """

    def __init__(self, callback: Callable[[LoadResult, Any], None]) -> None:
        self.callback = callback
        self.busy = False
        self._queued: tuple | None = None

    def load(self, path: str, domain_path: str | None, token: Any,
             known_sig: tuple[int, int] | None = None) -> None:
        """Read the file; with ``known_sig`` only if it changed since."""
        args = (path, domain_path, token, known_sig)
        if self.busy:
            self._queued = args
            return
        self.busy = True
        threading.Thread(target=self._run, args=args,
                         name="ddrescuemap-loader", daemon=True).start()

    def _run(self, path: str, domain_path: str | None, token: Any,
             known_sig: tuple[int, int] | None) -> None:
        try:
            result = read(path, domain_path, known_sig=known_sig)
        except Exception as e:  # noqa: BLE001
            # e.g. MemoryError or a parser bug: an exception here would end
            # the thread without a result, and busy would stay set forever
            traceback.print_exc()
            result = LoadResult(path, domain_path, error=e)
        # default priority: with the idle priority, a running animation (the
        # loading spinner) can delay the result for seconds
        GLib.idle_add(self._done, result, token, priority=GLib.PRIORITY_DEFAULT)

    def _done(self, result: LoadResult, token: Any) -> bool:
        self.busy = False
        try:
            self.callback(result, token)
        finally:
            if self._queued:
                queued, self._queued = self._queued, None
                self.load(*queued)
        return GLib.SOURCE_REMOVE
