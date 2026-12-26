"""Scan logic against a fake Gmail client (diffing, change refresh, attachments, resume)."""
import os
import tempfile
import unittest

from mailclean import config, db, scan


class Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self, num_retries=0):
        return self.fn()


class FakeGmail:
    """Just enough of googleapiclient's surface for scan.run."""

    def __init__(self):
        self.mail, self.log, self.gets = {}, [], 0

    def put(self, mid, labels=("INBOX",), size=1000, attach=False):
        self.mail[mid] = {"id": mid, "threadId": mid, "internalDate": "1700000000000", "sizeEstimate": size,
                          "labelIds": list(labels), "attach": attach,
                          "payload": {"headers": [{"name": "From", "value": "A <a@x.com>"}]}}
        self.log.append(mid)

    def users(self):
        return self

    messages = history = labels = users

    def getProfile(self, userId):
        return Req(lambda: {"emailAddress": "me@x.com", "messagesTotal": len(self.mail), "historyId": len(self.log)})

    def list(self, userId, **kw):
        if "startHistoryId" in kw:
            start = int(kw["startHistoryId"])
            return Req(lambda: {"history": [{"messages": [{"id": m}]} for m in self.log[start:]]})
        if "maxResults" not in kw:
            return Req(lambda: {"labels": [{"id": "INBOX", "name": "INBOX", "type": "system"}]})
        ids = [m for m, v in self.mail.items() if not kw.get("q") or v["attach"]]
        return Req(lambda: {"messages": [{"id": m} for m in ids]})

    def list_next(self, req, resp):
        return None

    def get(self, userId, id, **kw):
        return id

    def new_batch_http_request(self, callback):
        svc, queued = self, []

        class Batch:
            def add(self, request, request_id):
                queued.append(request_id)

            def execute(self):
                for mid in queued:
                    svc.gets += 1
                    callback(mid, svc.mail[mid], None)

        return Batch()


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["MAILCLEAN_HOME"] = self.tmp.name
        self.conn = db.connect()
        self.cfg = {**config.DEFAULTS, "batch_interval_s": 0, "batch_size": 2}

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()
        del os.environ["MAILCLEAN_HOME"]

    def state(self):
        return {r["id"]: (r["unread"], r["trash"], r["has_attachment"])
                for r in self.conn.execute("SELECT * FROM messages")}

    def test_incremental_scan(self):
        g = FakeGmail()
        for i in range(5):
            g.put(f"m{i}", labels=("INBOX", "UNREAD"), attach=(i == 0))
        first = scan.run(g, self.conn, self.cfg, quiet=True)
        self.assertEqual((first["added"], g.gets), (5, 5))
        self.assertEqual(self.state()["m0"], (1, 0, 1))

        # Since then: one new message, one read, one trashed, one permanently deleted.
        g.put("m5")
        g.put("m1", labels=("INBOX",))
        g.put("m2", labels=("TRASH",))
        del g.mail["m3"]
        g.gets = 0
        second = scan.run(g, self.conn, self.cfg, quiet=True)
        self.assertEqual((second["added"], second["refreshed"], second["removed"]), (1, 2, 1))
        self.assertEqual(g.gets, 3)  # only what changed was fetched
        s = self.state()
        self.assertEqual((s["m1"], s["m2"], s["m0"]), ((0, 0, 0), (0, 1, 0), (1, 0, 1)))
        self.assertNotIn("m3", s)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM scans").fetchone()[0], 2)

        g.gets = 0
        scan.run(g, self.conn, self.cfg, quiet=True)
        self.assertEqual(g.gets, 0)  # nothing changed, nothing fetched


if __name__ == "__main__":
    unittest.main()
