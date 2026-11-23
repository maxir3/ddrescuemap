"""Application entry point."""

from __future__ import annotations

import argparse
import os
import signal
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import (APP_ID, AUTHOR, AUTHOR_EMAIL, CO_AUTHOR,  # noqa: E402
               CO_AUTHOR_URL, WEBSITE, __version__)
from .settings import Settings  # noqa: E402
from .window import MainWindow  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

SHORTCUTS = [
    ("General", [("<Control>o", "Open mapfile"),
                 ("F5", "Reload"),
                 ("<Control>w", "Close mapfile"),
                 ("F9", "Problem areas and history"),
                 ("<Control>e", "Export image"),
                 ("<Control><Shift>c", "Copy summary"),
                 ("<Control>q", "Quit")]),
    ("Map", [("<Control>plus", "Zoom in"),
             ("<Control>minus", "Zoom out"),
             ("<Control>0", "Show everything"),
             ("<Control>g", "Go to position")]),
]

MOUSE_HELP = ("Scroll over the map to zoom around the pointer, drag to move, "
              "double-click to zoom in, right-click to zoom out and click a "
              "cell to inspect it.")


class Application(Adw.Application):
    def __init__(self, args: argparse.Namespace) -> None:
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.args = args
        self.settings = Settings.load()
        self.connect("activate", self._on_activate)
        self.connect("startup", self._on_startup)
        self.connect("shutdown", self._on_shutdown)

    def _on_startup(self, _app) -> None:
        display = Gdk.Display.get_default()
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(HERE, "style.css"))
        Gtk.StyleContext.add_provider_for_display(
            display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        # icon when running from the source tree
        icons = os.path.join(os.path.dirname(HERE), "data", "icons")
        if os.path.isdir(icons):
            Gtk.IconTheme.get_for_display(display).add_search_path(icons)
        Gtk.Window.set_default_icon_name(APP_ID)

        for name, cb, accels in (
                ("quit", lambda *_: self.quit(), ["<Control>q"]),
                ("about", self._on_about, []),
                ("shortcuts", self._on_shortcuts, ["<Control>question"])):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.add_action(action)
            if accels:
                self.set_accels_for_action(f"app.{name}", accels)

    def _on_shutdown(self, _app) -> None:
        # app.quit() (Ctrl+Q, SIGTERM) does not close the windows first
        for win in self.get_windows():
            if isinstance(win, MainWindow):
                win.save_state()

    def _on_activate(self, _app) -> None:
        win = MainWindow(self, self.settings)
        win.present()
        if self.args.mapfile:
            win.open_mapfile(self.args.mapfile, domain_path=self.args.domain)
        else:
            win._scan(force=True)

    def _on_about(self, *_a) -> None:
        about = Adw.AboutDialog(
            application_name="ddrescuemap",
            application_icon=APP_ID,
            version=__version__,
            developer_name=AUTHOR,
            developers=[f"{AUTHOR} <{AUTHOR_EMAIL}>",
                        f"{CO_AUTHOR} {CO_AUTHOR_URL}"],
            copyright=f"© 2026 {AUTHOR}",
            website=WEBSITE,
            issue_url=f"{WEBSITE}/issues",
            comments=("Live view of GNU ddrescue rescues. Finds running "
                      "ddrescue processes and shows their mapfile as a "
                      "block map.\n\n"
                      f"Written by {AUTHOR} together with {CO_AUTHOR}, "
                      "an AI model, which wrote most of the code, the "
                      "tests and the documentation."),
            license_type=Gtk.License.GPL_3_0,
        )
        about.add_acknowledgement_section(
            "Inspired by",
            ["ddrescueview by Martin Bittermann "
             "https://sourceforge.net/projects/ddrescueview"])
        about.present(self.get_active_window())

    def _on_shortcuts(self, *_a) -> None:
        if not hasattr(Adw, "ShortcutsDialog"):  # libadwaita < 1.8
            self.get_active_window().toast(
                "Shortcuts: Ctrl+O open, F5 reload, F9 sidebar, Ctrl+± zoom, "
                "Ctrl+0 show all, Ctrl+G go to position, Ctrl+E export")
            return
        dialog = Adw.ShortcutsDialog()
        for title, items in SHORTCUTS:
            section = Adw.ShortcutsSection(title=title)
            for accel, label in items:
                section.add(Adw.ShortcutsItem(title=label, accelerator=accel))
            dialog.add(section)
        mouse = Adw.ShortcutsSection(title="Mouse")
        mouse.add(Adw.ShortcutsItem(title=MOUSE_HELP, accelerator=""))
        dialog.add(mouse)
        dialog.present(self.get_active_window())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ddrescuemap",
        description=("Graphical live view of GNU ddrescue mapfiles. Without a "
                     "mapfile argument, running ddrescue processes are found "
                     "automatically."))
    parser.add_argument("mapfile", nargs="?", help="ddrescue mapfile to show")
    parser.add_argument("-m", "--domain", metavar="FILE",
                        help="domain mapfile (as ddrescue --domain-mapfile)")
    parser.add_argument("--list", action="store_true",
                        help="list running ddrescue processes and exit")
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    if args.list:
        from .procscan import find_rescues
        procs = find_rescues()
        for p in procs:
            state = ("readable" if p.mapfile_readable else
                     "no mapfile" if not p.has_mapfile else "not accessible")
            print(f"{p.pid}\t{p.mapfile or '-'}\t({state})\t{p.cmdline}")
        return 0 if procs else 1

    # never compete with ddrescue for CPU time, e.g. while parsing a huge
    # mapfile; the window does not need much
    try:
        os.nice(10)
    except OSError:
        pass
    app = Application(args)
    # quit cleanly on Ctrl+C in the terminal and on SIGTERM
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig,
                             lambda *_: (app.quit(), GLib.SOURCE_REMOVE)[1])
    return app.run([sys.argv[0]])
