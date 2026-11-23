"""Sidebar with the list of problem areas and the progress history."""

from __future__ import annotations

import time
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GObject, Gtk, PangoCairo  # noqa: E402

from . import mapfile as mf  # noqa: E402
from .history import History  # noqa: E402
from .units import (format_offset, format_percent, format_rate,  # noqa: E402
                    format_size)
from .colors import status_color  # noqa: E402
from .widgets import Swatch, fg_color, is_dark  # noqa: E402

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


# -------------------------------------------------------------- history


class HistoryChart(Gtk.DrawingArea):
    """Rescued share (line) and read rate (bars) over time."""

    def __init__(self) -> None:
        super().__init__(content_height=320, vexpand=True)
        self.history = History()
        self.binary = False
        self.set_draw_func(self._draw)

    def set_history(self, history: History, binary: bool) -> None:
        self.history = history
        self.binary = binary
        self.queue_draw()

    def _text(self, cr, x, y, text, align=0.0, alpha=0.7) -> None:
        layout = self.create_pango_layout(text)
        w, _h = layout.get_pixel_size()
        cr.set_source_rgba(*fg_color(self), alpha)
        cr.move_to(x - align * w, y)
        PangoCairo.show_layout(cr, layout)

    def _draw(self, _area, cr, w, h) -> None:
        samples = self.history.samples
        if len(samples) < 2:
            self._text(cr, w / 2, h / 2 - 20, "Collecting data…", 0.5)
            self._text(cr, w / 2, h / 2, "Every mapfile save adds a point.",
                       0.5, 0.5)
            return
        t0, t1 = samples[0].time, samples[-1].time
        span_t = max(t1 - t0, 1)
        dark = is_dark()
        label_h = 18
        plot_h = (h - 3 * label_h - 12) / 2

        def x_of(t: float) -> float:
            return (t - t0) / span_t * w

        # rescued share
        fr = [s.rescued / s.size if s.size else 0 for s in samples]
        lo, hi = min(fr), max(fr)
        if hi - lo < 0.001:
            lo, hi = max(0.0, lo - 0.0005), min(1.0, hi + 0.0005)
        top = label_h
        self._text(cr, 0, 0, f"Rescued  {format_percent(fr[-1])}")
        cr.set_source_rgba(*fg_color(self), 0.08)
        cr.rectangle(0, top, w, plot_h)
        cr.fill()
        cr.set_source_rgb(*status_color(mf.FINISHED, dark))
        cr.set_line_width(2)
        for i, (s, f) in enumerate(zip(samples, fr)):
            y = top + plot_h - (f - lo) / (hi - lo) * plot_h
            (cr.move_to if i == 0 else cr.line_to)(x_of(s.time), y)
        cr.stroke()
        self._text(cr, w - 2, top + 2, format_percent(hi), 1.0, 0.5)
        self._text(cr, w - 2, top + plot_h - label_h, format_percent(lo), 1.0, 0.5)

        # read rate
        rates = self.history.rates()
        top2 = top + plot_h + label_h + 6
        avg = self.history.average_rate() or 0.0
        self._text(cr, 0, top2 - label_h,
                   f"Read rate  ⌀ {format_rate(avg, self.binary)}")
        cr.set_source_rgba(*fg_color(self), 0.08)
        cr.rectangle(0, top2, w, plot_h)
        cr.fill()
        peak = max((r for _t, r in rates), default=0.0)
        if peak > 0:
            cr.set_source_rgba(*status_color(mf.NON_SCRAPED, dark), 0.85)
            prev_t = t0
            for t, r in rates:
                x0, x1 = x_of(prev_t), x_of(t)
                bh = max(r, 0) / peak * plot_h
                cr.rectangle(x0, top2 + plot_h - bh, max(x1 - x0 - 1, 1), bh)
                prev_t = t
            cr.fill()
            self._text(cr, w - 2, top2 + 2, format_rate(peak, self.binary),
                       1.0, 0.5)

        # time axis
        fmt = "%H:%M" if span_t < 86400 else "%d.%m. %H:%M"
        y = top2 + plot_h + 4
        self._text(cr, 0, y, time.strftime(fmt, time.localtime(t0)), 0.0, 0.5)
        self._text(cr, w, y, time.strftime(fmt, time.localtime(t1)), 1.0, 0.5)


class HistoryPanel(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                         margin_start=12, margin_end=12, margin_top=10,
                         margin_bottom=12)
        self.chart = HistoryChart()
        self.append(self.chart)
        self.info = Gtk.Label(xalign=0, wrap=True)
        self.info.add_css_class("caption")
        self.info.add_css_class("dim-label")
        self.append(self.info)

    def update(self, history: History, binary: bool) -> None:
        self.chart.set_history(history, binary)
        s = history.samples
        if len(s) >= 2:
            gained = s[-1].rescued - s[0].rescued
            started = time.strftime("%Y-%m-%d %H:%M", time.localtime(s[0].time))
            self.info.set_label(
                f"{format_size(gained, binary)} rescued since {started} "
                f"({len(s)} mapfile saves). The history is kept per mapfile "
                "across restarts of ddrescuemap.")
        else:
            self.info.set_label("The history is kept per mapfile across "
                                "restarts of ddrescuemap.")


class Sidebar(Gtk.Box):
    def __init__(self, on_area: Callable[[mf.Block], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("sidebar-pane")
        self.stack = Adw.ViewStack(vexpand=True)
        self.areas = AreasPanel(on_area)
        self.history_panel = HistoryPanel()
        self.stack.add_titled_with_icon(self.areas, "areas", "Problem Areas",
                                        "dialog-warning-symbolic")
        self.stack.add_titled_with_icon(self.history_panel, "history",
                                        "History", "document-open-recent-symbolic")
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

    def update(self, m: mf.Mapfile | None, history: History,
               binary: bool) -> None:
        self.areas.update(m, binary)
        self.history_panel.update(history, binary)

    def redraw(self) -> None:
        self.history_panel.chart.queue_draw()
        self.areas.listview.queue_draw()
