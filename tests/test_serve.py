import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer

from mailclean import config, db, serve
from test_actions import FakeSvc

DAY = 86_400_000


class ServeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["MAILCLEAN_HOME"] = self.tmp.name
        self.conn = db.connect()
        self.conn.close()
        import sqlite3
        self.conn = sqlite3.connect(os.path.join(self.tmp.name, "mail.db"), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        now = db.now_ms()
        for i in range(4):
            self.conn.execute(
                "INSERT INTO messages(id, thread_id, internal_date, size, from_addr, from_name, from_domain, to_addrs,"
                " subject, list_id, unsub, labels, category, unread, starred, important, in_inbox, sent, trash, spam,"
                " user_labels) VALUES(?, ?, ?, 1000, ?, '', 'shop.com', '', 'Sale', '', '', '', 'promotions',"
                " 0, 0, 0, 1, 0, 0, 0, 0)", (f"m{i}", f"t{i}", now - 400 * DAY, "a@shop.com" if i < 3 else "b@shop.com"))
        self.conn.execute("INSERT INTO scans(started_at, finished_at, messages, bytes, added, removed) "
                          "VALUES(?, ?, 4, 4000, 4, 0)", (now, now))
        self.conn.commit()
        self.svc = FakeSvc()
        self.app = serve.App(self.conn, dict(config.DEFAULTS), get_service=lambda: self.svc)
        self.server = HTTPServer(("127.0.0.1", 0), lambda *a: None)
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = serve.make_handler(self.app, self.port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.conn.close()
        self.tmp.cleanup()
        del os.environ["MAILCLEAN_HOME"]

    def post(self, path, body, token=None, host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", json.dumps(body).encode(),
                                     {"X-Mailclean-Token": self.app.token if token is None else token})
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as err:
            return err.code, json.load(err)

    def test_page_has_buttons_and_sender_trash_then_undo_round_trips(self):
        page = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/").read().decode()
        self.assertIn('data-sender="a@shop.com"', page)
        status, out = self.post("/api/trash", {"plan": "old-promotions", "sender": "a@shop.com"})
        self.assertEqual((status, out["n"]), (200, 3))
        self.assertEqual(sorted(self.svc.calls[-1]["ids"]), ["m0", "m1", "m2"])
        trashed = self.conn.execute("SELECT COUNT(*) FROM messages WHERE trash=1").fetchone()[0]
        self.assertEqual(trashed, 3)
        page = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/").read().decode()
        self.assertNotIn('data-sender="a@shop.com"', page)
        status, out = self.post("/api/undo", {"run_id": out["run_id"]})
        self.assertEqual((status, out["n"]), (200, 3))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messages WHERE trash=1").fetchone()[0], 0)

    def test_wrong_token_or_foreign_host_changes_nothing(self):
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions"}, token="nope")[0], 403)
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions"}, host="evil.example")[0], 403)
        self.assertEqual(self.svc.calls, [])

    def test_stale_scan_is_refused(self):
        self.conn.execute("UPDATE scans SET finished_at=?", (db.now_ms() - 3 * DAY,))
        self.conn.commit()
        status, out = self.post("/api/trash", {"plan": "old-promotions"})
        self.assertEqual(status, 400)
        self.assertIn("48 hours", out["error"])
