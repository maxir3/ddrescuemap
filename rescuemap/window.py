"""Main application window."""

from __future__ import annotations

import os
import time
from html import escape

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import mapfile as mf  # noqa: E402
from . import procscan  # noqa: E402
from .colors import status_hex  # noqa: E402
from .settings import CELL_SIZES, Settings  # noqa: E402
from .units import (RateTracker, format_duration, format_offset,  # noqa: E402
                    format_percent, format_rate, format_size,
                    parse_position)
from .widgets import BlockGrid, OverviewBar, SegmentBar, Swatch  # noqa: E402

POLL_INTERVAL_MS = 1000     # check the open mapfile for changes
SCAN_INTERVAL_S = 3         # look for ddrescue processes

CARD_STATUSES = (mf.FINISHED, mf.NON_TRIED, mf.NON_TRIMMED, mf.NON_SCRAPED,
                 mf.BAD_SECTOR, mf.OUTSIDE_DOMAIN)


def _home(path: str) -> str:
    """Abbreviate the home directory as ~."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def _short(path: str) -> str:
    """Devices with their full path, regular files with their name only."""
    return path if path.startswith("/dev/") else os.path.basename(path)


class StatCard(Gtk.Box):
    def __init__(self, title: str, status: str | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.add_css_class("card")
        self.add_css_class("stat-card")
        head = Gtk.Box(spacing=6)
        if status:
            head.append(Swatch(status))
        caption = Gtk.Label(label=title, xalign=0)
        caption.add_css_class("caption")
        caption.add_css_class("dim-label")
        head.append(caption)
        self.append(head)
        self.value = Gtk.Label(xalign=0, selectable=False)
        self.value.add_css_class("stat-value")
        self.value.add_css_class("numeric")
        self.append(self.value)
        self.detail = Gtk.Label(xalign=0)
        self.detail.add_css_class("caption")
        self.detail.add_css_class("dim-label")
        self.detail.add_css_class("numeric")
        self.append(self.detail)

    def set(self, value: str, detail: str = "") -> None:
        self.value.set_label(value)
        self.detail.set_label(detail)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, settings: Settings) -> None:
        super().__init__(application=app, title="Rescuemap")
        self.settings = settings
        self.set_default_size(settings.width, settings.height)
        self.set_size_request(380, 480)

        self.path: str | None = None
        self.domain_path: str | None = None
        self.process: procscan.RescueProcess | None = None
        self.process_ended = False
        self.mapfile: mf.Mapfile | None = None
        self._file_sig: tuple[int, int] | None = None
        self._load_error: str | None = None
        self.processes: list[procscan.RescueProcess] = []
        self.rate = RateTracker()
        self._hover: tuple[int, int] | None = None
        self._selected: tuple[int, int] | None = None
        self._last_scan = 0.0

        self._build_actions()
        self._build_ui()
        self._apply_cell_size()

        Adw.StyleManager.get_default().connect("notify::dark", self._on_theme)
        self.connect("close-request", self._on_close)
        self._timer = GLib.timeout_add(POLL_INTERVAL_MS, self._tick)

    # ------------------------------------------------------------------ UI

    def _build_actions(self) -> None:
        def add(name, cb, accels=()):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_: cb())
            self.add_action(a)
            if accels:
                self.get_application().set_accels_for_action(f"win.{name}",
                                                             list(accels))
            return a

        add("open", self.choose_file, ["<Control>o"])
        add("reload", self.reload, ["F5", "<Control>r"])
        add("zoom-in", lambda: self.grid.zoom(2), ["<Control>plus", "<Control>equal"])
        add("zoom-out", lambda: self.grid.zoom(0.5), ["<Control>minus"])
        add("zoom-reset", lambda: self.grid.reset_zoom(), ["<Control>0"])
        add("goto-position", self._goto_position, ["<Control>g"])
        add("close-mapfile", self.close_mapfile, ["<Control>w"])

        units = Gio.SimpleAction.new_stateful(
            "binary-units", None, GLib.Variant("b", self.settings.binary_units))
        units.connect("change-state", self._on_units)
        self.add_action(units)

        cells = Gio.SimpleAction.new_stateful(
            "cell-size", GLib.VariantType("s"),
            GLib.Variant("s", self.settings.cell_size))
        cells.connect("change-state", self._on_cell_size)
        self.add_action(cells)

    def _build_ui(self) -> None:
        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        # header bar
        header = Adw.HeaderBar()
        self.window_title = Adw.WindowTitle(title="Rescuemap")
        header.set_title_widget(self.window_title)
        header.pack_start(Gtk.Button(icon_name="document-open-symbolic",
                                     tooltip_text="Open Mapfile… (Ctrl+O)",
                                     action_name="win.open"))
        self.proc_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.proc_list.add_css_class("boxed-list")
        self.proc_list.connect("row-activated", self._on_process_row)
        pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                          margin_top=6, margin_bottom=6, margin_start=6,
                          margin_end=6, width_request=360)
        heading = Gtk.Label(label="Running ddrescue processes", xalign=0)
        heading.add_css_class("heading")
        pop_box.append(heading)
        pop_box.append(self.proc_list)
        self.proc_button = Gtk.MenuButton(
            icon_name="drive-harddisk-symbolic",
            tooltip_text="Running ddrescue processes",
            popover=Gtk.Popover(child=pop_box))
        header.pack_start(self.proc_button)

        menu = Gio.Menu()
        section = Gio.Menu()
        section.append("Reload", "win.reload")
        section.append("Go to Position…", "win.goto-position")
        section.append("Close Mapfile", "win.close-mapfile")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append("Binary Units (MiB, GiB)", "win.binary-units")
        sizes = Gio.Menu()
        for key in CELL_SIZES:
            sizes.append(key.capitalize(), f"win.cell-size::{key}")
        section.append_submenu("Cell Size", sizes)
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append("Keyboard Shortcuts", "app.shortcuts")
        section.append("About Rescuemap", "app.about")
        menu.append_section(None, section)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic",
                                       menu_model=menu, primary=True,
                                       tooltip_text="Main Menu"))
        self.pill = Gtk.Label(valign=Gtk.Align.CENTER, visible=False)
        self.pill.add_css_class("pill-label")
        header.pack_end(self.pill)
        view.add_top_bar(header)

        self.banner = Adw.Banner()
        view.add_top_bar(self.banner)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_empty_page(), "empty")
        self.stack.add_named(self._build_main_page(), "main")
        view.set_content(self.stack)

        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

    def _build_empty_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      halign=Gtk.Align.CENTER)
        open_btn = Gtk.Button(label="Open Mapfile…", action_name="win.open",
                              halign=Gtk.Align.CENTER)
        open_btn.add_css_class("pill")
        open_btn.add_css_class("suggested-action")
        box.append(open_btn)
        self.empty_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                      visible=False, width_request=420)
        self.empty_list.add_css_class("boxed-list")
        self.empty_list.connect("row-activated", self._on_process_row)
        box.append(self.empty_list)
        self.empty_page = Adw.StatusPage(
            icon_name="drive-harddisk-symbolic",
            title="Waiting for ddrescue",
            description=("No running ddrescue process with a mapfile was "
                         "found. Rescuemap keeps looking and opens it "
                         "automatically as soon as one is started.\n"
                         "You can also open or drop a mapfile here."),
            child=box)
        return self.empty_page

    def _build_main_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                       margin_top=6, margin_bottom=18, margin_start=18,
                       margin_end=18)

        # hero: progress in percent, phase, rate
        hero = Gtk.Box(spacing=12)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                       hexpand=True)
        self.percent_label = Gtk.Label(xalign=0)
        self.percent_label.add_css_class("hero-percent")
        self.percent_label.add_css_class("numeric")
        left.append(self.percent_label)
        self.phase_label = Gtk.Label(xalign=0, wrap=True)
        self.phase_label.add_css_class("heading")
        left.append(self.phase_label)
        self.source_label = Gtk.Label(xalign=0,
                                      ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.source_label.add_css_class("dim-label")
        self.source_label.add_css_class("caption")
        left.append(self.source_label)
        self.path_label = Gtk.Label(xalign=0,
                                    ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.path_label.add_css_class("dim-label")
        self.path_label.add_css_class("caption")
        left.append(self.path_label)
        hero.append(left)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                        valign=Gtk.Align.END)
        self.rate_label = Gtk.Label(xalign=1)
        self.rate_label.add_css_class("title-3")
        self.rate_label.add_css_class("numeric")
        right.append(self.rate_label)
        self.eta_label = Gtk.Label(xalign=1)
        self.eta_label.add_css_class("dim-label")
        self.eta_label.add_css_class("numeric")
        right.append(self.eta_label)
        self.updated_label = Gtk.Label(xalign=1)
        self.updated_label.add_css_class("dim-label")
        self.updated_label.add_css_class("caption")
        right.append(self.updated_label)
        hero.append(right)
        page.append(hero)

        self.segments = SegmentBar()
        page.append(self.segments)

        # statistic cards
        self.cards_box = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
            min_children_per_line=2, max_children_per_line=8,
            column_spacing=8, row_spacing=8)
        self.cards: dict[str, StatCard] = {}
        for s in CARD_STATUSES:
            self.cards[s] = StatCard(mf.STATUS_NAMES[s], s)
        self.cards["size"] = StatCard("Input size")
        self.cards["pos"] = StatCard("Current position")
        for card in self.cards.values():
            child = Gtk.FlowBoxChild(child=card, focusable=False)
            self.cards_box.append(child)
        page.append(self.cards_box)

        # block map
        mapcard = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                          vexpand=True)
        mapcard.add_css_class("card")
        mapcard.add_css_class("map-card")
        self.overview = OverviewBar()
        self.overview.connect("seek", lambda _w, pos: self.grid.center_on(pos))
        mapcard.append(self.overview)
        self.grid = BlockGrid()
        self.grid.connect("view-changed", self._on_view_changed)
        self.grid.connect("cell-hovered", self._on_cell_hovered)
        self.grid.connect("cell-selected", self._on_cell_selected)
        # the number of cells depends on the size: refresh "per cell" info
        self.grid.connect("resize", lambda *_: self._update_inspector())
        mapcard.append(self.grid)

        footer = Gtk.Box(spacing=8)
        self.inspector = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.inspector.add_css_class("numeric")
        self.inspector.add_css_class("caption")
        footer.append(self.inspector)
        zoom_box = Gtk.Box(spacing=0, valign=Gtk.Align.CENTER)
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
        mapcard.append(footer)
        page.append(mapcard)
        return page

    # ------------------------------------------------------------ loading

    def open_mapfile(self, path: str, process: procscan.RescueProcess | None = None,
                     domain_path: str | None = None) -> bool:
        """Show a mapfile. Returns False if it could not be read."""
        path = os.path.abspath(path)
        if process is None:
            self.processes = procscan.find_rescues()
            process = self._process_for(path)
        if domain_path is None and process is not None:
            domain_path = process.domain_mapfile
        try:
            mapfile, sig = self._read(path, domain_path)
        except (OSError, mf.MapfileError) as e:
            self.toast(f"Cannot open {os.path.basename(path)}: {self._reason(e)}")
            return False
        self.path = path
        self.domain_path = domain_path
        self.process = process
        self.process_ended = False
        self._selected = None
        self.grid.clear_selection()
        self.rate.reset()
        self._set_mapfile(mapfile, sig)
        self.stack.set_visible_child_name("main")
        return True

    def close_mapfile(self) -> None:
        self.path = self.domain_path = None
        self.process = None
        self.mapfile = None
        self._file_sig = None
        self.grid.set_mapfile(None)
        self.overview.set_mapfile(None)
        self.segments.set_mapfile(None)
        self.banner.set_revealed(False)
        self.pill.set_visible(False)
        self.window_title.set_subtitle("")
        self.stack.set_visible_child_name("empty")
        self._scan(force=True)

    def reload(self) -> None:
        if self.path:
            self._file_sig = None
            self._check_file()

    def _read(self, path: str, domain_path: str | None):
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
        mapfile = mf.load(path)
        if not mapfile.blocks:
            raise mf.MapfileError("the mapfile contains no blocks")
        if domain_path:
            try:
                mapfile = mf.restrict_to_domain(mapfile, mf.load(domain_path))
            except (OSError, mf.MapfileError) as e:
                self.toast(f"Domain mapfile ignored: {self._reason(e)}")
        return mapfile, sig

    @staticmethod
    def _reason(e: Exception) -> str:
        if isinstance(e, PermissionError):
            return "permission denied"
        if isinstance(e, FileNotFoundError):
            return "file not found"
        if isinstance(e, OSError):
            return e.strerror or str(e)
        return str(e)

    def _check_file(self) -> None:
        """Reload the mapfile if it changed on disk."""
        if not self.path:
            return
        try:
            st = os.stat(self.path)
        except OSError as e:
            self._show_load_error(self._reason(e))
            return
        sig = (st.st_mtime_ns, st.st_size)
        if sig == self._file_sig:
            return
        try:
            mapfile, sig = self._read(self.path, self.domain_path)
        except mf.IncompleteMapfileError:
            return  # ddrescue is writing it right now; retry on next tick
        except (OSError, mf.MapfileError) as e:
            self._show_load_error(self._reason(e))
            self._file_sig = sig
            return
        self._set_mapfile(mapfile, sig)

    def _show_load_error(self, reason: str) -> None:
        if reason != self._load_error:
            self._load_error = reason
            self._update_banner()

    def _set_mapfile(self, mapfile: mf.Mapfile, sig) -> None:
        self.mapfile = mapfile
        self._file_sig = sig
        self._load_error = None
        self.rate.add(mapfile.totals[mf.FINISHED], mapfile.current_timestamp)
        self.grid.set_mapfile(mapfile)
        self.overview.set_mapfile(mapfile)
        self.segments.set_mapfile(mapfile)
        self._update_texts()
        self._update_banner()

    # ------------------------------------------------------------ processes

    def _process_for(self, path: str) -> procscan.RescueProcess | None:
        for p in self.processes:
            if p.mapfile and os.path.abspath(p.mapfile) == path:
                return p
        return None

    def _scan(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_scan < SCAN_INTERVAL_S:
            return
        self._last_scan = now
        self.processes = procscan.find_rescues()
        self._fill_process_lists()

        if self.path:
            if self.process is not None and not self.process_ended:
                if not any(p.pid == self.process.pid for p in self.processes):
                    self.process_ended = True
                    self.rate.reset()
                    self._update_texts()
                    self._update_banner()
            if self.process is None or self.process_ended:
                # adopt a ddrescue process (re)started for the open mapfile
                p = self._process_for(self.path)
                if p:
                    self.process = p
                    self.process_ended = False
                    self._update_texts()
                    self._update_banner()
        else:
            usable = [p for p in self.processes if p.mapfile_readable]
            if len(usable) == 1:
                self.open_mapfile(usable[0].mapfile, usable[0])

    def _fill_process_lists(self) -> None:
        for lb in (self.proc_list, self.empty_list):
            while (row := lb.get_row_at_index(0)) is not None:
                lb.remove(row)
        if not self.processes:
            row = Adw.ActionRow(title="No ddrescue process found",
                                subtitle="Rescuemap checks every few seconds")
            row.add_css_class("dim-label")
            self.proc_list.append(row)
        for p in self.processes:
            for lb in (self.proc_list, self.empty_list):
                lb.append(self._process_row(p))
        self.empty_list.set_visible(bool(self.processes))

    def _process_row(self, p: procscan.RescueProcess) -> Gtk.Widget:
        devices = " → ".join(x for x in (p.infile, p.outfile) if x)
        if not p.has_mapfile:
            title, problem = "No mapfile", "started without a mapfile"
        elif not p.mapfile_resolved:
            title = os.path.basename(p.mapfile)
            problem = ("relative path; the working directory of this "
                       "process is not accessible – open the file manually")
        elif not p.mapfile_readable:
            title = os.path.basename(p.mapfile)
            problem = f"{p.mapfile} is not readable"
        else:
            title, problem = os.path.basename(p.mapfile), None
        subtitle = f"PID {p.pid} · {devices}"
        if problem:
            subtitle += f"\n{problem}"
        row = Adw.ActionRow(title=escape(title), subtitle=escape(subtitle),
                            activatable=problem is None,
                            subtitle_lines=3)
        row.process = p
        if problem is None:
            current = self.process is not None and self.process.pid == p.pid
            icon = "object-select-symbolic" if current else "go-next-symbolic"
            row.add_suffix(Gtk.Image(icon_name=icon))
        else:
            row.add_suffix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        return row

    def _on_process_row(self, _lb, row) -> None:
        p = getattr(row, "process", None)
        if p and p.mapfile_readable:
            self.proc_button.popdown()
            self.open_mapfile(p.mapfile, p)

    # ---------------------------------------------------------- text update

    def _units(self) -> bool:
        return self.settings.binary_units

    def _size(self, n: int) -> str:
        return format_size(n, self._units())

    def _update_texts(self) -> None:
        m = self.mapfile
        if not m:
            return
        name = os.path.basename(self.path or "")
        self.window_title.set_subtitle(name)
        self.set_title(f"{name} – Rescuemap")

        self.percent_label.set_label(f"{format_percent(m.rescued_fraction)} rescued")
        phase = m.phase
        if m.current_pass and not m.finished:
            phase += f" · pass {m.current_pass}"
        self.phase_label.set_label(phase)

        if self.process:
            p = self.process
            devs = " → ".join(_short(x) for x in (p.infile, p.outfile) if x)
            self.source_label.set_label(f"ddrescue · PID {p.pid} · {devs}")
            self.source_label.set_tooltip_text(p.cmdline)
        else:
            self.source_label.set_label(m.command_line or "")
            self.source_label.set_tooltip_text(m.command_line)
        self.path_label.set_label(_home(self.path or ""))
        self.path_label.set_tooltip_text(self.path)

        domain = m.domain_size
        for s in CARD_STATUSES:
            v = m.totals[s]
            frac = v / (m.size if s == mf.OUTSIDE_DOMAIN else domain or 1)
            detail = format_percent(frac)
            if s == mf.BAD_SECTOR:
                areas = m.bad_areas
                detail = f"{areas} area{'s' if areas != 1 else ''} · {detail}"
            self.cards[s].set(self._size(v), detail)
        self.cards[mf.OUTSIDE_DOMAIN].get_parent().set_visible(
            m.totals[mf.OUTSIDE_DOMAIN] > 0)
        self.cards["size"].set(self._size(m.size),
                               f"pending {self._size(m.pending)}")
        self.cards["pos"].set(self._size(m.current_pos - m.start),
                              format_offset(m.current_pos))

        live = self.process is not None and not self.process_ended
        self.pill.set_visible(self.process is not None or m.finished)
        for c in ("live", "ended"):
            self.pill.remove_css_class(c)
        if live:
            self.pill.set_label("● Live")
            self.pill.add_css_class("live")
        elif m.finished:
            self.pill.set_label("Finished")
            self.pill.add_css_class("ended")
        else:
            self.pill.set_label("Stopped")
            self.pill.add_css_class("ended")
        self._update_rate()
        self._update_inspector()

    def _update_rate(self) -> None:
        m = self.mapfile
        live = self.process is not None and not self.process_ended
        rate = self.rate.rate() if live else None
        if rate is not None:
            self.rate_label.set_label(format_rate(rate, self._units()))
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

    def _update_banner(self) -> None:
        if self._load_error:
            self.banner.set_title(f"The mapfile cannot be read: "
                                  f"{escape(self._load_error)}. Showing the "
                                  "last state.")
            self.banner.set_revealed(True)
        elif self.process is not None and self.process_ended:
            self.banner.set_title(f"ddrescue (PID {self.process.pid}) has "
                                  "ended. Showing the final state.")
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

    def _update_inspector(self) -> None:
        m = self.mapfile
        if not m:
            self.inspector.set_markup("")
            return
        rng = self._hover or self._selected
        if rng is None:
            start, end = self.grid.view
            n = self.grid._ncells() or 1
            text = (f"Showing {escape(format_offset(start))} – "
                    f"{escape(format_offset(end))} · "
                    f"{escape(self._size(end - start))} · "
                    f"{escape(self._size((end - start) // n))} per cell")
            if self.grid.zoomed:
                text += f" · zoom {m.size / max(end - start, 1):.1f}×"
            self.inspector.set_markup(f"<span alpha='70%'>{text}</span>")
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

    # -------------------------------------------------------------- events

    def _tick(self) -> bool:
        self._check_file()
        self._scan()
        if self.mapfile:
            self._update_rate()
        return GLib.SOURCE_CONTINUE

    def _on_view_changed(self, grid) -> None:
        self.overview.set_view(*grid.view)
        self._update_inspector()

    def _on_cell_hovered(self, _grid, start, end) -> None:
        self._hover = None if start < 0 else (start, end)
        self._update_inspector()

    def _on_cell_selected(self, _grid, start, end) -> None:
        self._selected = None if start < 0 else (start, end)
        self._update_inspector()

    def _on_theme(self, *_a) -> None:
        for w in (self.grid, self.overview, self.segments):
            w.queue_draw()
        for card in self.cards.values():
            child = card.get_first_child().get_first_child()
            if isinstance(child, Swatch):
                child.queue_draw()
        self._update_inspector()

    def _on_units(self, action, value) -> None:
        action.set_state(value)
        self.settings.binary_units = value.get_boolean()
        self.settings.save()
        self._update_texts()

    def _on_cell_size(self, action, value) -> None:
        action.set_state(value)
        self.settings.cell_size = value.get_string()
        self.settings.save()
        self._apply_cell_size()

    def _apply_cell_size(self) -> None:
        self.grid.set_cell_size(CELL_SIZES[self.settings.cell_size])

    def _on_drop(self, _target, value, _x, _y) -> bool:
        path = value.get_path() if value else None
        return bool(path) and self.open_mapfile(path)

    def _on_close(self, *_a) -> bool:
        GLib.source_remove(self._timer)
        w, h = self.get_default_size()
        if not self.is_maximized() and w > 0 and h > 0:
            self.settings.width, self.settings.height = w, h
            self.settings.save()
        return False

    # ------------------------------------------------------------- dialogs

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=escape(text), timeout=5))

    def choose_file(self) -> None:
        dialog = Gtk.FileDialog(title="Open Mapfile")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        maps = Gtk.FileFilter(name="ddrescue mapfiles")
        for pat in ("*.map", "*.mapfile", "*.log", "*.logfile"):
            maps.add_pattern(pat)
        everything = Gtk.FileFilter(name="All files")
        everything.add_pattern("*")
        filters.append(maps)
        filters.append(everything)
        dialog.set_filters(filters)
        if self.path:
            dialog.set_initial_folder(
                Gio.File.new_for_path(os.path.dirname(self.path)))
        dialog.open(self, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog, result) -> None:
        try:
            f = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelled
        if f and f.get_path():
            self.open_mapfile(f.get_path())

    def _goto_position(self) -> None:
        if not self.mapfile:
            return
        entry = Gtk.Entry(placeholder_text="e.g. 0x1A000000, 512 MB or 50%",
                          activates_default=True)
        dialog = Adw.AlertDialog(heading="Go to Position",
                                 body="Center the map on this position.",
                                 extra_child=entry,
                                 default_response="go",
                                 close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("go", "Go")
        dialog.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if response != "go":
                return
            m = self.mapfile
            pos = parse_position(entry.get_text(), m.start, m.size)
            if pos is None:
                self.toast("Unknown position format")
            else:
                if not self.grid.zoomed:
                    self.grid.zoom(16, pos)
                self.grid.center_on(pos)

        dialog.connect("response", on_response)
        dialog.present(self)

