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

    def test_merge(self):
        a, b = history.History(), history.History()
        for t in (1, 3, 5):
            a.add(t, t * 10, 0, 1000)
        for t in (2, 4, 6):
            b.add(t, t * 10, 0, 1000)
        b.samples.insert(0, history.Sample(0, 0, 0, 1000))   # before a's start
        b.add(7, 70, 0, 999)                                  # other rescue
        a.merge(b)
        self.assertEqual([s.time for s in a.samples], [1, 3, 5])
        b = history.History([history.Sample(t, t * 10, 0, 1000)
                             for t in (0, 2, 4, 6)])
        a.merge(b)
        self.assertEqual([s.time for s in a.samples], [1, 2, 3, 4, 5, 6])

    def test_two_windows_share_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "h.json")
            a, b = history.History(), history.History()
            a.add(1, 10, 0, 1000)
            a.save(path)
            b = history.History.load(path)
            a.add(2, 20, 0, 1000)
            b.add(3, 30, 0, 1000)
            a.save(path)
            b.save(path)
            self.assertEqual([s.time for s in history.History.load(path).samples],
                             [1, 2, 3])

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
