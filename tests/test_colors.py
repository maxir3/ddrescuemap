import sys
import time
import unittest

from ddrescuemap import colors
from ddrescuemap import mapfile as mf


class ColorTest(unittest.TestCase):
    def test_single_status_keeps_its_color(self):
        for dark in (False, True):
            for s in mf.ALL_STATUSES:
                got = colors.mask_color(mf.STATUS_BITS[s], dark)
                for x, y in zip(got, colors.status_color(s, dark)):
                    self.assertAlmostEqual(x, y)

    def test_bad_sector_dominates(self):
        mask = mf.STATUS_BITS["+"] | mf.STATUS_BITS["-"]
        r, g, b = colors.mask_color(mask, False)
        self.assertGreater(r, g)

    def test_pixel_table_layout(self):
        table = colors.pixel_table(False)
        self.assertEqual(len(table), 256)
        self.assertEqual(table[0], bytes(4))  # empty cell: transparent
        argb = int.from_bytes(table[mf.STATUS_BITS["-"]], sys.byteorder)
        self.assertEqual(argb, 0xFFE01B24)    # opaque red #e01b24

    def test_mask_pixels_is_fast(self):
        masks = bytes(range(64)) * 4000        # 256 000 cells
        t = time.perf_counter()
        data = colors.mask_pixels(masks, True)
        self.assertLess(time.perf_counter() - t, 0.5)
        self.assertEqual(len(data), len(masks) * 4)


if __name__ == "__main__":
    unittest.main()
