import os
import tempfile
import unittest

from ddrescuemap import history


class HistoryTest(unittest.TestCase):
    def test_rates_and_average(self):
        h = history.History()
        self.assertTrue(h.add(100, 0, 0, 1000))
        self.assertFalse(h.add(100, 50, 0, 1000))   # same mapfile state
        h.add(110, 100, 0, 1000)
        h.add(130, 500, 0, 1000)
        self.assertEqual(h.rates(), [(110, 10.0), (130, 20.0)])
        self.assertEqual(h.average_rate(), 500 / 30)

    def test_new_rescue_resets(self):
        h = history.History()
        h.add(1, 500, 0, 1000)
        h.add(2, 10, 0, 1000)                       # rescued went down
        self.assertEqual(len(h.samples), 1)
        h.add(3, 20, 0, 2000)                       # other size
        self.assertEqual(len(h.samples), 1)

    def test_thinning_keeps_ends(self):
        h = history.History()
        for i in range(history.MAX_SAMPLES + 1):
            h.add(i + 1, i, 0, 10**9)
        self.assertLessEqual(len(h.samples), history.MAX_SAMPLES)
        self.assertEqual(h.samples[0].time, 1)
        self.assertEqual(h.samples[-1].time, history.MAX_SAMPLES + 1)

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_CACHE_HOME"] = d
            try:
                path = history.cache_path("/some/disk.map")
                self.assertTrue(path.startswith(d))
                h = history.History()
                h.add(1, 2, 3, 4)
                h.save(path)
                self.assertEqual(history.History.load(path).samples, h.samples)
                self.assertEqual(history.History.load(path + "x").samples, [])
            finally:
                del os.environ["XDG_CACHE_HOME"]


if __name__ == "__main__":
    unittest.main()
