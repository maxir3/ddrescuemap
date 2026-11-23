import os
import tempfile
import unittest

from ddrescuemap import mapfile as mf

# written by GNU ddrescue 1.30 in --test-mode
REAL = """\
# Mapfile. Created by GNU ddrescue version 1.30
# Command line: ddrescue -q --test-mode=bad.map in.img out.img rescue.map
# Start time:   2026-11-22 21:15:19
# Current time: 2026-11-22 21:15:19
# Finished
# current_pos  current_status  current_pass
0x02013C00     +               1
#      pos        size  status
0x00000000  0x01000000  +
0x01000000  0x00010000  -
0x01010000  0x01000000  +
0x02010000  0x00004000  -
0x02014000  0x01FEC000  +
"""

OLD = """\
# Rescue Logfile. Created by GNU ddrescue version 1.16
# current_pos  current_status
0x00000400     ?
#      pos        size  status
0x00000000  0x00000400  +
0x00000400  0x00000C00  ?
"""


class ParseTest(unittest.TestCase):
    def test_real_mapfile(self):
        m = mf.parse(REAL)
        self.assertEqual(m.version, "1.30")
        self.assertEqual(m.command_line,
                         "ddrescue -q --test-mode=bad.map in.img out.img rescue.map")
        self.assertEqual(m.current_pos, 0x02013C00)
        self.assertEqual(m.current_status, "+")
        self.assertEqual(m.current_pass, 1)
        self.assertTrue(m.finished)
        self.assertEqual(m.size, 64 * 1024 * 1024)
        self.assertEqual(m.totals[mf.BAD_SECTOR], 0x10000 + 0x4000)
        self.assertEqual(m.totals[mf.FINISHED], m.size - 0x14000)
        self.assertEqual(m.bad_areas, 2)
        self.assertEqual(m.pending, 0x14000)
        self.assertIsNotNone(m.current_timestamp)

    def test_old_format_without_pass(self):
        m = mf.parse(OLD)
        self.assertIsNone(m.current_pass)
        self.assertEqual(m.phase, "Copying non-tried blocks")
        self.assertEqual(m.totals[mf.NON_TRIED], 0xC00)
        self.assertIsNone(m.current_timestamp)

    def test_number_formats(self):
        self.assertEqual(mf.parse_number("0x1F"), 31)
        self.assertEqual(mf.parse_number("010"), 8)
        self.assertEqual(mf.parse_number("1_000"), 1000)
        self.assertEqual(mf.parse_number("0"), 0)
        with self.assertRaises(ValueError):
            mf.parse_number("-1")

    def test_incomplete_file(self):
        with self.assertRaises(mf.IncompleteMapfileError):
            mf.parse(REAL[:-1])  # missing final newline: still being written
        with self.assertRaises(mf.IncompleteMapfileError):
            mf.parse("# only comments\n")

    def test_invalid_files(self):
        for text in ("hello world foo bar\n",
                     "0x0 ? 1\n0x0 0x10 X\n",
                     "0x0 ? 1\n0x0 0x10 +\n0x8 0x10 -\n"):
            with self.subTest(text=text), self.assertRaises(mf.MapfileError):
                mf.parse(text)

    def test_adjacent_bad_blocks_are_one_area(self):
        m = mf.parse("0x0 - 1\n0x0 0x10 -\n0x10 0x10 -\n0x20 0x10 +\n"
                     "0x30 0x10 -\n")
        self.assertEqual(m.bad_areas, 2)

    def test_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.map")
            with open(p, "w") as f:
                f.write(REAL)
            self.assertEqual(mf.load(p).path, p)

    def test_load_detects_change_while_reading(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.map")
            with open(p, "w") as f:
                f.write(REAL)
            real_fstat = os.fstat
            calls = []

            def fstat(fd):
                st = real_fstat(fd)
                calls.append(st)
                if len(calls) == 2:   # ddrescue wrote between the two calls
                    with open(p, "a") as f:
                        f.write("0x0 0x0 ?\n")
                    return real_fstat(fd)
                return st
            mf.os.fstat = fstat
            try:
                with self.assertRaises(mf.IncompleteMapfileError):
                    mf.load(p)
            finally:
                mf.os.fstat = real_fstat

    def test_saved_timestamp_is_file_mtime(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.map")
            with open(p, "w") as f:
                f.write(REAL)
            os.utime(p, ns=(1_800_000_000_500_000_000,) * 2)
            m = mf.load(p)
            self.assertEqual(m.saved_timestamp, 1_800_000_000.5)
            dom = mf.restrict_to_domain(m, m)
            self.assertEqual(dom.saved_timestamp, 1_800_000_000.5)
        # parsed text: the header is all there is
        m = mf.parse(REAL)
        self.assertIsNone(m.mtime)
        self.assertEqual(m.saved_timestamp, m.current_timestamp)

    def test_looks_truncated(self):
        full = mf.parse("0x0 ? 1\n0x0 0x100 +\n0x100 0x100 ?\n")
        cut = mf.parse("0x0 ? 1\n0x0 0x100 +\n")
        self.assertTrue(mf.looks_truncated(full, cut))
        self.assertFalse(mf.looks_truncated(cut, full))
        self.assertFalse(mf.looks_truncated(full, full))
        less = mf.parse("0x0 ? 1\n0x0 0x80 +\n0x80 0x180 ?\n")
        self.assertTrue(mf.looks_truncated(full, less))


class CellTest(unittest.TestCase):
    def setUp(self):
        # 1000 bytes: 0-499 finished, 500-509 bad, 510-999 non-tried
        self.m = mf.parse("0x0 ? 1\n0 500 +\n500 10 -\n510 490 ?\n")

    def test_cell_of_and_start_are_inverse(self):
        for span, n in ((1000, 7), (1000, 1000), (12345, 100), (10, 3)):
            for i in range(n):
                a = mf.cell_start(i, 0, span, n)
                b = mf.cell_start(i + 1, 0, span, n)
                self.assertLess(a, b)
                self.assertEqual(mf.cell_of(a, 0, span, n), i)
                self.assertEqual(mf.cell_of(b - 1, 0, span, n), i)

    def test_masks(self):
        masks = self.m.cell_masks(0, 1000, 10)
        F, B, N = (mf.STATUS_BITS[s] for s in "+-?")
        self.assertEqual(list(masks), [F] * 5 + [B | N] + [N] * 4)

    def test_small_bad_area_is_visible_in_coarse_cells(self):
        masks = self.m.cell_masks(0, 1000, 2)
        self.assertTrue(masks[1] & mf.STATUS_BITS["-"])

    def test_zoomed_masks(self):
        masks = self.m.cell_masks(490, 520, 3)
        F, B, N = (mf.STATUS_BITS[s] for s in "+-?")
        self.assertEqual(list(masks), [F, B, N])

    def test_stats_in_range(self):
        s = self.m.stats_in_range(495, 515)
        self.assertEqual((s["+"], s["-"], s["?"]), (5, 10, 5))
        self.assertEqual(sum(self.m.stats_in_range(0, 1000).values()), 1000)

    def test_large_mapfile_is_fast_enough(self):
        lines = ["0x0 ? 1"]
        pos = 0
        for i in range(200_000):
            lines.append(f"0x{pos:X} 0x200 {'+-'[i % 2]}")
            pos += 0x200
        m = mf.parse("\n".join(lines) + "\n")
        import time
        t = time.perf_counter()
        m.cell_masks(0, m.end, 20_000)
        self.assertLess(time.perf_counter() - t, 1.0)


class DomainTest(unittest.TestCase):
    def test_restrict_to_domain(self):
        m = mf.parse("0x0 ? 1\n0 100 +\n100 100 ?\n")
        domain = mf.parse("0x0 + 1\n0 50 ?\n50 100 +\n150 50 ?\n")
        r = mf.restrict_to_domain(m, domain)
        self.assertEqual([(b.pos, b.size, b.status) for b in r.blocks],
                         [(0, 50, "o"), (50, 50, "+"), (100, 50, "?"),
                          (150, 50, "o")])
        self.assertEqual(r.domain_size, 100)
        self.assertEqual(r.rescued_fraction, 0.5)


class AreasTest(unittest.TestCase):
    def test_areas_merge_adjacent_blocks(self):
        m = mf.parse("0x0 ? 1\n0 10 -\n10 10 -\n20 10 +\n30 5 /\n35 5 -\n")
        self.assertEqual(m.areas("-"), [mf.Block(0, 20, "-"), mf.Block(35, 5, "-")])
        self.assertEqual(m.areas("-/"), [mf.Block(0, 20, "-"), mf.Block(30, 5, "/"),
                                         mf.Block(35, 5, "-")])
        self.assertEqual(len(m.areas("-")), m.bad_areas)


if __name__ == "__main__":
    unittest.main()
