import time
import unittest

from mailclean import analyze, config
from mailclean.scan import parse_message

NOW = int(time.time() * 1000)
DAY = analyze.DAY_MS
_n = [0]


def msg(addr="a@x.com", subject="hi", age=400, size=50_000, **kw):
    _n[0] += 1
    row = {"id": f"m{_n[0]}", "thread_id": f"t{_n[0]}", "internal_date": NOW - age * DAY, "size": size,
           "from_addr": addr, "from_name": "", "from_domain": addr.split("@")[1], "to_addrs": "",
           "subject": subject, "list_id": "", "unsub": "", "labels": "", "category": "primary", "unread": 0,
           "starred": 0, "important": 0, "in_inbox": 1, "sent": 0, "trash": 0, "spam": 0, "user_labels": 0,
           "has_attachment": 0}
    row.update(kw)
    return row


def run(rows, **overrides):
    a = analyze.analyze(rows, {**config.DEFAULTS, **overrides}, now_ms=NOW, my_email="me@x.com")
    return a, {p.key: {m["id"] for m in p.messages} for p in a["plans"]}


BULK = {"unsub": "<https://x.com/u>, <mailto:u@x.com>"}
READ_MAIL = [msg("pal@y.com", age=50 + i) for i in range(10)]  # mail you did open, so "unread" is a signal


class AnalyzeTest(unittest.TestCase):
    def test_ignored_sender_is_suggested_but_recent_mail_is_kept(self):
        rows = [msg("news@shop.com", age=100 + i, unread=1, **BULK) for i in range(6)]
        recent = msg("news@shop.com", age=3, unread=1, **BULK)
        a, plans = run(rows + [recent] + READ_MAIL)
        self.assertEqual(plans["ignored-senders"], {r["id"] for r in rows})
        self.assertEqual(a["senders"]["news@shop.com"].unsub, "https://x.com/u")

    def test_newsletter_you_read_is_not_ignored(self):
        rows = [msg("news@good.com", age=40 + i, unread=0, **BULK) for i in range(10)]
        _, plans = run(rows)
        self.assertFalse(plans["ignored-senders"])

    def test_starred_replied_labeled_and_records_are_protected(self):
        base = dict(category="promotions", age=400, **BULK)
        plain = msg("p@shop.com", **base)
        starred = msg("p@shop.com", starred=1, **base)
        labeled = msg("p@shop.com", user_labels=1, **base)
        record = msg("p@shop.com", subject="Your receipt #123", **base)
        replied = msg("p@shop.com", thread_id="T", **base)
        mine = msg("me@x.com", thread_id="T", sent=1, to_addrs="other@y.com")
        a, plans = run([plain, starred, labeled, record, replied, mine])
        self.assertEqual(plans["old-promotions"], {plain["id"]})
        self.assertEqual(sum(n for _, _, n in a["held_back"]), 4)

    def test_people_you_write_to_are_never_bulk_deleted(self):
        friend = [msg("amy@y.com", subject="Reminder: lunch", age=900, category="updates")]
        mine = msg("me@x.com", sent=1, to_addrs="amy@y.com")
        _, plans = run(friend + [mine])
        self.assertFalse(any(plans[k] for k in ("stale-notifications", "unread-updates")))

    def test_stale_notifications_and_dormant_lists(self):
        code = msg("no-reply@svc.com", subject="Your verification code", age=500, category="updates")
        fresh = msg("no-reply@svc.com", subject="Your verification code", age=60, category="updates")
        dormant = [msg("list@old.com", age=1000 + i, **BULK) for i in range(3)]
        _, plans = run([code, fresh] + dormant)
        self.assertEqual(plans["stale-notifications"], {code["id"]})
        self.assertEqual(plans["dormant-senders"], {r["id"] for r in dormant})

    def test_regular_sender_you_read_keeps_a_year_and_older_mail_goes_to_review(self):
        weekly = [msg("post@daily.org", age=20 + 30 * i, size=1_000_000) for i in range(24)]
        rare = [msg("once@daily.org", age=500, size=1_000_000)]
        a, plans = run(weekly + rare)
        old = {r["id"] for r in weekly if r["internal_date"] < NOW - 365 * DAY}
        self.assertTrue(old)
        self.assertEqual(plans["regular-senders"], old)
        self.assertEqual(a["reclaimable"], 0)  # review tier only, never counted as safe

    def test_retention_rule_applies_to_a_contact_and_replaces_other_rules(self):
        pal = [msg("pal@y.com", age=100 + 100 * i, size=400_000) for i in range(4)]
        mine = msg("me@x.com", sent=1, to_addrs="pal@y.com")
        _, plans = run(pal + [mine])
        self.assertFalse(plans["regular-senders"])
        _, plans = run(pal + [mine], retention_senders={"pal@y.com": 250})
        self.assertEqual(plans["regular-senders"], {pal[2]["id"], pal[3]["id"]})

    def test_large_old_and_duplicates_are_review_only_and_never_double_counted(self):
        big = msg("amy@y.com", size=9_000_000, age=900)
        read_newsletter = msg("news@good.com", age=500, **BULK)
        newer_newsletter = msg("news@good.com", age=200, **BULK)
        big_recent = msg("amy@y.com", size=9_000_000, age=100)
        big_starred = msg("amy@y.com", size=9_000_000, age=900, starred=1)
        dups = [msg("r@v.com", subject="export", size=2_000_000, age=200 + i) for i in range(3)]
        a, plans = run([big, big_recent, big_starred, read_newsletter, newer_newsletter] + dups)
        self.assertEqual(plans["old-bulk"], {read_newsletter["id"]})
        self.assertEqual(plans["large-old"], {big["id"]})
        self.assertEqual(plans["duplicates"], {dups[1]["id"], dups[2]["id"]})  # newest copy kept
        self.assertEqual(a["reclaimable"], read_newsletter["size"])
        ids = [m["id"] for p in a["plans"] for m in p.messages]
        self.assertEqual(len(ids), len(set(ids)))

    def test_mostly_unread_mailbox_tightens_the_ignored_rule(self):
        a_rows = [msg("a@l.com", age=100 + i, unread=int(i > 0), **BULK) for i in range(20)]  # opened 1 of 20
        b_rows = [msg("b@l.com", age=100 + i, unread=1, **BULK) for i in range(20)]
        person = [msg("amy@y.com", age=100 + i) for i in range(6)]
        _, plans = run(a_rows + b_rows + person)  # you open 15% overall, so the bar drops below 5%
        self.assertEqual(plans["ignored-senders"], {r["id"] for r in b_rows})
        a, plans = run(a_rows + b_rows)  # you open almost nothing: the signal is switched off
        self.assertFalse(plans["ignored-senders"] or a["unread_signal"])

    def test_trash_and_spam_are_excluded_and_never_touch_list_wins(self):
        rows = [msg("news@shop.com", age=100 + i, unread=1, **BULK) for i in range(6)]
        binned = msg("news@shop.com", age=100, unread=1, trash=1, **BULK)
        a, plans = run(rows + [binned] + READ_MAIL)
        self.assertEqual(plans["ignored-senders"], {r["id"] for r in rows})
        a, plans = run(rows + [binned] + READ_MAIL, never_touch_senders=["@shop.com"])
        self.assertFalse(plans["ignored-senders"])
        self.assertEqual(a["trash"], (50_000, 1))


class ParseTest(unittest.TestCase):
    def test_parse_gmail_message(self):
        row = parse_message({
            "id": "1", "threadId": "t", "internalDate": "1700000000000", "sizeEstimate": 1234,
            "labelIds": ["UNREAD", "CATEGORY_PROMOTIONS", "Label_7", "INBOX"],
            "payload": {"headers": [
                {"name": "From", "value": "=?UTF-8?B?Q2Fmw6k=?= <News@Shop.COM>"},
                {"name": "Subject", "value": "=?UTF-8?Q?50%_off_caf=C3=A9?="},
                {"name": "List-Unsubscribe", "value": "<https://shop.com/u>"}]}})
        self.assertEqual((row["from_addr"], row["from_name"], row["from_domain"]), ("news@shop.com", "Café", "shop.com"))
        self.assertEqual(row["subject"], "50% off café")
        self.assertEqual((row["category"], row["unread"], row["user_labels"], row["sent"]), ("promotions", 1, 1, 0))


if __name__ == "__main__":
    unittest.main()
