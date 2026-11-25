"""Main application window: state, loading, process tracking, actions."""

from __future__ import annotations

import os
import threading
import time
import traceback
from html import escape

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from . import mapfile as mf  # noqa: E402
from . import events, export, procscan  # noqa: E402
from .history import History, cache_path  # noqa: E402
from .loader import Loader, LoadResult, describe_error  # noqa: E402
from .mapview import MapView  # noqa: E402
from .processes import ProcessList  # noqa: E402
from .settings import CELL_SIZES, Settings  # noqa: E402
from .sidebar import Sidebar  # noqa: E402
from .summary import SummaryView  # noqa: E402
from .units import RateTracker, parse_position  # noqa: E402

POLL_INTERVAL_MS = 1000     # check the open mapfile for changes
SCAN_INTERVAL_S = 3         # look for ddrescue processes
HISTORY_SAVE_S = 60         # write the history to disk at most this often


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, settings: Settings) -> None:
        super().__init__(application=app, title="ddrescuemap")
        self.settings = settings
        self.set_default_size(settings.width, settings.height)
        self.set_size_request(380, 480)

        self.path: str | None = None
        self.domain_path: str | None = None
        self.process: procscan.RescueProcess | None = None
        self.process_ended = False
        self.mapfile: mf.Mapfile | None = None
        self._file_sig: tuple[int, int] | None = None
        # signature of a load that looked truncated (see _on_loaded)
        self._suspect_sig: tuple[int, int] | None = None
        self._load_error: str | None = None
        self.processes: list[procscan.RescueProcess] = []
        self.rate = RateTracker()
        self.history = History()
        self._history_saved = 0.0
        self._last_scan = 0.0
        self._scanning = False      # a scan runs in a thread
        self._scan_again = False    # a forced scan waits for it
        self._closed = False
        # every open/close starts a new generation; results of older
        # loads are ignored
        self._generation = 0
        self._opening: tuple[str, procscan.RescueProcess | None,
                             str | None] | None = None
        self.loader = Loader(self._on_loaded)
        # notifications: unreadable bytes at the last "new errors" message
        self._notified_problem = 0
        self._error_throttle = events.ErrorThrottle()
        self._finished_notified = False
        self._tick_error: str | None = None   # last error reported by _tick
        self._stall = events.StallWatch()
        self._stall_text: str | None = None

        self._build_actions()
        self._build_ui()
        self.mapview.grid.set_cell_size(CELL_SIZES[settings.cell_size])
        self.mapview.set_binary(settings.binary_units)

        Adw.StyleManager.get_default().connect("notify::dark", self._on_theme)
        self.connect("close-request", self._on_close)
        self._timer = GLib.timeout_add(POLL_INTERVAL_MS, self._tick)

    @property
    def grid(self):
        return self.mapview.grid

    @property
    def live(self) -> bool:
        return self.process is not None and not self.process_ended

    # ------------------------------------------------------------------ UI

    def _build_actions(self) -> None:
        def add(name, cb, accels=()):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_: cb())
            self.add_action(a)
            if accels:
                self.get_application().set_accels_for_action(f"win.{name}",
                                                             list(accels))

        add("open", self.choose_file, ["<Control>o"])
        add("reload", self.reload, ["F5", "<Control>r"])
        add("zoom-in", lambda: self.grid.zoom(2),
            ["<Control>plus", "<Control>equal"])
        add("zoom-out", lambda: self.grid.zoom(0.5), ["<Control>minus"])
        add("zoom-reset", lambda: self.grid.reset_zoom(), ["<Control>0"])
        add("goto-position", self._goto_position, ["<Control>g"])
        add("export-image", self._export_image, ["<Control>e"])
        add("copy-summary", self._copy_summary, ["<Control><Shift>c"])
        add("close-mapfile", self.close_mapfile, ["<Control>w"])
        add("toggle-sidebar", lambda: self.split.set_show_sidebar(
            not self.split.get_show_sidebar()), ["F9"])

        units = Gio.SimpleAction.new_stateful(
            "binary-units", None, GLib.Variant("b", self.settings.binary_units))
        units.connect("change-state", self._on_units)
        self.add_action(units)

        notify = Gio.SimpleAction.new_stateful(
            "notifications", None,
            GLib.Variant("b", self.settings.notifications))
        notify.connect("change-state", self._on_notifications)
        self.add_action(notify)

        cells = Gio.SimpleAction.new_stateful(
            "cell-size", GLib.VariantType("s"),
            GLib.Variant("s", self.settings.cell_size))
        cells.connect("change-state", self._on_cell_size)
        self.add_action(cells)

    def _build_menu(self) -> Gio.Menu:
        menu = Gio.Menu()
        section = Gio.Menu()
        section.append("Reload", "win.reload")
        section.append("Go to Position…", "win.goto-position")
        section.append("Close Mapfile", "win.close-mapfile")
        section.append("Problem Areas and History", "win.toggle-sidebar")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append("Export Image…", "win.export-image")
        section.append("Copy Summary", "win.copy-summary")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append("Binary Units (MiB, GiB)", "win.binary-units")
        section.append("Notifications", "win.notifications")
        sizes = Gio.Menu()
        for key in CELL_SIZES:
            sizes.append(key.capitalize(), f"win.cell-size::{key}")
        section.append_submenu("Cell Size", sizes)
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append("Keyboard Shortcuts", "app.shortcuts")
        section.append("About ddrescuemap", "app.about")
        menu.append_section(None, section)
        return menu

    def _build_ui(self) -> None:
        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        header = Adw.HeaderBar()
        self.window_title = Adw.WindowTitle(title="ddrescuemap")
        header.set_title_widget(self.window_title)
        header.pack_start(Gtk.Button(icon_name="document-open-symbolic",
                                     tooltip_text="Open Mapfile… (Ctrl+O)",
                                     action_name="win.open"))

        self.proc_list = ProcessList(self._open_process, show_placeholder=True)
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

        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic",
                                       menu_model=self._build_menu(),
                                       primary=True, tooltip_text="Main Menu"))
        self.sidebar_button = Gtk.ToggleButton(
            icon_name="sidebar-show-right-symbolic",
            tooltip_text="Problem Areas and History (F9)", sensitive=False)
        header.pack_end(self.sidebar_button)
        self.pill = Gtk.Label(valign=Gtk.Align.CENTER, visible=False)
        self.pill.add_css_class("pill-label")
        header.pack_end(self.pill)
        view.add_top_bar(header)

        self.banner = Adw.Banner()
        view.add_top_bar(self.banner)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_empty_page(), "empty")
        self.stack.add_named(Adw.StatusPage(title="Reading Mapfile…",
                                            child=Adw.Spinner()), "loading")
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
        self.empty_list = ProcessList(self._open_process,
                                      show_placeholder=False)
        self.empty_list.set_size_request(420, -1)
        self.empty_list.set_visible(False)
        box.append(self.empty_list)
        return Adw.StatusPage(
            icon_name="drive-harddisk-symbolic",
            title="Waiting for ddrescue",
            description=("No running ddrescue process with a mapfile was "
                         "found. ddrescuemap keeps looking and opens it "
                         "automatically as soon as one is started.\n"
                         "You can also open or drop a mapfile here."),
            child=box)

    def _build_main_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                       margin_top=6, margin_bottom=18, margin_start=18,
                       margin_end=18)
        self.summary = SummaryView()
        page.append(self.summary)
        self.mapview = MapView()
        page.append(self.mapview)

        self.sidebar = Sidebar(self._show_area)
        self.split = Adw.OverlaySplitView(
            content=page, sidebar=self.sidebar,
            sidebar_position=Gtk.PackType.END, min_sidebar_width=280,
            max_sidebar_width=360, show_sidebar=self.settings.show_sidebar)
        self.split.bind_property(
            "show-sidebar", self.sidebar_button, "active",
            GObject.BindingFlags.BIDIRECTIONAL
            | GObject.BindingFlags.SYNC_CREATE)
        self.split.connect("notify::show-sidebar", self._on_sidebar_toggled)
        # narrow windows: the sidebar overlays the map instead
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(
            "max-width: 860sp"))
        bp.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(bp)
        return self.split

    # ------------------------------------------------------------ loading

    def open_mapfile(self, path: str,
                     process: procscan.RescueProcess | None = None,
                     domain_path: str | None = None) -> None:
        """Start loading a mapfile; it is shown as soon as it has been read.

        On failure a toast explains why and the current view stays.
        """
        path = os.path.abspath(path)
        if process is None:
            # the last scan; a newer process is adopted by the next one
            process = self._process_for(path)
        if domain_path is None and process is not None:
            domain_path = process.domain_mapfile
        self._generation += 1
        self._opening = (path, process, domain_path)
        if self.mapfile is None:
            self.stack.set_visible_child_name("loading")
        self.loader.load(path, domain_path, self._generation)

    def close_mapfile(self) -> None:
        self._save_history()
        self.history = History()
        self._generation += 1
        self._opening = None
        self.path = self.domain_path = None
        self.process = None
        self.mapfile = None
        self._file_sig = None
        self.mapview.set_mapfile(None, new_file=True)
        self.summary.clear()
        self.sidebar.update(None, self.history, self.settings.binary_units)
        self.sidebar_button.set_sensitive(False)
        self.banner.set_revealed(False)
        self.pill.set_visible(False)
        self.window_title.set_subtitle("")
        self.set_title("ddrescuemap")
        self.stack.set_visible_child_name("empty")
        self._scan(force=True)

    def reload(self) -> None:
        if self.path:
            self._file_sig = None
            self._check_file()

    def _check_file(self) -> None:
        """Reload the mapfile in the background if it changed on disk.

        No file access here: the loader thread compares the signature.
        """
        if not self.path or self.loader.busy:
            return
        self.loader.load(self.path, self.domain_path, self._generation,
                         known_sig=self._file_sig)

    def _on_loaded(self, result: LoadResult, generation: int) -> None:
        if generation != self._generation:
            return  # another file was opened or closed meanwhile
        if self._opening:
            path, process, domain_path = self._opening
            if result.path != path:
                return  # a reload of the previous file that was still running
            self._opening = None
            if result.mapfile is None:
                self.toast(f"Cannot open {os.path.basename(path)}: "
                           f"{describe_error(result.error)}")
                if self.mapfile is None:
                    self.stack.set_visible_child_name("empty")
                    self._scan(force=True)
                return
            if result.warning:
                self.toast(result.warning)
            self._save_history()
            self.path, self.domain_path = path, domain_path
            self.process = process
            self.process_ended = False
            self.rate.reset()
            self._suspect_sig = None
            self.history = History.load(cache_path(path))
            self._set_mapfile(result.mapfile, result.sig, new_file=True)
            self.stack.set_visible_child_name("main")
        elif result.path == self.path:
            if result.unchanged:
                return
            if result.incomplete:
                return  # ddrescue is writing it right now; retry on next tick
            if result.mapfile is None:
                self._show_load_error(describe_error(result.error))
                self._file_sig = result.sig
                return
            if (self.mapfile and result.sig != self._suspect_sig
                    and mf.looks_truncated(self.mapfile, result.mapfile)):
                # Probably caught while ddrescue was writing it. Keep the
                # old state; the next tick reads the file again. If it is
                # still the same file then, the change is real (e.g. a new
                # rescue with the same mapfile) and is accepted.
                self._suspect_sig = result.sig
                return
            self._suspect_sig = None
            self._set_mapfile(result.mapfile, result.sig)

    def _show_load_error(self, reason: str) -> None:
        if reason != self._load_error:
            self._load_error = reason
            self._update_banner()

    def _set_mapfile(self, mapfile: mf.Mapfile, sig,
                     new_file: bool = False) -> None:
        old = self.mapfile
        if new_file or old is None:
            self._notified_problem = events.problem_bytes(mapfile)
            self._error_throttle.reset()
            self._finished_notified = mapfile.finished
        else:
            self._check_events(old, mapfile)
        self.mapfile = mapfile
        self._file_sig = sig
        self._load_error = None
        ts = mapfile.saved_timestamp
        self.rate.add(mapfile.totals[mf.FINISHED], ts)
        if ts is not None and self.history.add(
                ts, mapfile.totals[mf.FINISHED],
                mapfile.totals[mf.BAD_SECTOR], mapfile.domain_size):
            if time.monotonic() - self._history_saved > HISTORY_SAVE_S:
                self._save_history()
        self.mapview.set_mapfile(mapfile, new_file)
        self.sidebar.update(mapfile, self.history, self.settings.binary_units)
        self.sidebar_button.set_sensitive(True)
        self._update_texts()
        self._update_banner()

    # ------------------------------------------------------------ processes

    def _process_for(self, path: str) -> procscan.RescueProcess | None:
        for p in self.processes:
            if p.mapfile and os.path.abspath(p.mapfile) == path:
                return p
        return None

    def _open_process(self, p: procscan.RescueProcess) -> None:
        self.proc_button.popdown()
        self.open_mapfile(p.mapfile, p)

    def _scan(self, force: bool = False) -> None:
        """Look for ddrescue processes in a thread (see find_rescues)."""
        if self._scanning:
            self._scan_again = self._scan_again or force
            return
        now = time.monotonic()
        if not force and now - self._last_scan < SCAN_INTERVAL_S:
            return
        self._last_scan = now
        self._scanning = True
        threading.Thread(target=self._scan_thread, name="ddrescuemap-scan",
                         daemon=True).start()

    def _scan_thread(self) -> None:
        try:
            processes = procscan.find_rescues()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            processes = None
        GLib.idle_add(self._scan_done, processes,
                      priority=GLib.PRIORITY_DEFAULT)

    def _scan_done(self, processes) -> bool:
        self._scanning = False
        if self._closed:
            return GLib.SOURCE_REMOVE
        try:
            if processes is not None:
                self._apply_scan(processes)
        except Exception as e:  # noqa: BLE001
            self._report_error(e)
        if self._scan_again:
            self._scan_again = False
            self._scan(force=True)
        return GLib.SOURCE_REMOVE

    def _apply_scan(self, processes: list[procscan.RescueProcess]) -> None:
        self.processes = processes
        current = self.process.pid if self.process else None
        self.proc_list.set_processes(self.processes, current)
        self.empty_list.set_processes(self.processes, current)
        self.empty_list.set_visible(bool(self.processes))

        if self.path:
            if self.live and not any(p.pid == self.process.pid
                                     for p in self.processes):
                self.process_ended = True
                if self.mapfile:
                    ev = events.process_ended(self.mapfile, self.process.pid,
                                              self.settings.binary_units)
                    if not (ev.kind == "finished" and self._finished_notified):
                        self._notify(ev)
                self.rate.reset()
                self._update_texts()
                self._update_banner()
            if not self.live:
                # adopt a ddrescue process (re)started for the open mapfile
                p = self._process_for(self.path)
                if p:
                    self.process = p
                    self.process_ended = False
                    self._update_texts()
                    self._update_banner()
        elif not self._opening:
            usable = [p for p in self.processes if p.problem is None]
            if len(usable) == 1:
                self.open_mapfile(usable[0].mapfile, usable[0])

    # ---------------------------------------------------------- text update

    def _update_texts(self) -> None:
        m = self.mapfile
        if not m or not self.path:
            return
        name = os.path.basename(self.path)
        self.window_title.set_subtitle(name)
        self.set_title(f"{name} – ddrescuemap")
        self.summary.update(m, self.path, self.process,
                            self.settings.binary_units)

        self.pill.set_visible(self.process is not None or m.finished)
        for c in ("live", "ended"):
            self.pill.remove_css_class(c)
        if self.live:
            self.pill.set_label("● Live")
            self.pill.add_css_class("live")
        else:
            self.pill.set_label("Finished" if m.finished else "Stopped")
            self.pill.add_css_class("ended")
        self._update_rate()

    def _update_rate(self) -> None:
        rate = self.rate.rate() if self.live else None
        self.summary.update_rate(self.mapfile, rate, self.live,
                                 self.settings.binary_units)

    def _update_banner(self) -> None:
        if self._load_error:
            self.banner.set_title(f"The mapfile cannot be read: "
                                  f"{escape(self._load_error)}. Showing the "
                                  "last state.")
            self.banner.set_revealed(True)
        elif self._stall_text:
            self.banner.set_title(escape(self._stall_text))
            self.banner.set_revealed(True)
        elif self.process is not None and self.process_ended:
            self.banner.set_title(f"ddrescue (PID {self.process.pid}) has "
                                  "ended. Showing the final state.")
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

    # -------------------------------------------------------------- events

    def _tick(self) -> bool:
        # An exception escaping a GLib timeout callback removes the timer
        # for good: the window would keep showing "Live" without ever
        # updating again. Report errors and keep the timer running.
        try:
            self._check_file()
            self._scan()
            self._check_stall()
            if self.mapfile:
                self._update_rate()
        except Exception as e:  # noqa: BLE001
            self._report_error(e)
        return GLib.SOURCE_CONTINUE

    def _report_error(self, e: Exception) -> None:
        traceback.print_exc()
        msg = f"{type(e).__name__}: {e}"
        if msg != self._tick_error:  # don't toast the same error every second
            self._tick_error = msg
            self.toast(f"Internal error: {msg}")

    def _check_stall(self) -> None:
        text = event = None
        if self.live and self.mapfile:
            status = procscan.process_status(self.process.pid)
            if status is not None:
                saved = self.mapfile.saved_timestamp or 0.0
                # a freshly (re)started ddrescue has not saved the file yet
                age = time.time() - max(saved, status.start_time)
                text, event = self._stall.check(
                    age, status.state, self.process.pid,
                    self.process.mapfile_interval)
        else:
            self._stall.reset()
        if event:
            self._notify(event)
        if text != self._stall_text:
            self._stall_text = text
            self._update_banner()

    # ------------------------------------------------------- notifications

    def _check_events(self, old: mf.Mapfile, new: mf.Mapfile) -> None:
        binary = self.settings.binary_units
        for ev in events.compare(old, new, binary):
            if ev.kind == "finished":
                self._finished_notified = True
            self._notify(ev)
        problem = events.problem_bytes(new)
        err = events.new_errors(new, self._notified_problem, binary)
        if err and self._error_throttle.allow(time.monotonic()):
            self._notify(err)
            self._notified_problem = problem
        elif problem < self._notified_problem:
            self._notified_problem = problem  # trimming recovered data

    def _notify(self, ev: events.Event) -> None:
        """Toast while the window is in front, desktop notification else."""
        if not self.settings.notifications:
            return
        if self.is_active():
            self.toast(f"{ev.title}: {ev.body}")
            return
        n = Gio.Notification.new(ev.title)
        n.set_body(ev.body)
        n.set_priority(Gio.NotificationPriority.HIGH if ev.urgent
                       else Gio.NotificationPriority.NORMAL)
        # one notification per kind: a newer one replaces the older
        self.get_application().send_notification(f"ddrescuemap-{ev.kind}", n)

    def _on_notifications(self, action, value) -> None:
        action.set_state(value)
        self.settings.notifications = value.get_boolean()
        self.settings.save()

    def _save_history(self) -> None:
        if self.path and self.history.samples:
            self.history.save(cache_path(self.path))
            self._history_saved = time.monotonic()

    def _show_area(self, block: mf.Block) -> None:
        self.grid.show_range(block.pos, block.pos + block.size)
        if self.split.get_collapsed():
            self.split.set_show_sidebar(False)  # don't cover the map

    def _on_sidebar_toggled(self, *_a) -> None:
        if not self.split.get_collapsed():
            self.settings.show_sidebar = self.split.get_show_sidebar()
            self.settings.save()

    def _on_theme(self, *_a) -> None:
        self.summary.redraw()
        self.mapview.redraw()
        self.sidebar.redraw()

    def _on_units(self, action, value) -> None:
        action.set_state(value)
        self.settings.binary_units = value.get_boolean()
        self.settings.save()
        self.mapview.set_binary(self.settings.binary_units)
        self.sidebar.update(self.mapfile, self.history,
                            self.settings.binary_units)
        self._update_texts()

    def _on_cell_size(self, action, value) -> None:
        action.set_state(value)
        self.settings.cell_size = value.get_string()
        self.settings.save()
        self.grid.set_cell_size(CELL_SIZES[self.settings.cell_size])

    def _on_drop(self, _target, value, _x, _y) -> bool:
        path = value.get_path() if value else None
        if not path:
            return False
        self.open_mapfile(path)
        return True

    def save_state(self) -> None:
        """Save history and window size; called on close and on quit."""
        self._save_history()
        w, h = self.get_default_size()
        if not self.is_maximized() and w > 0 and h > 0:
            self.settings.width, self.settings.height = w, h
            self.settings.save()

    def _on_close(self, *_a) -> bool:
        self._closed = True
        GLib.source_remove(self._timer)
        self.save_state()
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

    def _copy_summary(self) -> None:
        if not self.mapfile or not self.path:
            return
        text = export.summary_text(self.mapfile, self.path, self.process,
                                   self.live, self.settings.binary_units)
        self.get_clipboard().set_content(
            Gdk.ContentProvider.new_for_value(text))
        self.toast("Summary copied to the clipboard")

    def _export_image(self) -> None:
        if not self.mapfile or not self.path:
            return
        stem = os.path.splitext(os.path.basename(self.path))[0]
        dialog = Gtk.FileDialog(title="Export Image",
                                initial_name=f"{stem}.png")
        png = Gtk.FileFilter(name="PNG images")
        png.add_mime_type("image/png")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(png)
        dialog.set_filters(filters)
        dialog.set_initial_folder(
            Gio.File.new_for_path(os.path.dirname(self.path)))
        dialog.save(self, None, self._on_export_chosen)

    def _on_export_chosen(self, dialog, result) -> None:
        try:
            f = dialog.save_finish(result)
        except GLib.Error:
            return  # cancelled
        if f and f.get_path():
            self.export_image_to(f.get_path())

    def export_image_to(self, target: str) -> None:
        m = self.mapfile
        if not m or not self.path:
            return
        subtitle = f"{self.summary.percent_label.get_label()} · " \
                   f"{self.summary.phase_label.get_label()}"
        if m.current_time:
            subtitle += f" · saved {m.current_time}"
        try:
            export.render_image(
                target, m, self.grid, os.path.basename(self.path), subtitle,
                self.settings.binary_units,
                Adw.StyleManager.get_default().get_dark())
        except Exception as e:  # cairo raises various error types
            self.toast(f"Export failed: {describe_error(e)}")
            return
        self.toast(f"Image saved as {os.path.basename(target)}")

    def _goto_position(self) -> None:
        if not self.mapfile:
            return
        entry = Gtk.Entry(placeholder_text="e.g. 0x1A000000, 512 MB or 50%",
                          activates_default=True)
        dialog = Adw.AlertDialog(heading="Go to Position",
                                 body="Center the map on this position.",
                                 extra_child=entry, default_response="go",
                                 close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("go", "Go")
        dialog.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)

        def on_response(_d, response):
            if response != "go" or not self.mapfile:
                return
            m = self.mapfile
            pos = parse_position(entry.get_text(), m.start, m.size)
            if pos is None:
                self.toast("Unknown position format")
                return
            if not self.grid.zoomed:
                self.grid.zoom(16, pos)
            self.grid.center_on(pos)

        dialog.connect("response", on_response)
        dialog.present(self)
