"""The borrowed-client sign-in: callback handling, state check, busy port. No network."""
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock
from urllib.parse import parse_qs, urlparse

from mailclean import auth


def free_port():
    with socket.socket() as s:
        s.bind(("localhost", 0))
        return s.getsockname()[1]


class BorrowedClientTest(unittest.TestCase):
    def env(self, port):
        f = tempfile.NamedTemporaryFile("w", suffix=".env", delete=False)
        f.write(f'# c\nGOOGLE_CLIENT_ID="cid"\nGOOGLE_CLIENT_SECRET=sec\nNEXTAUTH_URL="http://localhost:{port}"\n')
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_callback_is_accepted_only_with_matching_state(self):
        port, seen = free_port(), {}

        def browser(url):
            q = parse_qs(urlparse(url).query)
            seen.update(redirect=q["redirect_uri"][0], scope=q["scope"][0], client=q["client_id"][0])
            base = f"http://localhost:{port}/api/auth/callback/google"

            def visit():
                time.sleep(0.2)
                try:
                    urllib.request.urlopen(base + "?state=forged&code=evil")
                except urllib.error.HTTPError as err:
                    seen["forged"] = err.code
                urllib.request.urlopen(base + f"?state={q['state'][0]}&code=good")

            threading.Thread(target=visit).start()

        with mock.patch("webbrowser.open", browser), \
                mock.patch("google_auth_oauthlib.flow.Flow.fetch_token") as fetch, \
                mock.patch("google_auth_oauthlib.flow.Flow.credentials", new_callable=mock.PropertyMock), \
                mock.patch("builtins.print"):
            auth._borrowed_client_flow(self.env(port), auth.READONLY)
        fetch.assert_called_once_with(code="good")
        self.assertEqual(seen, {"redirect": f"http://localhost:{port}/api/auth/callback/google",
                                "scope": " ".join(auth.READONLY), "client": "cid", "forged": 404})

    def test_busy_port_explains_itself(self):
        with socket.socket() as s:
            s.bind(("localhost", 0))
            s.listen()
            with self.assertRaises(SystemExit) as ctx:
                auth._borrowed_client_flow(self.env(s.getsockname()[1]), auth.READONLY)
        self.assertIn("is in use", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
