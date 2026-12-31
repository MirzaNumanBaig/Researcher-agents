import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agents"))
import slot_retry_due as sr  # noqa: E402

CFG = {"gate": {"slots_utc": [3, 7, 11, 15, 19, 23], "daily_cap": 6}}


def at(h, m=35):
    return datetime(2026, 12, 31, h, m, tzinfo=timezone.utc)


class SlotRetry(unittest.TestCase):
    def test_empty_slot_is_retried_inside_its_window(self):
        log = [{"slug": "a", "time": "2026-12-31T03:13:00Z"}]
        self.assertTrue(sr.due(log, 11, at(11), CFG))
        self.assertTrue(sr.due(log, 11, at(12, 5), CFG))

    def test_filled_slot_full_day_closed_window_or_pause_is_not(self):
        log = [{"slug": "a", "time": "2026-12-31T11:20:00Z"}]
        self.assertFalse(sr.due(log, 11, at(11), CFG))  # slot has its post
        full = [{"slug": str(i), "time": "2026-12-31T0%d:10:00Z" % i} for i in range(6)]
        self.assertFalse(sr.due(full, 11, at(11), CFG))  # day reached its 6
        self.assertFalse(sr.due([], 11, at(13, 5), CFG))  # window closed
        self.assertFalse(sr.due([], 12, at(12), CFG))  # not a slot
        self.assertFalse(sr.due([], 11, at(11), {**CFG, "paused": True}))

    def test_yesterdays_posts_and_updates_do_not_count(self):
        log = [{"slug": "a", "time": "2026-12-30T23:10:00Z"}, {"time": "2026-12-31T11:30:00Z"}]
        self.assertTrue(sr.due(log, 11, at(11), CFG))


if __name__ == "__main__":
    unittest.main()
