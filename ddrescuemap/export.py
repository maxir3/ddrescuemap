"""Export of the current state: a plain text summary and a PNG image."""

from __future__ import annotations

import time

from . import mapfile as mf
from .procscan import RescueProcess
from .units import format_offset, format_percent, format_size

MAX_LISTED_AREAS = 50
SUMMARY_STATUSES = (mf.FINISHED, mf.NON_TRIED, mf.NON_TRIMMED,
                    mf.NON_SCRAPED, mf.BAD_SECTOR, mf.OUTSIDE_DOMAIN)


def summary_text(m: mf.Mapfile, path: str, process: RescueProcess | None,
                 running: bool, binary: bool = False) -> str:
    """Plain text summary, e.g. to paste into a forum post or an e-mail."""
    def size(n: int) -> str:
        return format_size(n, binary)

    status = m.phase
    if m.current_pass and not m.finished:
        status += f", pass {m.current_pass}"
    if process is not None:
        status += (f" (ddrescue PID {process.pid} "
                   f"{'running' if running else 'ended'})")
    lines = [f"ddrescuemap summary, {time.strftime('%Y-%m-%d %H:%M')}",
             "",
             f"Mapfile:   {path}"]
    command = process.cmdline if process else m.command_line
    if command:
        lines.append(f"Command:   {command}")
    lines.append(f"Status:    {status}")
    if m.current_time:
        saved = m.current_time
        if m.version:
            saved += f" by GNU ddrescue {m.version}"
        lines.append(f"Saved:     {saved}")
    lines.append("")

    # label, size, share, note
    rows = [("Input size", size(m.size), "", "")]
    domain = m.domain_size or 1
    for s in SUMMARY_STATUSES:
        v = m.totals[s]
        if s == mf.OUTSIDE_DOMAIN and not v:
            continue
        share = format_percent(v / (m.size if s == mf.OUTSIDE_DOMAIN else domain))
        note = ""
        if s == mf.BAD_SECTOR:
            n = m.bad_areas
            note = f"({n} area{'s' if n != 1 else ''})"
        rows.append((mf.STATUS_NAMES[s], size(v), share, note))
    rows.append(("Current position", size(m.current_pos - m.start), "",
                 format_offset(m.current_pos)))
    w = [max(len(r[i]) for r in rows) for i in range(3)]
    lines += [f"{a:<{w[0]}}  {b:>{w[1]}}  {c:>{w[2]}}  {d}".rstrip()
              for a, b, c, d in rows]

    bad = m.areas(mf.BAD_SECTOR)
    if bad:
        lines.append("")
        shown = bad[:MAX_LISTED_AREAS]
        head = "Bad areas" if len(bad) == len(shown) else \
            f"Bad areas (first {len(shown)} of {len(bad)})"
        lines.append(f"{head}:")
        width = len(format_offset(shown[-1].pos))
        for a in shown:
            lines.append(f"  {format_offset(a.pos):>{width}}  {size(a.size)}")
    return "\n".join(lines) + "\n"


def render_image(path: str, m: mf.Mapfile, grid, title: str, subtitle: str,
                 binary: bool, dark: bool, width: int = 1600,
                 map_height: int = 900) -> None:
    """Write a PNG with a header, a legend and the map as currently zoomed.

    ``grid`` is the BlockGrid whose view and cell size are used.
    """
    import cairo
    import gi
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo

    from .colors import status_color

    pad = 32
    header = 150
    footer = 40
    height = header + map_height + footer
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    bg = (0.14, 0.14, 0.16) if dark else (0.98, 0.98, 0.98)
    fg = (0.95, 0.95, 0.95) if dark else (0.13, 0.13, 0.15)
    cr.set_source_rgb(*bg)
    cr.paint()

    def text(x, y, s, size=11, bold=False, alpha=1.0, align=0.0):
        layout = PangoCairo.create_layout(cr)
        font = Pango.FontDescription.from_string(
            f"Sans {'Bold ' if bold else ''}{size}")
        layout.set_font_description(font)
        layout.set_text(s, -1)
        w, h = layout.get_pixel_size()
        cr.set_source_rgba(*fg, alpha)
        cr.move_to(x - align * w, y)
        PangoCairo.show_layout(cr, layout)
        return w

    text(pad, pad - 6, title, 22, bold=True)
    text(pad, pad + 32, subtitle, 12, alpha=0.75)

    # legend with values
    x = pad
    y = pad + 72
    domain = m.domain_size or 1
    for s in SUMMARY_STATUSES:
        v = m.totals[s]
        if s == mf.OUTSIDE_DOMAIN and not v:
            continue
        cr.set_source_rgb(*status_color(s, dark))
        cr.rectangle(x, y + 4, 14, 14)
        cr.fill()
        x += 20
        label = (f"{mf.STATUS_NAMES[s]} {format_size(v, binary)} "
                 f"({format_percent(v / (m.size if s == mf.OUTSIDE_DOMAIN else domain))})")
        x += text(x, y, label, 11) + 26

    # the map, in a group: the gaps are cut out with CLEAR, which must not
    # punch through the background
    cr.save()
    cr.translate(pad, header)
    cr.push_group()
    grid.render(cr, width - 2 * pad, map_height - pad // 2,
                decorations=False)
    cr.pop_group_to_source()
    cr.paint()
    cr.restore()

    start, end = grid.view
    footer_text = (f"{format_offset(start)} – {format_offset(end)} · "
                   f"{format_size(end - start, binary)} shown")
    text(pad, height - footer - 2, footer_text, 10, alpha=0.6)
    text(width - pad, height - footer - 2,
         f"ddrescuemap · {time.strftime('%Y-%m-%d %H:%M')}", 10, alpha=0.6,
         align=1.0)
    surface.write_to_png(path)
