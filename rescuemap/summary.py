"""Summary at the top of the main page: progress, phase, rate, statistics."""

from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango  # noqa: E402

from . import mapfile as mf  # noqa: E402
from .procscan import RescueProcess  # noqa: E402
from .units import (display_path, format_duration, format_offset,  # noqa: E402
                    format_percent, format_rate, format_size, short_path)
from .widgets import SegmentBar, Swatch  # noqa: E402

CARD_STATUSES = (mf.FINISHED, mf.NON_TRIED, mf.NON_TRIMMED, mf.NON_SCRAPED,
                 mf.BAD_SECTOR, mf.OUTSIDE_DOMAIN)


def _label(*classes: str, **props) -> Gtk.Label:
    label = Gtk.Label(**props)
    for c in classes:
        label.add_css_class(c)
    return label


class StatCard(Gtk.Box):
    def __init__(self, title: str, status: str | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.add_css_class("card")
        self.add_css_class("stat-card")
        head = Gtk.Box(spacing=6)
        self.swatch = Swatch(status) if status else None
        if self.swatch:
            head.append(self.swatch)
        head.append(_label("caption", "dim-label", label=title, xalign=0))
        self.append(head)
        self.value = _label("stat-value", "numeric", xalign=0)
        self.append(self.value)
        self.detail = _label("caption", "dim-label", "numeric", xalign=0)
        self.append(self.detail)

    def set(self, value: str, detail: str = "") -> None:
        self.value.set_label(value)
        self.detail.set_label(detail)


class SummaryView(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)

        hero = Gtk.Box(spacing=12)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                       hexpand=True)
        self.percent_label = _label("hero-percent", "numeric", xalign=0)
        self.phase_label = _label("heading", xalign=0, wrap=True)
        self.source_label = _label("dim-label", "caption", xalign=0,
                                   ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.path_label = _label("dim-label", "caption", xalign=0,
                                 ellipsize=Pango.EllipsizeMode.MIDDLE)
        for w in (self.percent_label, self.phase_label, self.source_label,
                  self.path_label):
            left.append(w)
        hero.append(left)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                        valign=Gtk.Align.END)
        self.rate_label = _label("title-3", "numeric", xalign=1)
        self.eta_label = _label("dim-label", "numeric", xalign=1)
        self.updated_label = _label("dim-label", "caption", xalign=1)
        for w in (self.rate_label, self.eta_label, self.updated_label):
            right.append(w)
        hero.append(right)
        self.append(hero)

        self.segments = SegmentBar()
        self.append(self.segments)

        cards_box = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
            min_children_per_line=2, max_children_per_line=8,
            column_spacing=8, row_spacing=8)
        self.cards: dict[str, StatCard] = {
            s: StatCard(mf.STATUS_NAMES[s], s) for s in CARD_STATUSES}
        self.cards["size"] = StatCard("Input size")
        self.cards["pos"] = StatCard("Current position")
        for card in self.cards.values():
            cards_box.append(Gtk.FlowBoxChild(child=card, focusable=False))
        self.append(cards_box)

    def clear(self) -> None:
        self.segments.set_mapfile(None)

    def redraw(self) -> None:
        self.segments.queue_draw()
        for card in self.cards.values():
            if card.swatch:
                card.swatch.queue_draw()

    def update(self, m: mf.Mapfile, path: str, process: RescueProcess | None,
               binary: bool) -> None:
        def size(n: int) -> str:
            return format_size(n, binary)

        self.segments.set_mapfile(m)
        self.percent_label.set_label(
            f"{format_percent(m.rescued_fraction)} rescued")
        phase = m.phase
        if m.current_pass and not m.finished:
            phase += f" · pass {m.current_pass}"
        self.phase_label.set_label(phase)

        if process:
            devs = " → ".join(short_path(x)
                              for x in (process.infile, process.outfile) if x)
            self.source_label.set_label(f"ddrescue · PID {process.pid} · {devs}")
            self.source_label.set_tooltip_text(process.cmdline)
        else:
            self.source_label.set_label(m.command_line or "")
            self.source_label.set_tooltip_text(m.command_line)
        self.path_label.set_label(display_path(path))
        self.path_label.set_tooltip_text(path)

        domain = m.domain_size or 1
        for s in CARD_STATUSES:
            v = m.totals[s]
            detail = format_percent(v / (m.size if s == mf.OUTSIDE_DOMAIN
                                         else domain))
            if s == mf.BAD_SECTOR:
                n = m.bad_areas
                detail = f"{n} area{'s' if n != 1 else ''} · {detail}"
            self.cards[s].set(size(v), detail)
        self.cards[mf.OUTSIDE_DOMAIN].get_parent().set_visible(
            m.totals[mf.OUTSIDE_DOMAIN] > 0)
        self.cards["size"].set(size(m.size), f"pending {size(m.pending)}")
        self.cards["pos"].set(size(m.current_pos - m.start),
                              format_offset(m.current_pos))

    def update_rate(self, m: mf.Mapfile | None, rate: float | None,
                    live: bool, binary: bool) -> None:
        if rate is not None:
            self.rate_label.set_label(format_rate(rate, binary))
            remaining = m.totals[mf.NON_TRIED] if m else 0
            if m and m.current_status == "?" and rate > 0 and remaining:
                self.eta_label.set_label(
                    f"≈ {format_duration(remaining / rate)} for non-tried data")
            else:
                self.eta_label.set_label("average over the last minutes")
        else:
            self.rate_label.set_label("")
            self.eta_label.set_label("measuring rate…" if live else "")
        ts = m.current_timestamp if m else None
        if ts is not None:
            age = max(0.0, time.time() - ts)
            self.updated_label.set_label(
                f"mapfile saved {format_duration(age)} ago" if live
                else f"last saved {m.current_time}")
        else:
            self.updated_label.set_label("")
