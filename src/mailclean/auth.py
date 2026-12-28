"""Google OAuth. Scanning uses a read-only token; trashing needs a separate, wider one."""
import os

from . import config

GMAIL_READ = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_MODIFY = "https://www.googleapis.com/auth/gmail.modify"
DRIVE_META = "https://www.googleapis.com/auth/drive.metadata.readonly"  # storage quota + file sizes, no contents
READONLY = [GMAIL_READ, DRIVE_META]
MODIFY = [GMAIL_MODIFY, DRIVE_META]


class AuthNeeded(Exception):
    pass


def _token_path(write: bool):
    return config.home() / ("token.modify.json" if write else "token.readonly.json")


def _load(path, need_write, need_drive):
    """A saved token, if it exists, covers what is needed, and is (or can be made) valid."""
    import json

    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not path.exists():
        return None
    granted = set(json.loads(path.read_text()).get("scopes") or [])
    if need_write and GMAIL_MODIFY not in granted:
        return None
    if need_drive and DRIVE_META not in granted:
        return None
    creds = Credentials.from_authorized_user_file(str(path))
    if creds.valid:
        return creds
    if creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            return None
        _save(path, creds)
        return creds
    return None


def _save(path, creds):
    with config.write_private(path) as f:
        f.write(creds.to_json())


def _read_env(path) -> dict:
    values = {}
    from pathlib import Path

    for line in Path(path).read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            values[key.strip()] = value.strip().strip("\"'")
    return values


def _borrowed_client_flow(env_file, scopes, open_browser=True):
    """Sign in with another local app's "Web application" OAuth client.

    Google only redirects to the URI registered for that client (NextAuth's callback), so we
    listen on that exact address for a moment. The other app must not be running meanwhile.
    """
    import http.server
    import secrets
    import time
    import webbrowser
    from urllib.parse import parse_qs, urlparse

    from google_auth_oauthlib.flow import Flow

    env = _read_env(env_file)
    missing = [k for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET") if not env.get(k)]
    if missing:
        raise SystemExit(f"{env_file} has no {' / '.join(missing)}")
    redirect = env.get("NEXTAUTH_URL", "http://localhost:3000").rstrip("/") + "/api/auth/callback/google"
    target = urlparse(redirect)
    if target.scheme != "http" or target.hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit(f"Can only borrow a client whose callback is on localhost, not {redirect}")
    port = target.port or 80

    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"  # Google may add openid/email to the granted list
    flow = Flow.from_client_config(
        {"web": {"client_id": env["GOOGLE_CLIENT_ID"], "client_secret": env["GOOGLE_CLIENT_SECRET"],
                 "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                 "token_uri": "https://oauth2.googleapis.com/token"}},
        scopes=scopes, redirect_uri=redirect)
    state = secrets.token_urlsafe(24)
    url, _ = flow.authorization_url(access_type="offline", prompt="select_account consent", state=state)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            ok = parsed.path == target.path and query.get("state") == [state]
            if ok:
                result.update(code=query.get("code", [None])[0], error=query.get("error", [None])[0])
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"mailclean is authorized. You can close this tab." if ok and result.get("code")
                             else b"Not the response mailclean was waiting for.")

        def log_message(self, *args):
            pass

    import socket

    busy = False
    for host in ("127.0.0.1", "::1"):  # another app may hold the port on only one of the two
        try:
            socket.create_connection((host, port), timeout=1).close()
            busy = True
        except OSError:
            pass
    try:
        if busy:
            raise OSError("port in use")
        server = http.server.HTTPServer(("localhost", port), Handler)
    except OSError:
        raise SystemExit(
            f"Port {port} is in use, and Google will only send the sign-in back to {redirect}.\n"
            f"Stop whatever is serving port {port} for a minute, run this again, then restart it.")
    try:
        server.timeout = 1
        print(f"Open this link in the browser (profile) signed in to the account you want:\n  {url}\n", flush=True)
        if open_browser:
            webbrowser.open(url)
        deadline = time.time() + 300
        while not result and time.time() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not result.get("code"):
        raise SystemExit("Sign-in was not completed: " + (result.get("error") or "timed out after 5 minutes"))
    flow.fetch_token(code=result["code"])
    return flow.credentials


def authorize(write: bool = False, open_browser: bool = True):
    """Run the browser sign-in (always asks again) and save the token."""
    cred_file = config.credentials_path()
    env_file = config.load().get("oauth_env_file")
    if not cred_file.exists() and not env_file:
        raise SystemExit(
            f"Missing OAuth client file: {cred_file}\n"
            "Create a Desktop OAuth client in Google Cloud and save its JSON there, or set "
            "oauth_env_file in config.json. See README.md."
        )
    scopes = MODIFY if write else READONLY
    what = "move mail to Trash" if write else "read mail metadata"
    print(f"Asking Google to let mailclean {what} and read your Google storage usage...", flush=True)
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"  # you may untick a permission; that is handled later
    if cred_file.exists():
        from google_auth_oauthlib.flow import InstalledAppFlow

        creds = InstalledAppFlow.from_client_secrets_file(str(cred_file), scopes).run_local_server(port=0, open_browser=open_browser)
    else:
        creds = _borrowed_client_flow(env_file, scopes, open_browser)
    _save(_token_path(write), creds)
    return creds


def get_service(write: bool = False, interactive: bool = True, api: str = "gmail"):
    """Build a Google API client. write=True needs gmail.modify; api="drive" needs the Drive scope."""
    from googleapiclient.discovery import build

    need_drive = api == "drive"
    creds = None
    for is_write in ([True] if write else [False, True]):
        creds = _load(_token_path(is_write), write, need_drive)
        if creds:
            break
    if not creds:
        if not interactive:
            raise AuthNeeded("Google authorization is missing, expired, or lacks a permission. Run: ./mailclean auth")
        creds = authorize(write)
        if need_drive and DRIVE_META not in (creds.scopes or []):
            raise AuthNeeded("Drive storage access was not granted.")
    return build(api, "v1" if api == "gmail" else "v3", credentials=creds, cache_discovery=False)
