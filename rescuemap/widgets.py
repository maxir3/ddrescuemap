"""Custom drawn widgets: block grid, overview strip, segmented progress bar."""

from __future__ import annotations

import math
import weakref

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GObject, Gtk  # noqa: E402

from .colors import mask_pixels, status_color  # noqa: E402
from .mapfile import (BAD_SECTOR, FINISHED, NON_SCRAPED, NON_TRIED,  # noqa: E402
                      NON_TRIMMED, OUTSIDE_DOMAIN, Mapfile, cell_of,
                      cell_start)

MIN_BYTES_PER_CELL = 512


def is_dark() -> bool:
    return Adw.StyleManager.get_default().get_dark()


def _rounded_rect(cr, x, y, w, h, r) -> None:
    r = max(0.0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def fg_color(widget: Gtk.Widget) -> tuple[float, float, float]:
    c = widget.get_color()
    return (c.red, c.green, c.blue)


def _accent() -> tuple[float, float, float]:
    c = Adw.StyleManager.get_default().get_accent_color_rgba()
    return (c.red, c.green, c.blue)


def paint_cells(cr, masks, cols: int, rows: int, x0: float, y0: float,
                cell_w: float, cell_h: float, gap: float, dark: bool) -> None:
    """Paint one cell per mask, row by row, with ``gap`` pixels between.

    The masks are turned into an image with one pixel per cell, which is
    scaled up without smoothing; the gaps are cut out afterwards. This is
    much faster than drawing every cell as a rectangle (see README).
    """
    n = cols * rows
    data = mask_pixels(masks[:n], dark)
    if len(data) < n * 4:
        data.extend(bytes(n * 4 - len(data)))
    image = cairo.ImageSurface.create_for_data(
        data, cairo.FORMAT_ARGB32, cols, rows, cols * 4)
    sx, sy = cell_w + gap, cell_h + gap
    cr.save()
    cr.translate(x0, y0)
    cr.scale(sx, sy)
    cr.set_source_surface(image, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_NEAREST)
    cr.rectangle(0, 0, cols, rows)
    cr.fill()
    cr.restore()
    if gap:
        cr.save()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        for c in range(cols):
            cr.rectangle(x0 + c * sx + cell_w, y0, gap, rows * sy)
        for r in range(rows):
            cr.rectangle(x0, y0 + r * sy + cell_h, cols * sx, gap)
        cr.fill()
        cr.restore()


class Swatch(Gtk.DrawingArea):
    """Small rounded color square for a status."""

    def __init__(self, status: str, size: int = 12) -> None:
        super().__init__(content_width=size, content_height=size,
                         valign=Gtk.Align.CENTER)
        self.status = status
        self.set_draw_func(self._draw)
        # follow light/dark changes; weak reference so the style manager
        # does not keep removed swatches alive
        ref = weakref.ref(self)
        Adw.StyleManager.get_default().connect(
            "notify::dark", lambda *_: (w := ref()) and w.queue_draw())

    def set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.queue_draw()

    def _draw(self, _area, cr, w, h) -> None:
        cr.set_source_rgb(*status_color(self.status, is_dark()))
        _rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, 3)
        cr.fill_preserve()
        # thin outline so that colors close to the background stay visible
        cr.set_source_rgba(*fg_color(self), 0.25)
        cr.set_line_width(1)
        cr.stroke()


class SegmentBar(Gtk.DrawingArea):
    """Horizontal bar showing the share of each status of the whole input."""

    ORDER = (FINISHED, NON_TRIMMED, NON_SCRAPED, BAD_SECTOR, NON_TRIED,
             OUTSIDE_DOMAIN)

    def __init__(self) -> None:
        super().__init__(content_height=12, hexpand=True)
        self.mapfile: Mapfile | None = None
        self.set_draw_func(self._draw)

    def set_mapfile(self, mapfile: Mapfile | None) -> None:
        self.mapfile = mapfile
        self.queue_draw()

    def _draw(self, _area, cr, w, h) -> None:
        _rounded_rect(cr, 0, 0, w, h, h / 2)
        cr.clip()
        fg = fg_color(self)
        cr.set_source_rgba(*fg, 0.1)
        cr.paint()
        m = self.mapfile
        if not m or not m.size:
            return
        dark = is_dark()
        # every present status gets at least 3 px so tiny bad areas show up
        widths = {s: (m.totals[s] / m.size * w) for s in self.ORDER}
        for s in self.ORDER:
            if m.totals[s] and widths[s] < 3:
                widths[s] = 3
        scale = w / sum(widths.values())
        x = 0.0
        for s in self.ORDER:
            if not m.totals[s]:
                continue
            sw = widths[s] * scale
            cr.set_source_rgb(*status_color(s, dark))
            cr.rectangle(x, 0, sw + 0.5, h)
            cr.fill()
            x += sw


class OverviewBar(Gtk.DrawingArea):
    """One-pixel-per-column map of the whole input with the visible range.

    Clicking or dragging moves the visible range of the block grid.
    """

    __gsignals__ = {
        "seek": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_INT64,)),
    }

    def __init__(self) -> None:
        super().__init__(content_height=14, hexpand=True)
        self.mapfile: Mapfile | None = None
        self.view: tuple[int, int] = (0, 0)
        self._cache: tuple[object, bytearray] | None = None
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda g, x, y: self._seek(x))
        drag.connect("drag-update", self._on_drag_update)
        self.add_controller(drag)
        self.set_cursor_from_name("pointer")
        self.set_tooltip_text("Click or drag to move the zoomed view")

    def set_mapfile(self, mapfile: Mapfile | None) -> None:
        self.mapfile = mapfile
        self._cache = None
        self.queue_draw()

    def set_view(self, start: int, end: int) -> None:
        self.view = (start, end)
        self.queue_draw()

    def _on_drag_update(self, gesture, dx, _dy) -> None:
        ok, x, _y = gesture.get_start_point()
        if ok:
            self._seek(x + dx)

    def _seek(self, x: float) -> None:
        m = self.mapfile
        w = self.get_width()
        if m and m.size and w > 0:
            frac = min(max(x / w, 0.0), 1.0)
            self.emit("seek", m.start + int(frac * m.size))

    def _draw(self, _area, cr, w, h) -> None:
        m = self.mapfile
        _rounded_rect(cr, 0, 0, w, h, 4)
        cr.clip()
        if not m or not m.size or w <= 0:
            return
        key = (id(m), w)
        if not self._cache or self._cache[0] != key:
            self._cache = (key, m.cell_masks(m.start, m.end, w))
        dark = is_dark()
        paint_cells(cr, self._cache[1], w, 1, 0, 0, 1, h, 0, dark)
        # current position
        if m.start <= m.current_pos < m.end:
            px = (m.current_pos - m.start) / m.size * w
            cr.set_source_rgb(*fg_color(self))
            cr.rectangle(px - 1, 0, 2, h)
            cr.fill()
        # visible range: dim the rest
        v0, v1 = self.view
        if v1 > v0 and (v0 > m.start or v1 < m.end):
            x0 = (v0 - m.start) / m.size * w
            x1 = max((v1 - m.start) / m.size * w, x0 + 3)
            # fade the parts outside the view towards the background
            if dark:
                cr.set_source_rgba(0, 0, 0, 0.55)
            else:
                cr.set_source_rgba(1, 1, 1, 0.65)
            cr.rectangle(0, 0, x0, h)
            cr.rectangle(x1, 0, w - x1, h)
            cr.fill()
            cr.set_source_rgb(*fg_color(self))
            cr.set_line_width(2)
            cr.rectangle(x0 + 1, 1, x1 - x0 - 2, h - 2)
            cr.stroke()


class BlockGrid(Gtk.DrawingArea):
    """The main map: the visible range split into equally sized cells.

    Scroll to zoom around the pointer, drag to pan, double-click to zoom
    in, right-click to zoom out, click to select a cell.
    """

    __gsignals__ = {
        "view-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # start, end of the hovered/selected cell, (-1, -1) for none
        "cell-hovered": (GObject.SignalFlags.RUN_FIRST, None,
                         (GObject.TYPE_INT64, GObject.TYPE_INT64)),
        "cell-selected": (GObject.SignalFlags.RUN_FIRST, None,
                          (GObject.TYPE_INT64, GObject.TYPE_INT64)),
    }

    def __init__(self) -> None:
        super().__init__(hexpand=True, vexpand=True, focusable=True)
        self.mapfile: Mapfile | None = None
        self.view: tuple[int, int] = (0, 0)
        self.cell_size = 10
        self.gap = 2
        self._hover: int | None = None
        self._selected: tuple[int, int] | None = None  # byte range
        self._cache: tuple[object, bytearray] | None = None
        self._drag_view: tuple[int, int] | None = None
        self.set_draw_func(self._draw)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL
            | Gtk.EventControllerScrollFlags.DISCRETE)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._on_press)
        click.connect("released", self._on_release)
        self.add_controller(click)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", lambda *a: setattr(self, "_drag_view", None))
        self.add_controller(drag)

        self._pointer: tuple[float, float] | None = None

    # -- public API -------------------------------------------------------

    def set_mapfile(self, mapfile: Mapfile | None) -> None:
        old = self.mapfile
        self.mapfile = mapfile
        self._cache = None
        if mapfile is None:
            self.view = (0, 0)
            self._selected = None
        elif old is None or (old.start, old.end) != (mapfile.start, mapfile.end):
            self.view = (mapfile.start, mapfile.end)
            self._selected = None
        self.queue_draw()
        self.emit("view-changed")

    def set_cell_size(self, size: int) -> None:
        self.cell_size = size
        self.gap = 1 if size < 8 else 2
        self._cache = None
        self.queue_draw()

    @property
    def zoomed(self) -> bool:
        m = self.mapfile
        return bool(m) and self.view != (m.start, m.end)

    def reset_zoom(self) -> None:
        if self.mapfile:
            self._set_view(self.mapfile.start, self.mapfile.end)

    def zoom(self, factor: float, anchor: int | None = None) -> None:
        """Zoom in (factor > 1) or out around the byte ``anchor``."""
        m = self.mapfile
        if not m:
            return
        start, end = self.view
        span = end - start
        if anchor is None:
            anchor = start + span // 2
        new_span = int(span / factor)
        frac = (anchor - start) / span if span else 0.5
        new_start = int(anchor - frac * new_span)
        self._set_view(new_start, new_start + new_span)

    def show_range(self, start: int, end: int) -> None:
        """Zoom so that [start, end) is clearly visible, and select it."""
        if not self.mapfile:
            return
        span = max((end - start) * 12, 1)
        first = (start + end) // 2 - span // 2
        self._set_view(first, first + span)
        self._selected = (start, end)
        self.queue_draw()
        self.emit("cell-selected", start, end)

    def center_on(self, pos: int) -> None:
        start, end = self.view
        span = end - start
        self._set_view(pos - span // 2, pos - span // 2 + span)

    def clear_selection(self) -> None:
        self._selected = None
        self.queue_draw()

    # -- geometry ---------------------------------------------------------

    def _geometry(self, w: int | None = None, h: int | None = None):
        if w is None or h is None:
            w, h = self.get_width(), self.get_height()
        step = self.cell_size + self.gap
        cols = max(1, (w + self.gap) // step)
        rows = max(1, (h + self.gap) // step)
        x0 = (w - (cols * step - self.gap)) // 2
        y0 = (h - (rows * step - self.gap)) // 2
        return cols, rows, step, x0, y0

    def _ncells(self) -> int:
        cols, rows, *_ = self._geometry()
        return cols * rows

    @property
    def ncells(self) -> int:
        """Number of cells that fit into the current widget size."""
        return self._ncells()

    def _set_view(self, start: int, end: int) -> None:
        m = self.mapfile
        if not m:
            return
        full = m.end - m.start
        min_span = min(full, self._ncells() * MIN_BYTES_PER_CELL)
        span = min(max(end - start, min_span), full)
        start = min(max(start, m.start), m.end - span)
        if (start, start + span) != self.view:
            self.view = (start, start + span)
            self._cache = None
            self.queue_draw()
            self.emit("view-changed")

    def _cell_at(self, x: float, y: float) -> int | None:
        cols, rows, step, x0, y0 = self._geometry()
        c = int((x - x0) // step)
        r = int((y - y0) // step)
        if 0 <= c < cols and 0 <= r < rows:
            return r * cols + c
        return None

    def cell_range(self, i: int) -> tuple[int, int]:
        start, end = self.view
        n = self._ncells()
        return (cell_start(i, start, end - start, n),
                cell_start(i + 1, start, end - start, n))

    def _byte_at(self, x: float, y: float) -> int | None:
        i = self._cell_at(x, y)
        if i is None:
            return None
        a, b = self.cell_range(i)
        return (a + b) // 2

    # -- events -----------------------------------------------------------

    def _on_motion(self, _ctl, x, y) -> None:
        self._pointer = (x, y)
        i = self._cell_at(x, y) if self.mapfile else None
        if i != self._hover:
            self._hover = i
            self.queue_draw()
            if i is None:
                self.emit("cell-hovered", -1, -1)
            else:
                self.emit("cell-hovered", *self.cell_range(i))

    def _on_leave(self, _ctl) -> None:
        self._pointer = None
        if self._hover is not None:
            self._hover = None
            self.queue_draw()
            self.emit("cell-hovered", -1, -1)

    def _on_scroll(self, _ctl, _dx, dy) -> bool:
        if not self.mapfile or dy == 0:
            return False
        anchor = self._byte_at(*self._pointer) if self._pointer else None
        self.zoom(1.5 ** -dy, anchor)
        return True

    def _on_press(self, gesture, n_press, x, y) -> None:
        if not self.mapfile:
            return
        self.grab_focus()
        button = gesture.get_current_button()
        if button == 3:
            self.zoom(1 / 4, self._byte_at(x, y))
        elif button == 1 and n_press == 2 and self._cell_at(x, y) is not None:
            self.zoom(4, self._byte_at(x, y))

    def _on_release(self, gesture, n_press, x, y) -> None:
        # on release, so that dragging (which cancels the click) doesn't select
        if not self.mapfile or gesture.get_current_button() != 1 or n_press != 1:
            return
        i = self._cell_at(x, y)
        rng = self.cell_range(i) if i is not None else None
        self._selected = None if rng == self._selected else rng
        self.queue_draw()
        self.emit("cell-selected", *(self._selected or (-1, -1)))

    def _on_drag_begin(self, _g, _x, _y) -> None:
        self._drag_view = self.view

    def _on_drag_update(self, _g, _dx, dy) -> None:
        if not self._drag_view or not self.zoomed:
            return
        cols, _rows, step, *_ = self._geometry()
        start, end = self._drag_view
        bytes_per_row = (end - start) / self._ncells() * cols
        shift = int(-dy / step * bytes_per_row)
        self._set_view(start + shift, end + shift)

    # -- drawing ----------------------------------------------------------

    def _draw(self, _area, cr, w, h) -> None:
        self.render(cr, w, h)

    def render(self, cr, w: int, h: int, decorations: bool = True) -> None:
        """Draw the map for a ``w`` × ``h`` area (also used for export).

        ``decorations`` adds the current position, selection and hover
        markers.
        """
        m = self.mapfile
        if not m or not m.size:
            return
        cols, rows, step, x0, y0 = self._geometry(w, h)
        n = cols * rows
        start, end = self.view
        key = (id(m), start, end, n)
        if not self._cache or self._cache[0] != key:
            self._cache = (key, m.cell_masks(start, end, n))
        masks = self._cache[1]
        cs = self.cell_size
        paint_cells(cr, masks, cols, rows, x0, y0, cs, cs, self.gap, is_dark())
        if not decorations:
            return

        def ring(i: int, rgb, width: float, alpha: float = 1.0) -> None:
            r, c = divmod(i, cols)
            o = width / 2 + 0.5
            cr.set_source_rgba(*rgb, alpha)
            cr.set_line_width(width)
            cr.rectangle(x0 + c * step - o, y0 + r * step - o,
                         cs + 2 * o, cs + 2 * o)
            cr.stroke()

        fg = fg_color(self)
        span = end - start
        if self._selected:
            a, b = self._selected
            if b > start and a < end:
                first = cell_of(max(a, start), start, span, n)
                last = cell_of(min(b, end) - 1, start, span, n)
                if last - first > 256:  # zoomed far into the selection
                    last = first - 1
                for i in range(first, last + 1):
                    ring(i, _accent(), 2)
        if start <= m.current_pos < end:
            ring(cell_of(m.current_pos, start, span, n), fg, 2)
        if self._hover is not None and self._hover < n:
            ring(self._hover, fg, 1.5, 0.6)
