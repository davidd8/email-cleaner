import os
import tempfile
import unittest

from mailclean import config, db, notify, report, storage

GB, MB, DAY = 10**9, 10**6, 86_400_000


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["MAILCLEAN_HOME"] = self.tmp.name
        self.conn = db.connect()
        self.conn.executescript(storage.SCHEMA)
        self.a = {"total_bytes": 1250 * MB, "growth_per_month": 50 * MB, "reclaimable": 259 * MB,
                  "tier_bytes": {"safe": 132 * MB, "likely": 127 * MB, "review": 172 * MB},
                  "trash": (1 * MB, 3), "spam": (25 * MB, 90)}

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()
        del os.environ["MAILCLEAN_HOME"]

    def snap(self, days_ago, usage, limit=15 * GB):
        self.conn.execute("INSERT INTO storage VALUES(?, ?, ?, ?, ?)",
                          (db.now_ms() - days_ago * DAY, limit, usage, 9 * GB, 300 * MB))

    def test_no_reading_yet(self):
        self.assertIsNone(storage.outlook(self.conn, self.a))

    def test_first_reading_uses_mail_growth(self):
        self.snap(0, 15 * GB - 90 * MB)
        o = storage.outlook(self.conn, self.a)
        self.assertEqual((o["free"], o["rate"], o["measured_all"]), (90 * MB, 50 * MB, False))
        self.assertAlmostEqual(o["runway_months"], 1.8)
        self.assertEqual(o["targets"], [(6, 210 * MB), (12, 510 * MB), (24, 1110 * MB)])
        self.assertEqual(o["other"], 15 * GB - 90 * MB - 9 * GB - 1250 * MB)
        self.assertEqual(o["easy_total"], (132 + 127 + 172 + 26 + 300) * MB)
        self.assertEqual(storage.fmt_runway(o["runway_months"]), "about 2 months")
        why = notify.reasons(self.a, config.DEFAULTS, o)
        self.assertEqual(len(why), 1)
        self.assertIn("90 MB of Google storage left", why[0])
        page = report.render({**_page_stub(), **self.a}, config.DEFAULTS, outlook=o)
        self.assertIn('<div class="hero-num">90 MB</div>', page)
        self.assertIn('<div class="hero-num">about 2 months</div>', page)
        self.assertIn("must come from Drive or Photos", page)

    def test_measured_growth_takes_over_after_two_weeks(self):
        self.snap(30.44, 14 * GB)
        self.snap(3, 14 * GB + 290 * MB)   # too recent to count as a baseline
        self.snap(0, 14 * GB + 300 * MB)
        o = storage.outlook(self.conn, self.a)
        self.assertTrue(o["measured_all"])
        self.assertAlmostEqual(o["rate"], 300 * MB, delta=MB)

    def test_usage_drop_after_cleanup_falls_back_and_no_limit_is_handled(self):
        self.snap(30, 14 * GB)
        self.snap(0, 13 * GB, limit=None)
        o = storage.outlook(self.conn, self.a)
        self.assertEqual((o["measured_all"], o["free"], o["targets"], o["runway_months"]), (False, None, [], None))
        self.assertEqual(notify.reasons(self.a, config.DEFAULTS, o), [])


def _page_stub():
    return {"now_ms": db.now_ms(), "email": "me@x.com", "live_bytes": 1, "live_n": 0, "unread_share": 0,
            "unread_signal": True, "attachment_bytes": 0, "plans": [], "held_back": [], "senders": {},
            "top_senders": [], "by_year": [], "monthly": [], "by_category": [], "by_size": [], "largest": []}


if __name__ == "__main__":
    unittest.main()
