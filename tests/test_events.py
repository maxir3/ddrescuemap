import unittest

from ddrescuemap import events
from ddrescuemap import mapfile as mf


def mapfile(status, blocks, pass_=1):
    lines = [f"0x0 {status} {pass_}"] + [f"{p} {s} {st}" for p, s, st in blocks]
    return mf.parse("\n".join(lines) + "\n")


class CompareTest(unittest.TestCase):
    def test_finished(self):
        old = mapfile("-", [(0, 900, "+"), (900, 100, "-")])
        new = mapfile("+", [(0, 900, "+"), (900, 100, "-")])
        (e,) = events.compare(old, new)
        self.assertEqual(e.kind, "finished")
        self.assertTrue(e.urgent)
        self.assertEqual(e.body, "90.00 % rescued, 100 B in 1 bad area")

    def test_phase_change(self):
        old = mapfile("?", [(0, 500, "+"), (500, 500, "?")])
        new = mapfile("*", [(0, 500, "+"), (500, 500, "?")])
        (e,) = events.compare(old, new)
        self.assertEqual(e.kind, "phase")
        self.assertEqual(e.title, "ddrescue: Trimming non-trimmed blocks (pass 1)")

    def test_new_errors_since_last_notification(self):
        m = mapfile("?", [(0, 600, "+"), (600, 50, "*"), (650, 350, "?")])
        e = events.new_errors(m, 0)
        self.assertEqual(e.kind, "errors")
        self.assertIn("50 B more", e.body)
        self.assertIn("20 B more", events.new_errors(m, 30).body)
        self.assertIsNone(events.new_errors(m, 50))

    def test_trimming_moves_errors_without_new_event(self):
        # non-trimmed becoming bad/non-scraped is no new error
        old = mapfile("*", [(0, 900, "+"), (900, 100, "*")])
        new = mapfile("*", [(0, 950, "+"), (950, 10, "/"), (960, 40, "*")])
        self.assertEqual(events.compare(old, new), [])
        self.assertIsNone(events.new_errors(new, events.problem_bytes(old)))

    def test_nothing_new(self):
        m = mapfile("?", [(0, 1000, "?")])
        self.assertEqual(events.compare(m, m), [])

    def test_process_ended(self):
        done = mapfile("+", [(0, 1000, "+")])
        self.assertEqual(events.process_ended(done, 7).kind, "finished")
        e = events.process_ended(mapfile("?", [(0, 1000, "?")]), 7)
        self.assertEqual(e.kind, "stopped")
        self.assertIn("PID 7", e.title)
        self.assertIn("copying non-tried blocks", e.body)


class ThrottleTest(unittest.TestCase):
    def test_throttle(self):
        t = events.ErrorThrottle(300)
        self.assertTrue(t.allow(0))
        self.assertFalse(t.allow(100))
        self.assertTrue(t.allow(300))
        t.reset()
        self.assertTrue(t.allow(301))


if __name__ == "__main__":
    unittest.main()
