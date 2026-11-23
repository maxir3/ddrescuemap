"""Smoke test of the GUI. Skipped when no display is available."""

import os
import tempfile
import unittest

# Opens a real window, so it only runs when explicitly requested
# (make gui-test runs it in a headless sway session if available).
ENABLED = os.environ.get("RESCUEMAP_GUI_TESTS") == "1" and bool(
    os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))

MAPFILE = """\
# Mapfile. Created by GNU ddrescue version 1.30
# Current time: 2026-11-22 21:15:19
# current_pos  current_status  current_pass
0x20000000     ?               1
#      pos        size  status
0x00000000  0x20000000  +
0x20000000  0x00001000  -
0x20001000  0x1FFFF000  ?
"""


@unittest.skipUnless(ENABLED, "set RESCUEMAP_GUI_TESTS=1 and a display")
class WindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["XDG_CONFIG_HOME"] = cls.tmp.name  # don't touch settings
        import gi
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gio, GLib
        from rescuemap.settings import Settings
        from rescuemap.window import MainWindow
        cls.GLib = GLib
        cls.app = Adw.Application(application_id="io.github.maxir3.RescuemapTest",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register(None)
        cls.win = MainWindow(cls.app, Settings())
        cls.win.present()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.tmp.cleanup()

    def iterate(self, rounds=50):
        ctx = self.GLib.MainContext.default()
        for _ in range(rounds):
            ctx.iteration(False)

    def test_open_zoom_and_close(self):
        path = os.path.join(self.tmp.name, "test.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.win.open_mapfile(path))
        self.iterate()
        self.assertEqual(self.win.stack.get_visible_child_name(), "main")
        self.assertEqual(self.win.summary.percent_label.get_label(),
                         "50.00 % rescued")
        self.assertIn("1 area", self.win.summary.cards["-"].detail.get_label())

        self.win.grid.zoom(4, 0x20000000)
        self.iterate()
        self.assertTrue(self.win.grid.zoomed)
        self.assertIn("zoom", self.win.mapview.inspector.get_label())
        self.win.grid.reset_zoom()
        self.assertFalse(self.win.grid.zoomed)

        self.win.close_mapfile()
        self.iterate()
        self.assertEqual(self.win.stack.get_visible_child_name(), "empty")

    def test_open_invalid_file(self):
        path = os.path.join(self.tmp.name, "bad.map")
        with open(path, "w") as f:
            f.write("not a mapfile at all\n")
        self.assertFalse(self.win.open_mapfile(path))


if __name__ == "__main__":
    unittest.main()
