import os
import unittest

from ddrescuemap import units


class FormatTest(unittest.TestCase):
    def test_size(self):
        self.assertEqual(units.format_size(0), "0 B")
        self.assertEqual(units.format_size(999), "999 B")
        self.assertEqual(units.format_size(1_610_000_000), "1.61 GB")
        self.assertEqual(units.format_size(65_536), "65.5 kB")
        self.assertEqual(units.format_size(1536, binary=True), "1.50 KiB")
        self.assertEqual(units.format_size(500 * 1024**3, binary=True), "500 GiB")

    def test_duration(self):
        self.assertEqual(units.format_duration(42), "42 s")
        self.assertEqual(units.format_duration(600), "10 min")
        self.assertEqual(units.format_duration(3 * 3600 + 300), "3 h 05 min")
        self.assertEqual(units.format_duration(3 * 86400 + 4 * 3600), "3 d 4 h")

    def test_percent(self):
        self.assertEqual(units.format_percent(0.5), "50.00 %")
        self.assertEqual(units.format_percent(0.00001), "<0.01 %")
        self.assertEqual(units.format_percent(0.99999), ">99.99 %")
        self.assertEqual(units.format_percent(1), "100.00 %")


class PathTest(unittest.TestCase):
    def test_display_path(self):
        home = os.path.expanduser("~")
        self.assertEqual(units.display_path(home + "/x/disk.map"), "~/x/disk.map")
        self.assertEqual(units.display_path("/srv/disk.map"), "/srv/disk.map")
        self.assertEqual(units.display_path(home + "x"), home + "x")

    def test_short_path(self):
        self.assertEqual(units.short_path("/dev/sdb"), "/dev/sdb")
        self.assertEqual(units.short_path("/mnt/backup/disk.img"), "disk.img")


class ParsePositionTest(unittest.TestCase):
    def test_formats(self):
        p = units.parse_position
        self.assertEqual(p("0x1A00", 0, 1000), 0x1A00)
        self.assertEqual(p("512 MB", 0, 1), 512_000_000)
        self.assertEqual(p("4GiB", 0, 1), 4 * 1024**3)
        self.assertEqual(p("1000s", 0, 1), 512_000)
        self.assertEqual(p("1_000", 0, 1), 1000)
        self.assertEqual(p("50%", 100, 1000), 600)
        self.assertIsNone(p("", 0, 1))
        self.assertIsNone(p("12 parsecs", 0, 1))


class RateTrackerTest(unittest.TestCase):
    def test_rate_from_mapfile_timestamps(self):
        r = units.RateTracker(window=300)
        r.add(0, 1000.0)
        self.assertIsNone(r.rate())
        r.add(10_000_000, 1010.0)
        self.assertEqual(r.rate(), 1_000_000)
        r.add(10_000_000, 1010.0)  # same mapfile state read again
        self.assertEqual(r.rate(), 1_000_000)

    def test_old_samples_expire(self):
        r = units.RateTracker(window=60)
        r.add(0, 0.0)
        r.add(100, 50.0)
        r.add(1100, 100.0)  # first sample is now older than 60 s
        self.assertEqual(r.rate(), 1000 / 50)

    def test_reset_on_decrease(self):
        r = units.RateTracker()
        r.add(1000, 0.0)
        r.add(10, 10.0)
        self.assertIsNone(r.rate())


if __name__ == "__main__":
    unittest.main()
