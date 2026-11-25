"""Smoke test of the GUI. Skipped when no display is available."""

import os
import sys
import tempfile
import unittest

from ddrescuemap import mapfile as mf


def grid_dark() -> bool:
    from gi.repository import Adw
    return Adw.StyleManager.get_default().get_dark()

# Opens a real window, so it only runs when explicitly requested
# (make gui-test runs it in a headless sway session if available).
ENABLED = os.environ.get("DDRESCUEMAP_GUI_TESTS") == "1" and bool(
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


@unittest.skipUnless(ENABLED, "set DDRESCUEMAP_GUI_TESTS=1 and a display")
class WindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        # don't touch the user's settings and history
        os.environ["XDG_CONFIG_HOME"] = cls.tmp.name
        os.environ["XDG_CACHE_HOME"] = cls.tmp.name
        import gi
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gio, GLib
        from ddrescuemap import window
        from ddrescuemap.settings import Settings
        from ddrescuemap.window import MainWindow
        # independent of ddrescue processes running on this machine
        cls._find = window.procscan.find_rescues
        window.procscan.find_rescues = lambda *a: []
        cls.GLib = GLib
        cls.app = Adw.Application(application_id="io.github.maxir3.ddrescuemap.Test",
                                  flags=Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register(None)
        cls.win = MainWindow(cls.app, Settings())
        cls.win.present()

    @classmethod
    def tearDownClass(cls):
        from ddrescuemap import window
        window.procscan.find_rescues = cls._find
        cls.win.close()
        cls.tmp.cleanup()

    def iterate(self, rounds=50):
        ctx = self.GLib.MainContext.default()
        for _ in range(rounds):
            ctx.iteration(False)

    def open_and_wait(self, path, timeout=5.0):
        """Open a mapfile and run the main loop until loading is done."""
        import time
        self.win.open_mapfile(path)
        ctx = self.GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while self.win._opening and time.monotonic() < deadline:
            ctx.iteration(False)
            time.sleep(0.005)
        self.iterate()
        return self.win.path == os.path.abspath(path)

    def test_open_zoom_and_close(self):
        path = os.path.join(self.tmp.name, "test.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.open_and_wait(path))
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

    def test_problem_areas_and_history(self):
        path = os.path.join(self.tmp.name, "areas.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.open_and_wait(path))
        areas = self.win.sidebar.areas
        self.assertEqual(areas.model.get_n_items(), 1)
        block = areas.model.get_item(0).block
        self.assertEqual((block.pos, block.status), (0x20000000, "-"))
        areas.listview.emit("activate", 0)
        self.iterate()
        self.assertTrue(self.win.grid.zoomed)
        v0, v1 = self.win.grid.view
        self.assertTrue(v0 <= block.pos < block.pos + block.size <= v1)
        self.assertIn("Bad sectors 100.00 %", self.win.mapview.inspector.get_text())
        # the history got its first sample and was saved on close
        self.assertEqual(len(self.win.history.samples), 1)
        self.win.close_mapfile()
        from ddrescuemap.history import History, cache_path
        self.assertEqual(len(History.load(cache_path(path)).samples), 1)

    def test_notifications(self):
        path = os.path.join(self.tmp.name, "notify.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.open_and_wait(path))
        sent = []
        app = self.win.get_application()
        app.send_notification = lambda nid, n: sent.append(nid)
        self.win.is_active = lambda: False     # window in the background
        try:
            # ddrescue finds more errors and then finishes
            more = MAPFILE.replace("0x20000000     ?", "0x20000000     *").replace(
                "0x20001000  0x1FFFF000  ?", "0x20001000  0x00010000  *\n"
                "0x20011000  0x1FFEF000  +")
            self.rewrite(path, more)
            self.assertEqual(sent, ["ddrescuemap-phase", "ddrescuemap-errors"])
            done = more.replace("0x20000000     *", "0x20000000     +")
            self.rewrite(path, done)
            self.assertEqual(sent[-1], "ddrescuemap-finished")
            n = len(sent)
            self.rewrite(path, done.replace("# Current", "#  Current"))
            self.assertEqual(len(sent), n)        # nothing new
        finally:
            del self.win.is_active
            del app.send_notification

    def test_truncated_read_is_ignored_once(self):
        path = os.path.join(self.tmp.name, "cut.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.open_and_wait(path))
        full = self.win.mapfile
        samples = len(self.win.history.samples)
        # caught at a line break while ddrescue writes a newer state
        cut = MAPFILE.replace("2026-11-22 21:15:19", "2026-11-22 21:16:19")
        cut = cut[:cut.index("0x20000000  0x00001000")]
        self.rewrite(path, cut)
        self.assertIs(self.win.mapfile, full)
        self.assertEqual(len(self.win.history.samples), samples)
        # still the same file on the next read: a real change, accepted
        self.rewrite(path, None)
        self.assertEqual(self.win.mapfile.end, 0x20000000)

    def test_stall_banner_and_notification(self):
        import time
        from ddrescuemap import procscan, window
        path = os.path.join(self.tmp.name, "stall.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.open_and_wait(path))
        sent = []
        self.win.process = procscan.RescueProcess(
            4711, 0, "/dev/sdx", "o.img", path, None, "/", "ddrescue …")
        self.win.process_ended = False
        self.win.mapfile.mtime = time.time() - 1000
        orig = window.procscan.process_status
        window.procscan.process_status = lambda pid: procscan.ProcessStatus("D", 0.0)
        self.win.is_active = lambda: False
        app = self.win.get_application()
        app.send_notification = lambda nid, n: sent.append(nid)
        try:
            self.win._check_stall()
            self.assertTrue(self.win.banner.get_revealed())
            self.assertIn("waiting for the drive", self.win.banner.get_title())
            self.assertEqual(sent, ["ddrescuemap-stalled"])
            self.win._check_stall()
            self.assertEqual(len(sent), 1)
            self.win.mapfile.mtime = time.time()     # saved again
            self.win._check_stall()
            self.assertFalse(self.win.banner.get_revealed())
        finally:
            window.procscan.process_status = orig
            del self.win.is_active
            del app.send_notification
            self.win.process = None
            self.win.close_mapfile()

    def test_scan_runs_outside_the_main_thread(self):
        """Checking a mapfile on a busy network share can take seconds."""
        import threading
        import time
        from ddrescuemap import procscan, window
        threads = []
        proc = procscan.RescueProcess(
            4711, 0, "/dev/sdx", "o.img", "/nonexistent/o.map", None, "/",
            "ddrescue /dev/sdx o.img /nonexistent/o.map")

        def find(*a):
            threads.append(threading.current_thread())
            return [proc]
        orig = window.procscan.find_rescues
        window.procscan.find_rescues = find
        try:
            self.win._scan(force=True)
            self.assertEqual(self.win.processes, [])   # not done yet
            ctx = self.GLib.MainContext.default()
            deadline = time.monotonic() + 5
            while self.win._scanning and time.monotonic() < deadline:
                ctx.iteration(False)
                time.sleep(0.005)
            self.assertEqual(self.win.processes, [proc])
            self.assertTrue(self.win.empty_list.get_visible())
            self.assertEqual(len(threads), 1)
            self.assertIsNot(threads[0], threading.main_thread())
            # opening a file uses the result of the last scan
            self.win.open_mapfile("/nonexistent/other.map")
            self.assertEqual(len(threads), 1)
        finally:
            window.procscan.find_rescues = orig
            self.win.processes = []
            self.win.close_mapfile()
            ctx = self.GLib.MainContext.default()
            deadline = time.monotonic() + 5
            while (self.win._scanning or self.win._opening) \
                    and time.monotonic() < deadline:
                ctx.iteration(False)
                time.sleep(0.005)
            self.iterate()

    def test_tick_survives_errors(self):
        import contextlib
        import io

        def boom(*a, **kw):
            raise RuntimeError("boom")
        self.win._scan = boom
        try:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertTrue(self.win._tick())
                self.assertTrue(self.win._tick())
        finally:
            del self.win._scan
        self.assertEqual(err.getvalue().count("RuntimeError: boom"), 2)
        self.assertEqual(self.win._tick_error, "RuntimeError: boom")

    def rewrite(self, path, text):
        """Write ``text`` (None: leave the file as it is) and reload."""
        import time
        if text is not None:
            with open(path, "w") as f:
                f.write(text)
        self.win.reload()
        ctx = self.GLib.MainContext.default()
        deadline = time.monotonic() + 5
        while self.win.loader.busy and time.monotonic() < deadline:
            ctx.iteration(False)
            time.sleep(0.005)
        self.iterate()

    def test_export(self):
        import cairo
        path = os.path.join(self.tmp.name, "export.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.open_and_wait(path))
        png = os.path.join(self.tmp.name, "export.png")
        self.win.export_image_to(png)
        img = cairo.ImageSurface.create_from_png(png)
        self.assertEqual(img.get_width(), 1600)
        # background is opaque everywhere, also in the gaps between cells
        data = bytes(img.get_data())
        self.assertNotIn(0, data[3::4])
        self.win.lookup_action("copy-summary").activate(None)
        self.iterate()

    def test_render_offscreen(self):
        import cairo
        path = os.path.join(self.tmp.name, "render.map")
        with open(path, "w") as f:
            f.write(MAPFILE)
        self.assertTrue(self.open_and_wait(path))
        grid = self.win.grid
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 100)
        grid.render(cairo.Context(surface), 200, 100, decorations=False)
        cols, rows, step, x0, y0 = grid._geometry(200, 100)
        data = surface.get_data()
        stride = surface.get_stride()

        def pixel(x, y):
            off = y * stride + x * 4
            return int.from_bytes(bytes(data[off:off + 4]), sys.byteorder)

        from ddrescuemap.colors import mask_color
        # first cell: rescued only; gap after it: transparent
        r, g, b = (round(c * 255) for c in mask_color(mf.STATUS_BITS["+"],
                                                       grid_dark()))
        self.assertEqual(pixel(x0 + 1, y0 + 1), 0xFF000000 | r << 16 | g << 8 | b)
        self.assertEqual(pixel(x0 + grid.cell_size, y0 + 1) >> 24, 0)

    def test_open_invalid_file(self):
        path = os.path.join(self.tmp.name, "bad.map")
        with open(path, "w") as f:
            f.write("not a mapfile at all\n")
        self.assertFalse(self.open_and_wait(path))
        self.assertIsNone(self.win._opening)


if __name__ == "__main__":
    unittest.main()
