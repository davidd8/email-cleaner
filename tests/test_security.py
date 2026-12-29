"""Security regression tests: file permissions, CSV formula injection, terminal escaping, empty sender."""
import argparse
import contextlib
import csv
import io
import os
import stat
import tempfile
import unittest
from pathlib import Path

from mailclean import analyze, auth, cli, config, db, storage

DAY = 86_400_000


class _FakeCreds:
    def to_json(self):
        return '{"token": "secret"}'


class SecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["MAILCLEAN_HOME"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("MAILCLEAN_HOME", None)

    def _mode(self, path):
        return stat.S_IMODE(Path(path).stat().st_mode)

    def test_private_files_are_created_with_0600_mode_and_atomic_cleanup(self):
        with tempfile.TemporaryDirectory() as shared:
            os.chmod(shared, 0o755)
            tok = Path(shared) / "token.json"
            auth._save(tok, _FakeCreds())
            self.assertEqual(self._mode(tok), 0o600)

            # Aborted write leaves original intact and cleans up temp files.
            with self.assertRaises(RuntimeError):
                with config.write_private(tok) as f:
                    f.write("partial")
                    raise RuntimeError("boom")
            self.assertEqual(tok.read_text(), '{"token": "secret"}')
            self.assertEqual(list(Path(shared).iterdir()), [tok])

            conn = db.connect()
            self.assertEqual(self._mode(Path(self.tmp.name) / "mail.db"), 0o600)
            now = db.now_ms()
            conn.execute(
                "INSERT INTO messages(id, thread_id, internal_date, size, from_addr, from_name, from_domain, to_addrs,"
                " subject, list_id, unsub, labels, category, unread, starred, important, in_inbox, sent, trash, spam,"
                " user_labels) VALUES('m1', 't1', ?, 1000, 'a@shop.com', '', 'shop.com', '', 'Sale', '', '', '',"
                " 'promotions', 0, 0, 0, 1, 0, 0, 0, 0)", (now - 400 * DAY,))
            conn.commit()

            report_out = Path(shared) / "report.html"
            cli._write_report(conn, dict(config.DEFAULTS), cli._analysis(conn, dict(config.DEFAULTS)), report_out)
            self.assertEqual(self._mode(report_out), 0o600)
            conn.close()

    def test_csv_export_neutralizes_formula_injection_and_sets_0600(self):
        conn = db.connect()
        now = db.now_ms()
        cases = [
            ("m1", "=HYPERLINK(\"https://evil.example\")"),
            ("m2", "+1+1"),
            ("m3", "-2+3"),
            ("m4", "@SUM(1,2)"),
            ("m5", "\t=1+1"),
            ("m6", "  =1+1"),
            ("m7", "\n=1+1"),
            ("m8", "Normal subject"),
        ]
        for mid, subj in cases:
            conn.execute(
                "INSERT INTO messages(id, thread_id, internal_date, size, from_addr, from_name, from_domain, to_addrs,"
                " subject, list_id, unsub, labels, category, unread, starred, important, in_inbox, sent, trash, spam,"
                " user_labels) VALUES(?, ?, ?, 1000, '=bad@shop.com', '', 'shop.com', '', ?, '', '', '',"
                " 'promotions', 0, 0, 0, 1, 0, 0, 0, 0)", (mid, mid, now - 400 * DAY, subj))
        conn.commit()
        conn.close()

        with tempfile.TemporaryDirectory() as out_dir:
            os.chmod(out_dir, 0o755)
            csv_path = Path(out_dir) / "export.csv"
            args = argparse.Namespace(plan="old-promotions", sender=None, limit=None, csv=str(csv_path))
            with contextlib.redirect_stdout(io.StringIO()):
                cli.cmd_show(args, dict(config.DEFAULTS))
            self.assertEqual(self._mode(csv_path), 0o600)
            with open(csv_path, newline="", encoding="utf-8") as f:
                rows = {r["id"]: r for r in csv.DictReader(f)}
            for mid in ("m1", "m2", "m3", "m4", "m5", "m6", "m7"):
                self.assertTrue(rows[mid]["subject"].startswith("'"), f"{mid}: {rows[mid]['subject']!r}")
                self.assertTrue(rows[mid]["from"].startswith("'"))
            self.assertEqual(rows["m8"]["subject"], "Normal subject")

    def test_terminal_output_strips_escape_sequences(self):
        evil = "Hello\x1b[31mRED\x1b[0m\x1b]52;c;ZGF0YQ==\x07\rOverwrite\x9b2J"
        cleaned = analyze.safe_term(evil)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\r", cleaned)
        self.assertNotIn("\x9b", cleaned)
        self.assertIn("Hello", cleaned)

        conn = db.connect()
        now = db.now_ms()
        conn.execute(
            "INSERT INTO messages(id, thread_id, internal_date, size, from_addr, from_name, from_domain, to_addrs,"
            " subject, list_id, unsub, labels, category, unread, starred, important, in_inbox, sent, trash, spam,"
            " user_labels) VALUES('m1', 't1', ?, 1000, 'a@shop.com', '', 'shop.com', '', ?, '', '', '',"
            " 'promotions', 0, 0, 0, 1, 0, 0, 0, 0)", (now - 400 * DAY, evil))
        conn.execute("INSERT INTO scans(started_at, finished_at, messages, bytes, added, removed) "
                     "VALUES(?, ?, 1, 1000, 1, 0)", (now, now))
        conn.commit()
        conn.close()

        for fn, ns in [
            (cli.cmd_show, argparse.Namespace(plan="old-promotions", sender=None, limit=None, csv=None)),
            (cli.cmd_trash, argparse.Namespace(plan="old-promotions", sender=None, limit=None,
                                               dry_run=True, yes=False, stale_ok=False)),
        ]:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                fn(ns, dict(config.DEFAULTS))
            self.assertNotIn("\x1b", buf.getvalue())
            self.assertNotIn("\r", buf.getvalue())

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            storage.print_outlook({
                "limit": 1000, "usage": 500, "free": 500, "drive": 100, "drive_trash": 0,
                "gmail": 200, "other": 200, "rate": 10, "measured_all": False, "runway_months": 50,
                "targets": [], "sources": [], "files": [{"size": 100, "modified": "2025-01-01", "name": evil}],
            }, "me@x.com")
        self.assertNotIn("\x1b", buf.getvalue())
        self.assertNotIn("\r", buf.getvalue())

    def test_cli_select_empty_sender_filters_only_empty_sender(self):
        plan = analyze.Plan("old-promotions", dict(config.DEFAULTS))
        plan.add({"id": "m1", "from_addr": "", "from_domain": "", "size": 100})
        plan.add({"id": "m2", "from_addr": "a@shop.com", "from_domain": "shop.com", "size": 100})
        selected = cli._select(plan, argparse.Namespace(sender="", limit=None))
        self.assertEqual([m["id"] for m in selected], ["m1"])


if __name__ == "__main__":
    unittest.main()
