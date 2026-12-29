"""The report as a local page with working Trash buttons.

Listens on 127.0.0.1 only. A one-time bootstrap URL sets an HttpOnly session cookie, every change also
needs the page's token, and requests with a foreign Host, Origin, or Sec-Fetch-Site are refused.
"""
import hmac
import json
import secrets
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from . import actions, auth, db, report, storage
from .analyze import analyze, fmt_bytes

MAX_SCAN_AGE_H = 48
MAX_BODY_BYTES = 65536
SOCKET_TIMEOUT_S = 10
SESSION_COOKIE = "mailclean_session"


class App:
    def __init__(self, conn, cfg, get_service=None):
        self.conn, self.cfg = conn, cfg
        self.token = secrets.token_urlsafe(24)
        self.session = secrets.token_urlsafe(24)
        self.bootstrap = secrets.token_urlsafe(24)
        self.get_service = get_service or (lambda: auth.get_service(write=True, interactive=False))
        self.analysis = None
        self.removed = {}  # run_id -> (plan key, messages), so an undo can put them back on the page

    def consume_bootstrap(self, candidate: str) -> bool:
        if not self.bootstrap or not isinstance(candidate, str):
            return False
        if not hmac.compare_digest(candidate, self.bootstrap):
            return False
        self.bootstrap = None
        return True

    def _analysis(self):
        if self.analysis is None:
            rows = db.all_messages(self.conn)
            self.analysis = analyze(rows, self.cfg, my_email=db.get_meta(self.conn, "email", ""))
        return self.analysis

    def page(self, csp_nonce=None) -> str:
        a = self._analysis()
        scans = self.conn.execute(
            "SELECT * FROM scans WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 12").fetchall()
        return report.render(a, self.cfg, scans, storage.outlook(self.conn, a),
                             live_token=self.token, csp_nonce=csp_nonce)

    def trash(self, body) -> dict:
        if db.get_meta(self.conn, "email") == "you@example.com":
            raise ValueError("This is the demo mailbox; there is nothing real to trash.")
        last = db.last_scan(self.conn)
        if not last or (db.now_ms() - last["finished_at"]) / 3.6e6 > MAX_SCAN_AGE_H:
            raise ValueError("The last scan is more than 48 hours old. Run ./mailclean scan, then reload this page.")
        plan = next((p for p in self._analysis()["plans"] if p.key == body.get("plan")), None)
        if plan is None:
            raise ValueError("Unknown group.")
        msgs = plan.messages
        scope = body.get("scope")
        if scope == "sender" or (scope is None and "sender" in body):
            sender = body.get("sender")
            if not isinstance(sender, str):
                raise ValueError("Invalid sender.")
            msgs = [m for m in msgs if m["from_addr"] == sender]
        elif scope == "message" or (scope is None and "id" in body):
            mid = body.get("id")
            if not isinstance(mid, str) or not mid:
                raise ValueError("Invalid message id.")
            msgs = [m for m in msgs if m["id"] == mid]
        elif scope not in (None, "all"):
            raise ValueError("Invalid scope.")
        if not msgs:
            raise ValueError("Nothing left to move here. Reload the page.")
        try:
            run_id, n = actions.trash(self.get_service(), self.conn, msgs, plan.key)
        except Exception:
            self.analysis = None
            raise
        gone = {r[0] for r in self.conn.execute("SELECT message_id FROM actions WHERE run_id=?", (run_id,))}
        moved = [m for m in msgs if m["id"] in gone]
        plan.messages = [m for m in plan.messages if m["id"] not in gone]
        size = sum(m["size"] for m in moved)
        plan.bytes -= size
        self.removed[run_id] = (plan.key, moved)
        return {"run_id": str(run_id), "n": n, "size": fmt_bytes(size)}

    def undo(self, body) -> dict:
        if db.get_meta(self.conn, "email") == "you@example.com":
            raise ValueError("This is the demo mailbox; there is nothing real to undo.")
        try:
            run_id = int(body.get("run_id") or 0)
        except (TypeError, ValueError):
            raise ValueError("Invalid run id.")
        if run_id <= 0:
            raise ValueError("Invalid run id.")
        try:
            n = actions.undo(self.get_service(), self.conn, run_id)
        except Exception:
            self.analysis = None
            raise
        key, moved = self.removed.pop(run_id, (None, []))
        plan = next((p for p in self._analysis()["plans"] if p.key == key), None)
        if plan:
            plan.messages = sorted(plan.messages + moved, key=lambda m: -m["size"])
            plan.bytes += sum(m["size"] for m in moved)
        return {"n": n}


def _has_session(headers, expected: str) -> bool:
    raw = headers.get("Cookie") or ""
    if not raw:
        return False
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except CookieError:
        return False
    morsel = jar.get(SESSION_COOKIE)
    return bool(morsel and hmac.compare_digest(morsel.value, expected))


def make_handler(app, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(SOCKET_TIMEOUT_S)
            super().setup()

        def log_message(self, *args):
            pass

        def _security_headers(self, csp_nonce=None):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if csp_nonce:
                csp = (f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{csp_nonce}'; "
                       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            else:
                csp = "default-src 'none'; frame-ancestors 'none'"
            self.send_header("Content-Security-Policy", csp)

        def _send(self, status, body, kind="application/json", csp_nonce=None, extra_headers=()):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._security_headers(csp_nonce=csp_nonce)
            for k, v in extra_headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host") not in hosts:
                return self._send(403, {"error": "Forbidden"})
            parsed = urlparse(self.path)
            if parsed.path != "/":
                return self._send(404, {"error": "Not found"})
            if parsed.query:
                auth_vals = parse_qs(parsed.query).get("auth")
                if auth_vals and app.consume_bootstrap(auth_vals[0]):
                    cookie = f"{SESSION_COOKIE}={app.session}; HttpOnly; SameSite=Strict; Path=/"
                    return self._send(303, "", "text/plain",
                                      extra_headers=[("Location", "/"), ("Set-Cookie", cookie)])
                if auth_vals and _has_session(self.headers, app.session):
                    return self._send(303, "", "text/plain", extra_headers=[("Location", "/")])
                return self._send(403, {"error": "Forbidden"})
            if not _has_session(self.headers, app.session):
                return self._send(403, {"error": "Forbidden"})
            nonce = secrets.token_urlsafe(16)
            self._send(200, app.page(csp_nonce=nonce), "text/html", csp_nonce=nonce)

        def do_POST(self):
            origin = self.headers.get("Origin")
            fetch_site = self.headers.get("Sec-Fetch-Site")
            token = self.headers.get("X-Mailclean-Token") or ""
            if (self.headers.get("Host") not in hosts
                    or (origin is not None and origin not in origins)
                    or (fetch_site is not None and fetch_site not in ("same-origin", "none"))
                    or not _has_session(self.headers, app.session)
                    or not hmac.compare_digest(token, app.token)):
                return self._send(403, {"error": "Forbidden. Reload the page."})
            action = {"/api/trash": app.trash, "/api/undo": app.undo}.get(self.path)
            if not action:
                return self._send(404, {"error": "Not found"})
            if self.headers.get("Transfer-Encoding") is not None:
                return self._send(400, {"error": "Transfer-Encoding is not supported."})
            raw_len = self.headers.get("Content-Length")
            try:
                length = int(raw_len) if raw_len is not None else 0
            except ValueError:
                return self._send(400, {"error": "Invalid Content-Length."})
            if length < 0:
                return self._send(400, {"error": "Invalid Content-Length."})
            if length > MAX_BODY_BYTES:
                return self._send(413, {"error": "Request body too large."})
            try:
                raw = self.rfile.read(length) if length else b"{}"
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("Invalid request body.")
                result = action(body)
            except auth.AuthNeeded:
                return self._send(403, {"error": "Permission to move mail to Trash is missing or expired. "
                                                 "Run: ./mailclean auth --write"})
            except ValueError as err:
                return self._send(400, {"error": str(err)})
            except Exception as err:  # e.g. Gmail refused or the network dropped
                return self._send(502, {"error": f"Gmail did not accept that ({err.__class__.__name__})."})
            self._send(200, result)

    return Handler


def serve(conn, cfg, port=0, on_ready=None):
    app = App(conn, cfg)
    server = HTTPServer(("127.0.0.1", port), lambda *a: None)
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(app, port)
    app._analysis()  # do the slow part before the browser opens
    url = f"http://127.0.0.1:{port}/?auth={app.bootstrap}"
    if on_ready:
        on_ready(url)
    try:
        server.serve_forever()
    finally:
        server.server_close()
