"""The block map card: overview strip, block grid, inspector and zoom."""

from __future__ import annotations

from html import escape

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from . import mapfile as mf  # noqa: E402
from .colors import status_hex  # noqa: E402
from .units import format_offset, format_percent, format_size  # noqa: E402
from .widgets import BlockGrid, OverviewBar  # noqa: E402


class MapView(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                         vexpand=True)
        self.add_css_class("card")
        self.add_css_class("map-card")
        self.mapfile: mf.Mapfile | None = None
        self.binary = False
        self._hover: tuple[int, int] | None = None
        self._selected: tuple[int, int] | None = None

        self.overview = OverviewBar()
        self.overview.connect("seek", lambda _w, pos: self.grid.center_on(pos))
        self.append(self.overview)

        self.grid = BlockGrid()
        self.grid.connect("view-changed", self._on_view_changed)
        self.grid.connect("cell-hovered", self._on_cell_hovered)
        self.grid.connect("cell-selected", self._on_cell_selected)
        # the number of cells depends on the size: refresh "per cell" info
        self.grid.connect("resize", lambda *_: self.update_inspector())
        self.append(self.grid)

        footer = Gtk.Box(spacing=8)
        self.inspector = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.inspector.add_css_class("numeric")
        self.inspector.add_css_class("caption")
        footer.append(self.inspector)
        zoom_box = Gtk.Box(valign=Gtk.Align.CENTER)
        zoom_box.add_css_class("linked")
        for icon, action, tip in (
                ("zoom-out-symbolic", "win.zoom-out", "Zoom Out (Ctrl+−)"),
                ("zoom-original-symbolic", "win.zoom-reset",
                 "Show Everything (Ctrl+0)"),
                ("zoom-in-symbolic", "win.zoom-in", "Zoom In (Ctrl++)")):
            b = Gtk.Button(icon_name=icon, action_name=action,
                           tooltip_text=tip)
            b.add_css_class("flat")
            zoom_box.append(b)
        footer.append(zoom_box)
        self.append(footer)

    def set_mapfile(self, m: mf.Mapfile | None, new_file: bool = False) -> None:
        if new_file:
            self._selected = None
            self.grid.clear_selection()
        self.mapfile = m
        self.grid.set_mapfile(m)
        self.overview.set_mapfile(m)
        self.update_inspector()

    def set_binary(self, binary: bool) -> None:
        self.binary = binary
        self.update_inspector()

    def redraw(self) -> None:
        self.grid.queue_draw()
        self.overview.queue_draw()
        self.update_inspector()

    def _size(self, n: int) -> str:
        return format_size(n, self.binary)

    def update_inspector(self) -> None:
        m = self.mapfile
        if not m:
            self.inspector.set_markup("")
            return
        rng = self._hover or self._selected
        if rng is None:
            start, end = self.grid.view
            n = self.grid.ncells or 1
            text = (f"Showing {format_offset(start)} – {format_offset(end)} · "
                    f"{self._size(end - start)} · "
                    f"{self._size((end - start) // n)} per cell")
            if self.grid.zoomed:
                text += f" · zoom {m.size / max(end - start, 1):.1f}×"
            self.inspector.set_markup(f"<span alpha='70%'>{escape(text)}</span>")
            return
        start, end = rng
        stats = m.stats_in_range(start, end)
        total = max(end - start, 1)
        dark = Adw.StyleManager.get_default().get_dark()
        parts = [f"<b>{escape(format_offset(start))} – "
                 f"{escape(format_offset(end))}</b> · "
                 f"{escape(self._size(end - start))}"]
        for s in mf.ALL_STATUSES:
            if stats[s]:
                parts.append(f"<span foreground='{status_hex(s, dark)}'>■</span> "
                             f"{escape(mf.STATUS_NAMES[s])} "
                             f"{escape(format_percent(stats[s] / total))}")
        self.inspector.set_markup("   ".join(parts))

    def _on_view_changed(self, grid) -> None:
        self.overview.set_view(*grid.view)
        self.update_inspector()

    def _on_cell_hovered(self, _grid, start, end) -> None:
        self._hover = None if start < 0 else (start, end)
        self.update_inspector()

    def _on_cell_selected(self, _grid, start, end) -> None:
        self._selected = None if start < 0 else (start, end)
        self.update_inspector()
