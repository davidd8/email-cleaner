import http.client
import json
import os
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer

from mailclean import config, db, serve
from test_actions import FakeSvc

DAY = 86_400_000


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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
        self.cookie = f"{serve.SESSION_COOKIE}={self.app.session}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.conn.close()
        self.tmp.cleanup()
        del os.environ["MAILCLEAN_HOME"]

    def get(self, path="/", cookie=..., host=None):
        headers = {}
        if cookie is ...:
            headers["Cookie"] = self.cookie
        elif cookie is not None:
            headers["Cookie"] = cookie
        if host:
            headers["Host"] = host
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers=headers)
        opener = urllib.request.build_opener(NoRedirect())
        try:
            with opener.open(req) as r:
                return r.status, dict(r.headers), r.read().decode()
        except urllib.error.HTTPError as err:
            body = err.read().decode()
            err.close()
            return err.code, dict(err.headers), body

    def post(self, path, body, token=None, host=None, cookie=..., origin=None, fetch_site=None):
        headers = {"X-Mailclean-Token": self.app.token if token is None else token}
        if cookie is ...:
            headers["Cookie"] = self.cookie
        elif cookie is not None:
            headers["Cookie"] = cookie
        if host:
            headers["Host"] = host
        if origin is not None:
            headers["Origin"] = origin
        if fetch_site is not None:
            headers["Sec-Fetch-Site"] = fetch_site
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data, headers)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as err:
            out = json.load(err)
            err.close()
            return err.code, out

    def test_page_has_buttons_security_headers_and_round_trips(self):
        status, headers, page = self.get("/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("frame-ancestors 'none'", csp)
        m = re.search(r"script-src 'nonce-([^']+)'", csp)
        self.assertIsNotNone(m)
        self.assertIn(f'<script nonce="{m.group(1)}">', page)
        self.assertIn('data-scope="sender" data-sender="a@shop.com"', page)

        status, out = self.post("/api/trash", {"plan": "old-promotions", "scope": "sender", "sender": "a@shop.com"},
                                origin=f"http://127.0.0.1:{self.port}", fetch_site="same-origin")
        self.assertEqual((status, out["n"]), (200, 3))
        self.assertEqual(sorted(self.svc.calls[-1]["ids"]), ["m0", "m1", "m2"])
        trashed = self.conn.execute("SELECT COUNT(*) FROM messages WHERE trash=1").fetchone()[0]
        self.assertEqual(trashed, 3)
        _, _, page = self.get("/")
        self.assertNotIn('data-sender="a@shop.com"', page)
        status, out = self.post("/api/undo", {"run_id": out["run_id"]})
        self.assertEqual((status, out["n"]), (200, 3))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messages WHERE trash=1").fetchone()[0], 0)

    def test_bootstrap_sets_cookie_once_and_unauthenticated_requests_are_refused(self):
        self.assertEqual(self.get("/", cookie=None)[0], 403)
        self.assertEqual(self.get("/?auth=wrong", cookie=None)[0], 403)
        bootstrap = self.app.bootstrap
        status, headers, _ = self.get(f"/?auth={bootstrap}", cookie=None)
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("Location"), "/")
        set_cookie = headers.get("Set-Cookie", "")
        self.assertIn(f"{serve.SESSION_COOKIE}={self.app.session}", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        # Reusing the burned bootstrap token without the session cookie is refused.
        self.assertEqual(self.get(f"/?auth={bootstrap}", cookie=None)[0], 403)
        # Re-clicking the link in the same browser (with session cookie) still redirects cleanly.
        self.assertEqual(self.get(f"/?auth={bootstrap}", cookie=self.cookie)[0], 303)
        # POST without session cookie is refused even with valid X-Mailclean-Token.
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions"}, cookie=None)[0], 403)

    def test_wrong_token_or_foreign_host_or_origin_changes_nothing(self):
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions"}, token="nope")[0], 403)
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions"}, host="evil.example")[0], 403)
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions"}, origin="https://evil.example")[0], 403)
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions"}, fetch_site="cross-site")[0], 403)
        self.assertEqual(self.svc.calls, [])

    def test_empty_sender_only_trashes_empty_sender_not_entire_plan(self):
        now = db.now_ms()
        self.conn.execute(
            "INSERT INTO messages(id, thread_id, internal_date, size, from_addr, from_name, from_domain, to_addrs,"
            " subject, list_id, unsub, labels, category, unread, starred, important, in_inbox, sent, trash, spam,"
            " user_labels) VALUES('m_empty', 't_empty', ?, 1000, '', '', '', '', 'Sale', '', '', '', 'promotions',"
            " 0, 0, 0, 1, 0, 0, 0, 0)", (now - 400 * DAY,))
        self.conn.commit()
        _, _, page = self.get("/")
        self.assertIn('data-scope="sender" data-sender=""', page)

        status, out = self.post("/api/trash", {"plan": "old-promotions", "scope": "sender", "sender": ""})
        self.assertEqual((status, out["n"]), (200, 1))
        self.assertEqual(self.svc.calls[-1]["ids"], ["m_empty"])
        # Other senders in the plan must remain untouched.
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messages WHERE trash=0").fetchone()[0], 4)
        # Empty sender without scope or empty id must never fall through to trashing the whole plan.
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions", "sender": ""})[0], 400)
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions", "id": ""})[0], 400)
        self.assertEqual(self.post("/api/trash", {"plan": "old-promotions", "scope": "invalid"})[0], 400)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messages WHERE trash=0").fetchone()[0], 4)

    def test_stale_scan_is_refused(self):
        self.conn.execute("UPDATE scans SET finished_at=?", (db.now_ms() - 3 * DAY,))
        self.conn.commit()
        status, out = self.post("/api/trash", {"plan": "old-promotions"})
        self.assertEqual(status, 400)
        self.assertIn("48 hours", out["error"])

    def test_malformed_requests_demo_undo_and_sanitized_errors(self):
        # Negative Content-Length rejected cleanly instead of unbounded read.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/api/trash")
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("Cookie", self.cookie)
        conn.putheader("X-Mailclean-Token", self.app.token)
        conn.putheader("Content-Length", "-1")
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 400)
        conn.close()

        # Oversized Content-Length rejected with 413.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/api/trash")
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("Cookie", self.cookie)
        conn.putheader("X-Mailclean-Token", self.app.token)
        conn.putheader("Content-Length", str(serve.MAX_BODY_BYTES + 1))
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 413)
        conn.close()

        # Transfer-Encoding rejected with 400.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/api/trash")
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("Cookie", self.cookie)
        conn.putheader("X-Mailclean-Token", self.app.token)
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 400)
        conn.close()

        # Non-dict JSON body rejected with 400.
        self.assertEqual(self.post("/api/trash", b"[]")[0], 400)
        # Invalid run_id rejected with 400 before calling Gmail.
        self.assertEqual(self.post("/api/undo", {"run_id": 0})[0], 400)
        self.assertEqual(self.post("/api/undo", {"run_id": "abc"})[0], 400)

        # Demo mailbox guard applies to undo as well as trash.
        db.set_meta(self.conn, "email", "you@example.com")
        self.conn.commit()
        status, out = self.post("/api/undo", {"run_id": 123})
        self.assertEqual(status, 400)
        self.assertIn("demo", out["error"].lower())

        # Backend exceptions do not leak internal details in 502 responses.
        db.set_meta(self.conn, "email", "me@example.com")
        self.conn.commit()

        def boom():
            raise RuntimeError("/secret/internal/path")

        self.app.get_service = boom
        status, out = self.post("/api/trash", {"plan": "old-promotions", "scope": "all"})
        self.assertEqual(status, 502)
        self.assertNotIn("/secret/internal/path", out["error"])

    def test_partial_trash_failure_invalidates_cached_analysis(self):
        # Prime cached analysis with a@shop.com (3 msgs) and b@shop.com (1 msg).
        _, _, page = self.get("/")
        self.assertIn('data-sender="a@shop.com"', page)
        self.assertIsNotNone(self.app.analysis)

        # Simulate a partial trash that committed a@shop.com to SQLite before raising.
        conn = self.conn
        orig_trash = serve.actions.trash

        def partial_trash(svc, c, msgs, plan_key):
            c.execute("UPDATE messages SET trash=1 WHERE from_addr='a@shop.com'")
            c.commit()
            raise RuntimeError("chunk 2 failed")

        serve.actions.trash = partial_trash
        try:
            status, _ = self.post("/api/trash", {"plan": "old-promotions", "scope": "all"})
            self.assertEqual(status, 502)
            self.assertIsNone(self.app.analysis)
        finally:
            serve.actions.trash = orig_trash

        _, _, page = self.get("/")
        self.assertNotIn('data-sender="a@shop.com"', page)
        self.assertIn('data-sender="b@shop.com"', page)
