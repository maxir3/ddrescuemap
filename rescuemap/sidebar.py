"""Sidebar with the list of problem areas."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GObject, Gtk  # noqa: E402

from . import mapfile as mf  # noqa: E402
from .units import format_offset, format_size  # noqa: E402
from .widgets import Swatch  # noqa: E402

PROBLEM_STATUSES = (mf.BAD_SECTOR, mf.NON_SCRAPED, mf.NON_TRIMMED)


# ---------------------------------------------------------------- areas


class AreaItem(GObject.Object):
    def __init__(self, block: mf.Block) -> None:
        super().__init__()
        self.block = block


class AreaModel(GObject.Object, Gio.ListModel):
    """List model over a plain Python list; items are created on demand,
    so that even 100 000 areas cost nothing until they are scrolled to."""

    def __init__(self) -> None:
        super().__init__()
        self._areas: list[mf.Block] = []

    def set_areas(self, areas: list[mf.Block]) -> None:
        old = self._areas
        if areas == old:
            return
        # report only the changed middle part, so that the list keeps its
        # scroll position when ddrescue updates the mapfile
        prefix = 0
        limit = min(len(old), len(areas))
        while prefix < limit and old[prefix] == areas[prefix]:
            prefix += 1
        suffix = 0
        while (suffix < limit - prefix
               and old[-1 - suffix] == areas[-1 - suffix]):
            suffix += 1
        self._areas = areas
        self.items_changed(prefix, len(old) - prefix - suffix,
                           len(areas) - prefix - suffix)

    def do_get_item_type(self):
        return AreaItem.__gtype__

    def do_get_n_items(self) -> int:
        return len(self._areas)

    def do_get_item(self, i: int):
        if 0 <= i < len(self._areas):
            return AreaItem(self._areas[i])
        return None


class AreasPanel(Gtk.Box):
    """Problem areas of the rescue; activating one shows it on the map."""

    def __init__(self, on_activate: Callable[[mf.Block], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.on_activate = on_activate
        self.mapfile: mf.Mapfile | None = None
        self.binary = False

        filters = Gtk.Box(spacing=4, halign=Gtk.Align.START, margin_start=12,
                          margin_end=12, margin_top=6)
        self.toggles: dict[str, Gtk.ToggleButton] = {}
        for s in PROBLEM_STATUSES:
            box = Gtk.Box(spacing=6)
            box.append(Swatch(s, 10))
            box.append(Gtk.Label(label={"-": "Bad", "/": "Non-scraped",
                                        "*": "Non-trimmed"}[s]))
            t = Gtk.ToggleButton(child=box, active=True,
                                 tooltip_text=f"Show {mf.STATUS_NAMES[s].lower()}")
            t.add_css_class("flat")
            t.add_css_class("small-toggle")
            t.connect("toggled", lambda *_: self._refresh())
            filters.append(t)
            self.toggles[s] = t
        self.append(filters)

        self.count_label = Gtk.Label(xalign=0, margin_start=14)
        self.count_label.add_css_class("dim-label")
        self.count_label.add_css_class("caption")
        self.append(self.count_label)

        self.model = AreaModel()
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.listview = Gtk.ListView(
            model=Gtk.NoSelection(model=self.model), factory=factory,
            single_click_activate=True)
        self.listview.add_css_class("navigation-sidebar")
        self.listview.connect("activate", self._on_activate)

        self.stack = Gtk.Stack()
        self.stack.add_named(Gtk.ScrolledWindow(child=self.listview,
                                                vexpand=True), "list")
        empty = Adw.StatusPage(icon_name="emblem-ok-symbolic",
                               title="No Problem Areas")
        empty.add_css_class("compact")
        self.stack.add_named(empty, "empty")
        self.append(self.stack)

    def _setup_row(self, _f, item) -> None:
        row = Gtk.Box(spacing=8, margin_top=2, margin_bottom=2)
        row.append(Swatch(mf.BAD_SECTOR, 10))
        pos = Gtk.Label(xalign=0, hexpand=True)
        pos.add_css_class("numeric")
        row.append(pos)
        size = Gtk.Label(xalign=1)
        size.add_css_class("numeric")
        size.add_css_class("dim-label")
        row.append(size)
        item.set_child(row)

    def _bind_row(self, _f, item) -> None:
        block = item.get_item().block
        row = item.get_child()
        swatch = row.get_first_child()
        pos = swatch.get_next_sibling()
        size = pos.get_next_sibling()
        swatch.set_status(block.status)
        pos.set_label(format_offset(block.pos))
        size.set_label(format_size(block.size, self.binary))
        row.set_tooltip_text(f"{mf.STATUS_NAMES[block.status]}: "
                             f"{format_offset(block.pos)} – "
                             f"{format_offset(block.pos + block.size)}")

    def _on_activate(self, _lv, position: int) -> None:
        item = self.model.get_item(position)
        if item:
            self.on_activate(item.block)

    def update(self, m: mf.Mapfile | None, binary: bool) -> None:
        self.mapfile = m
        if binary != self.binary:
            self.binary = binary
            self.model.set_areas([])  # rebind all rows with the new units
        self._refresh()

    def _refresh(self) -> None:
        m = self.mapfile
        statuses = "".join(s for s, t in self.toggles.items() if t.get_active())
        areas = m.areas(statuses) if m and statuses else []
        self.model.set_areas(areas)
        total = sum(a.size for a in areas)
        n = len(areas)
        self.count_label.set_label(
            f"{n} area{'s' if n != 1 else ''} · {format_size(total, self.binary)}"
            if n else "")
        self.stack.set_visible_child_name("list" if n else "empty")


class Sidebar(Gtk.Box):
    def __init__(self, on_area: Callable[[mf.Block], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("sidebar-pane")
        self.stack = Adw.ViewStack(vexpand=True)
        self.areas = AreasPanel(on_area)
        self.stack.add_titled_with_icon(self.areas, "areas", "Problem Areas",
                                        "dialog-warning-symbolic")
        if hasattr(Adw, "InlineViewSwitcher"):  # libadwaita >= 1.7
            switcher = Adw.InlineViewSwitcher(stack=self.stack)
        else:
            switcher = Adw.ViewSwitcher(stack=self.stack,
                                        policy=Adw.ViewSwitcherPolicy.WIDE)
        switcher.set_margin_top(8)
        switcher.set_margin_start(12)
        switcher.set_margin_end(12)
        self.append(switcher)
        self.append(self.stack)

    def update(self, m: mf.Mapfile | None, binary: bool) -> None:
        self.areas.update(m, binary)

    def redraw(self) -> None:
        self.areas.listview.queue_draw()
