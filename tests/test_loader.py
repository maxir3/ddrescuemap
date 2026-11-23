import contextlib
import io
import os
import tempfile
import time
import unittest

from gi.repository import GLib

from ddrescuemap import loader
from ddrescuemap import mapfile as mf

GOOD = "0x0 ? 1\n0x0 0x100 +\n0x100 0x100 ?\n"


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_good_file(self):
        r = loader.read(self.write("a.map", GOOD), None)
        self.assertIsNone(r.error)
        self.assertEqual(r.mapfile.size, 0x200)
        self.assertIsNotNone(r.sig)

    def test_missing_file(self):
        r = loader.read(os.path.join(self.tmp.name, "nope.map"), None)
        self.assertIsInstance(r.error, FileNotFoundError)
        self.assertIsNone(r.sig)
        self.assertEqual(loader.describe_error(r.error), "file not found")

    def test_incomplete_file(self):
        r = loader.read(self.write("a.map", GOOD[:-1]), None)
        self.assertTrue(r.incomplete)
        self.assertIsNotNone(r.sig)

    def test_empty_mapfile(self):
        r = loader.read(self.write("a.map", "0x0 ? 1\n"), None)
        self.assertIsInstance(r.error, mf.MapfileError)

    def test_broken_domain_is_a_warning(self):
        r = loader.read(self.write("a.map", GOOD), self.write("d.map", "junk\n"))
        self.assertIsNotNone(r.mapfile)
        self.assertIn("Domain mapfile ignored", r.warning)

    def test_domain_is_applied(self):
        r = loader.read(self.write("a.map", GOOD),
                        self.write("d.map", "0x0 + 1\n0x0 0x80 +\n0x80 0x180 ?\n"))
        self.assertEqual(r.mapfile.totals[mf.OUTSIDE_DOMAIN], 0x180)


class LoaderTest(unittest.TestCase):
    def test_runs_in_thread_and_queues_newest(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i in range(3):
                p = os.path.join(d, f"{i}.map")
                with open(p, "w") as f:
                    f.write(GOOD)
                paths.append(p)
            got = []
            ld = loader.Loader(lambda r, token: got.append((r.path, token)))
            ld.load(paths[0], None, 0)
            self.assertTrue(ld.busy)
            ld.load(paths[1], None, 1)   # replaced by the next one
            ld.load(paths[2], None, 2)
            ctx = GLib.MainContext.default()
            deadline = time.monotonic() + 5
            while len(got) < 2 and time.monotonic() < deadline:
                ctx.iteration(False)
                time.sleep(0.005)
            self.assertEqual(got, [(paths[0], 0), (paths[2], 2)])
            self.assertFalse(ld.busy)

    def test_unexpected_exception_does_not_block(self):
        """A crash while reading must not leave the loader busy forever."""
        got = []
        ld = loader.Loader(lambda r, token: got.append(r))
        orig = loader.read
        loader.read = lambda *a: 1 / 0
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                ld.load("/x.map", None, 0)
                ctx = GLib.MainContext.default()
                deadline = time.monotonic() + 5
                while not got and time.monotonic() < deadline:
                    ctx.iteration(False)
                    time.sleep(0.005)
        finally:
            loader.read = orig
        self.assertIsInstance(got[0].error, ZeroDivisionError)
        self.assertIsNone(got[0].mapfile)
        self.assertFalse(ld.busy)


if __name__ == "__main__":
    unittest.main()
