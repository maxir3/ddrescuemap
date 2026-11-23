import unittest

from ddrescuemap import export
from ddrescuemap import mapfile as mf

MAP = """\
# Mapfile. Created by GNU ddrescue version 1.30
# Command line: ddrescue /dev/sdb disk.img disk.map
# Current time: 2026-11-22 21:29:19
# current_pos  current_status  current_pass
0x00002000     -               2
0x00000000  0x00001000  +
0x00001000  0x00000200  -
0x00001200  0x00000E00  +
0x00002000  0x00000400  -
0x00002400  0x00000C00  ?
"""


class SummaryTest(unittest.TestCase):
    def test_summary(self):
        m = mf.parse(MAP)
        text = export.summary_text(m, "/mnt/disk.map", None, False)
        self.assertIn("Mapfile:   /mnt/disk.map", text)
        self.assertIn("Command:   ddrescue /dev/sdb disk.img disk.map", text)
        self.assertIn("Status:    Retrying bad sectors, pass 2", text)
        self.assertIn("Saved:     2026-11-22 21:29:19 by GNU ddrescue 1.30", text)
        self.assertIn("Rescued           7.68 kB  62.50 %\n", text)
        self.assertIn("Non-trimmed           0 B   0.00 %\n", text)
        self.assertIn("Bad sectors       1.54 kB  12.50 %  (2 areas)\n", text)
        self.assertIn("Current position  8.19 kB           0x2000\n", text)
        self.assertIn("Bad areas:\n  0x1000  512 B\n  0x2000  1.02 kB\n", text)
        self.assertNotIn("Outside domain", text)

    def test_long_area_list_is_cut(self):
        lines = ["0x0 - 1"] + [f"{i * 2} 1 -\n{i * 2 + 1} 1 +" for i in range(80)]
        m = mf.parse("\n".join(lines) + "\n")
        text = export.summary_text(m, "x.map", None, False)
        self.assertIn(f"Bad areas (first {export.MAX_LISTED_AREAS} of 80):", text)
        self.assertEqual(text.count("  1 B"), export.MAX_LISTED_AREAS)


if __name__ == "__main__":
    unittest.main()
