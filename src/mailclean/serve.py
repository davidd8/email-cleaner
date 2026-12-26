"""The report as a local page with working Trash buttons.

Listens on 127.0.0.1 only. Every change needs the page's one-time token, and requests whose Host is not
this server are refused, so another website open in the browser cannot reach it.
"""
import hmac
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import actions, auth, db, report, storage
from .analyze import analyze, fmt_bytes

MAX_SCAN_AGE_H = 48


class App:
    def __init__(self, conn, cfg, get_service=None):
        self.conn, self.cfg = conn, cfg
        self.token = secrets.token_urlsafe(24)
        self.get_service = get_service or (lambda: auth.get_service(write=True, interactive=False))
        self.analysis = None
        self.removed = {}  # run_id -> (plan key, messages), so an undo can put them back on the page

    def _analysis(self):
        if self.analysis is None:
            rows = db.all_messages(self.conn)
            self.analysis = analyze(rows, self.cfg, my_email=db.get_meta(self.conn, "email", ""))
        return self.analysis

    def page(self) -> str:
        a = self._analysis()
        scans = self.conn.execute(
            "SELECT * FROM scans WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 12").fetchall()
        return report.render(a, self.cfg, scans, storage.outlook(self.conn, a), live_token=self.token)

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
        if body.get("sender"):
            msgs = [m for m in msgs if m["from_addr"] == body["sender"]]
        elif body.get("id"):
            msgs = [m for m in msgs if m["id"] == body["id"]]
        if not msgs:
            raise ValueError("Nothing left to move here. Reload the page.")
        run_id, n = actions.trash(self.get_service(), self.conn, msgs, plan.key)
        gone = {r[0] for r in self.conn.execute("SELECT message_id FROM actions WHERE run_id=?", (run_id,))}
        moved = [m for m in msgs if m["id"] in gone]
        plan.messages = [m for m in plan.messages if m["id"] not in gone]
        size = sum(m["size"] for m in moved)
        plan.bytes -= size
        self.removed[run_id] = (plan.key, moved)
        return {"run_id": str(run_id), "n": n, "size": fmt_bytes(size)}

    def undo(self, body) -> dict:
        run_id = int(body.get("run_id") or 0)
        n = actions.undo(self.get_service(), self.conn, run_id)
        key, moved = self.removed.pop(run_id, (None, []))
        plan = next((p for p in self._analysis()["plans"] if p.key == key), None)
        if plan:
            plan.messages = sorted(plan.messages + moved, key=lambda m: -m["size"])
            plan.bytes += sum(m["size"] for m in moved)
        return {"n": n}


def make_handler(app, port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, body, kind="application/json"):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get("Host") not in hosts:
                return self._send(403, {"error": "Forbidden"})
            if self.path != "/":
                return self._send(404, {"error": "Not found"})
            self._send(200, app.page(), "text/html")

        def do_POST(self):
            token = self.headers.get("X-Mailclean-Token") or ""
            if self.headers.get("Host") not in hosts or not hmac.compare_digest(token, app.token):
                return self._send(403, {"error": "Forbidden. Reload the page."})
            action = {"/api/trash": app.trash, "/api/undo": app.undo}.get(self.path)
            if not action:
                return self._send(404, {"error": "Not found"})
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536)) or b"{}")
                result = action(body)
            except auth.AuthNeeded:
                return self._send(403, {"error": "Permission to move mail to Trash is missing or expired. "
                                                 "Run: ./mailclean auth --write"})
            except ValueError as err:
                return self._send(400, {"error": str(err)})
            except Exception as err:  # e.g. Gmail refused or the network dropped
                return self._send(502, {"error": f"Gmail did not accept that: {str(err)[:200]}"})
            self._send(200, result)

    return Handler


def serve(conn, cfg, port=0, on_ready=None):
    app = App(conn, cfg)
    server = HTTPServer(("127.0.0.1", port), lambda *a: None)
    port = server.server_address[1]
    server.RequestHandlerClass = make_handler(app, port)
    app._analysis()  # do the slow part before the browser opens
    url = f"http://127.0.0.1:{port}/"
    if on_ready:
        on_ready(url)
    try:
        server.serve_forever()
    finally:
        server.server_close()
