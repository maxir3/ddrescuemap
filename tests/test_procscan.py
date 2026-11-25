import os
import tempfile
import unittest

from ddrescuemap import procscan


class ParseArgsTest(unittest.TestCase):
    def check(self, argv, positional, **options):
        r = procscan.parse_args(argv)
        self.assertEqual(r.positional, positional)
        for k, v in options.items():
            self.assertEqual(r.options.get(k.replace("_", "-")), v)

    def test_plain(self):
        self.check(["/dev/sdb", "disk.img", "disk.map"],
                   ["/dev/sdb", "disk.img", "disk.map"])

    def test_short_options_with_separate_and_attached_args(self):
        self.check(["-b", "4096", "-c128", "-n", "/dev/sdb", "o.img", "o.map"],
                   ["/dev/sdb", "o.img", "o.map"], b="4096", c="128")

    def test_grouped_short_flags(self):
        self.check(["-fnv", "-db2048", "/dev/sdb", "o.img", "o.map"],
                   ["/dev/sdb", "o.img", "o.map"], b="2048")

    def test_long_options(self):
        self.check(["--sector-size", "2048", "--retry-passes=3", "--idirect",
                    "/dev/sr0", "cd.iso", "cd.map"],
                   ["/dev/sr0", "cd.iso", "cd.map"],
                   sector_size="2048", retry_passes="3")

    def test_abbreviated_long_option(self):
        self.check(["--sector", "2048", "/dev/sr0", "cd.iso", "cd.map"],
                   ["/dev/sr0", "cd.iso", "cd.map"], sector_size="2048")

    def test_domain_mapfile(self):
        self.check(["-m", "dom.map", "/dev/sdb", "o.img", "o.map"],
                   ["/dev/sdb", "o.img", "o.map"], domain_mapfile="dom.map")
        self.check(["--domain-mapfile=dom.map", "a", "b", "c"],
                   ["a", "b", "c"], domain_mapfile="dom.map")

    def test_optional_argument_only_attached(self):
        self.check(["-P", "/dev/sdb", "o.img", "o.map"],
                   ["/dev/sdb", "o.img", "o.map"], P="")
        self.check(["--data-preview", "/dev/sdb", "o.img", "o.map"],
                   ["/dev/sdb", "o.img", "o.map"], data_preview="")

    def test_double_dash(self):
        self.check(["--", "-weird", "o.img", "o.map"], ["-weird", "o.img", "o.map"])


class IntervalTest(unittest.TestCase):
    def test_parse_interval(self):
        for text, value in (("30", 30), ("30s", 30), ("1.5m", 90),
                            ("1/2h", 1800), ("2d", 172800)):
            self.assertEqual(procscan.parse_interval(text), value, text)
        for text in ("", "abc", "1/0", "-1", "5x", "9" * 5000,
                     "1/" + "9" * 400, "9" * 400 + ".5"):
            self.assertIsNone(procscan.parse_interval(text), text)

    def test_save_interval(self):
        self.assertIsNone(procscan.save_interval(None))
        self.assertIsNone(procscan.save_interval("-1,10m"))
        self.assertIsNone(procscan.save_interval(",10m"))
        self.assertEqual(procscan.save_interval("0"), 0)
        self.assertEqual(procscan.save_interval("2m,10m"), 120)


class FakeProc:
    """A minimal /proc tree."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def add(self, pid, comm, argv, cwd=None):
        d = os.path.join(self.root, str(pid))
        os.mkdir(d)
        with open(os.path.join(d, "comm"), "w") as f:
            f.write(comm + "\n")
        with open(os.path.join(d, "cmdline"), "wb") as f:
            f.write(b"\0".join(a.encode() for a in argv) + b"\0")
        if cwd:
            os.symlink(cwd, os.path.join(d, "cwd"))

    def close(self):
        self.tmp.cleanup()


class FindRescuesTest(unittest.TestCase):
    def setUp(self):
        self.proc = FakeProc()
        self.addCleanup(self.proc.close)
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.mapfile = os.path.join(self.work.name, "disk.map")
        open(self.mapfile, "w").close()

    def test_finds_ddrescue_and_resolves_relative_paths(self):
        self.proc.add(100, "bash", ["bash"])
        self.proc.add(200, "ddrescue",
                      ["ddrescue", "-d", "-r3", "/dev/sdb", "disk.img",
                       "disk.map"], cwd=self.work.name)
        self.proc.add(300, "sudo", ["sudo", "ddrescue", "/dev/sdc", "a", "b"])
        found = procscan.find_rescues(self.proc.root)
        self.assertEqual([p.pid for p in found], [200])
        p = found[0]
        self.assertEqual(p.infile, "/dev/sdb")
        self.assertEqual(p.outfile, os.path.join(self.work.name, "disk.img"))
        self.assertEqual(p.mapfile, self.mapfile)
        self.assertTrue(p.mapfile_readable)

    def test_unresolvable_relative_mapfile(self):
        # no cwd link: process of another user
        self.proc.add(200, "ddrescue", ["ddrescue", "/dev/sdb", "o.img", "o.map"])
        p = procscan.find_rescues(self.proc.root)[0]
        self.assertEqual(p.mapfile, "o.map")
        self.assertFalse(p.mapfile_resolved)
        self.assertFalse(p.mapfile_readable)

    def test_without_mapfile(self):
        self.proc.add(200, "ddrescue", ["ddrescue", "/dev/sdb", "/tmp/o.img"])
        p = procscan.find_rescues(self.proc.root)[0]
        self.assertFalse(p.has_mapfile)
        self.assertEqual(p.problem, "started without a mapfile")

    def test_problem(self):
        self.proc.add(200, "ddrescue", ["ddrescue", "a", "b", "disk.map"],
                      cwd=self.work.name)
        self.proc.add(201, "ddrescue", ["ddrescue", "a", "b", "rel.map"])
        self.proc.add(202, "ddrescue", ["ddrescue", "a", "b", "/nonexistent.map"])
        ok, rel, missing = procscan.find_rescues(self.proc.root)
        self.assertIsNone(ok.problem)
        self.assertIn("relative path", rel.problem)
        self.assertIn("not readable", missing.problem)

    def test_readability_is_checked_during_the_scan(self):
        """problem must not access the file: the process lists call it in
        the main loop, and on a busy network share that takes seconds."""
        self.proc.add(200, "ddrescue", ["ddrescue", "a", "b", "disk.map"],
                      cwd=self.work.name)
        p = procscan.find_rescues(self.proc.root)[0]
        os.remove(self.mapfile)
        self.assertTrue(p.mapfile_readable)
        self.assertIsNone(p.problem)

    def test_process_status(self):
        self.proc.add(200, "ddrescue", ["ddrescue", "a", "b", "c"])
        with open(os.path.join(self.proc.root, "200", "stat"), "w") as f:
            # comm with spaces and parentheses; starttime is field 22
            f.write("200 (dd (x) y) D 1 200 200 0 -1 4194304 95 0 1 0 0 0 0 0 "
                    "20 0 1 0 1500 6516736 545\n")
        with open(os.path.join(self.proc.root, "stat"), "w") as f:
            f.write("cpu  1 2 3\nbtime 1000000\nprocesses 5\n")
        st = procscan.process_status(200, self.proc.root)
        self.assertEqual(st.state, "D")
        self.assertEqual(st.start_time, 1000000 + 1500 / os.sysconf("SC_CLK_TCK"))
        self.assertIsNone(procscan.process_status(201, self.proc.root))

    def test_process_status_of_this_process(self):
        st = procscan.process_status(os.getpid())
        self.assertEqual(st.state, "R")
        import time
        self.assertLess(st.start_time, time.time() + 1)
        self.assertGreater(st.start_time, time.time() - 86400 * 365)

    def test_mapfile_interval(self):
        self.proc.add(200, "ddrescue", ["ddrescue", "--mapfile-interval=1m,5m",
                                        "a", "b", "/c"])
        self.proc.add(201, "ddrescue", ["ddrescue", "a", "b", "/c"])
        p, q = procscan.find_rescues(self.proc.root)
        self.assertEqual(p.mapfile_interval, 60)
        self.assertIsNone(q.mapfile_interval)

    def test_odd_process_does_not_break_the_scan(self):
        self.proc.add(200, "ddrescue", ["ddrescue", "a", "b", "/c"])
        self.proc.add(201, "ddrescue", ["ddrescue", "a", "b", "/d"])
        orig = procscan.save_interval

        def boom(option):
            raise RuntimeError("odd")
        procscan.save_interval = boom
        try:
            import contextlib
            import io
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(procscan.find_rescues(self.proc.root), [])
        finally:
            procscan.save_interval = orig
        self.assertIn("skipping process 200", err.getvalue())

    def test_is_running(self):
        self.proc.add(200, "ddrescue", ["ddrescue", "a", "b", "c"])
        self.assertTrue(procscan.is_running(200, self.proc.root))
        self.assertFalse(procscan.is_running(201, self.proc.root))


if __name__ == "__main__":
    unittest.main()
