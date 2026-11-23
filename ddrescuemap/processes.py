"""Lists of detected ddrescue processes (header popover and empty page)."""

from __future__ import annotations

import os
from html import escape
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .procscan import RescueProcess  # noqa: E402


class ProcessList(Gtk.ListBox):
    """A boxed list of ddrescue processes; activating a row opens it."""

    def __init__(self, on_open: Callable[[RescueProcess], None],
                 show_placeholder: bool) -> None:
        super().__init__(selection_mode=Gtk.SelectionMode.NONE)
        self.add_css_class("boxed-list")
        self.on_open = on_open
        self.show_placeholder = show_placeholder
        self.connect("row-activated", self._on_row)

    def set_processes(self, processes: list[RescueProcess],
                      current_pid: int | None) -> None:
        while (row := self.get_row_at_index(0)) is not None:
            self.remove(row)
        if not processes and self.show_placeholder:
            row = Adw.ActionRow(title="No ddrescue process found",
                                subtitle="ddrescuemap checks every few seconds")
            row.add_css_class("dim-label")
            self.append(row)
        for p in processes:
            self.append(_row(p, current_pid))

    def _on_row(self, _lb, row) -> None:
        p = getattr(row, "process", None)
        if p and p.problem is None:
            self.on_open(p)


def _row(p: RescueProcess, current_pid: int | None) -> Gtk.Widget:
    devices = " → ".join(x for x in (p.infile, p.outfile) if x)
    title = os.path.basename(p.mapfile) if p.mapfile else "No mapfile"
    problem = p.problem
    subtitle = f"PID {p.pid} · {devices}"
    if problem:
        subtitle += f"\n{problem}"
    row = Adw.ActionRow(title=escape(title), subtitle=escape(subtitle),
                        activatable=problem is None, subtitle_lines=3)
    row.process = p
    if problem:
        icon = "dialog-warning-symbolic"
    elif p.pid == current_pid:
        icon = "object-select-symbolic"
    else:
        icon = "go-next-symbolic"
    row.add_suffix(Gtk.Image(icon_name=icon))
    return row
