import os
import tempfile
import types
import unittest

from googleapiclient.errors import HttpError

from mailclean import actions, db


def _http_error(status):
    return HttpError(types.SimpleNamespace(status=status, reason="err"), b"err")


class FakeSvc:
    """Records batchModify and per-message fallback calls; enough of the Gmail client for actions.py."""

    def __init__(self, fail_on=None):
        self.calls = []
        self.per_msg = []
        self.fail_on = fail_on  # callable(call_index, body) -> status_code | None

    def users(self):
        return self

    def messages(self):
        return self

    def batchModify(self, userId, body):
        self._pending = body
        return self

    def execute(self, num_retries=0):
        idx = len(self.calls)
        body = self._pending
        self.calls.append(body)
        if self.fail_on:
            status = self.fail_on(idx, body)
            if status:
                raise _http_error(status)
        return {}

    def modify(self, userId, id, body=None):
        return ("modify", id, body)

    def trash(self, userId, id):
        return ("trash", id, None)

    def untrash(self, userId, id):
        return ("untrash", id, None)

    def new_batch_http_request(self, callback):
        svc, queued = self, []

        class Batch:
            def add(self, request, request_id):
                queued.append((request_id, request))

            def execute(self):
                for req_id, req in queued:
                    svc.per_msg.append(req)
                    callback(req_id, {}, None)

        return Batch()


class ActionsTest(unittest.TestCase):
    def test_undo_puts_inbox_mail_back_in_the_inbox(self):
        with tempfile.TemporaryDirectory() as home:
            os.environ["MAILCLEAN_HOME"] = home
            conn = db.connect()
            conn.execute("INSERT INTO messages(id, size, in_inbox, trash) VALUES('a', 10, 1, 0), ('b', 20, 0, 0)")
            svc = FakeSvc()
            run_id, n = actions.trash(svc, conn, [{"id": "a", "size": 10}, {"id": "b", "size": 20}], "old-bulk")
            self.assertEqual(n, 2)
            self.assertEqual(actions.undo(svc, conn, run_id), 2)
            self.assertEqual(svc.calls[-2], {"ids": ["a", "b"], "removeLabelIds": ["TRASH"]})
            self.assertEqual(svc.calls[-1], {"ids": ["a"], "addLabelIds": ["INBOX"]})
            state = dict((r[0], (r[1], r[2])) for r in conn.execute("SELECT id, trash, in_inbox FROM messages"))
            self.assertEqual(state, {"a": (0, 1), "b": (0, 0)})
            conn.close()
            del os.environ["MAILCLEAN_HOME"]

    def test_partial_batch_failure_records_completed_chunks_for_undo(self):
        with tempfile.TemporaryDirectory() as home:
            os.environ["MAILCLEAN_HOME"] = home
            conn = db.connect()
            msgs = [{"id": f"m{i}", "size": 10} for i in range(1200)]
            conn.executemany("INSERT INTO messages(id, size, in_inbox, trash) VALUES(?, 10, 1, 0)",
                             [(m["id"],) for m in msgs])
            conn.commit()
            # Chunk 0 (1000 msgs) succeeds; chunk 1 (200 msgs) fails with 500.
            svc = FakeSvc(fail_on=lambda idx, _body: 500 if idx == 1 else None)
            with self.assertRaises(HttpError):
                actions.trash(svc, conn, msgs, "old-bulk")
            recorded = conn.execute("SELECT COUNT(*) FROM actions").fetchone()[0]
            trashed = conn.execute("SELECT COUNT(*) FROM messages WHERE trash=1").fetchone()[0]
            self.assertEqual((recorded, trashed), (1000, 1000))
            # Recorded run can be undone completely.
            run_id = actions.runs(conn)[0]["run_id"]
            self.assertEqual(actions.undo(FakeSvc(), conn, run_id), 1000)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages WHERE trash=1").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages WHERE in_inbox=1").fetchone()[0], 1200)
            conn.close()
            del os.environ["MAILCLEAN_HOME"]

    def test_undo_inbox_restore_fallback_uses_modify_not_untrash(self):
        with tempfile.TemporaryDirectory() as home:
            os.environ["MAILCLEAN_HOME"] = home
            conn = db.connect()
            conn.execute("INSERT INTO messages(id, size, in_inbox, trash) VALUES('a', 10, 1, 0)")
            run_id, _ = actions.trash(FakeSvc(), conn, [{"id": "a", "size": 10}], "old-bulk")
            svc = FakeSvc(fail_on=lambda _idx, body: 400 if body.get("addLabelIds") == ["INBOX"] else None)
            self.assertEqual(actions.undo(svc, conn, run_id), 1)
            self.assertEqual(svc.per_msg, [("modify", "a", {"addLabelIds": ["INBOX"]})])
            in_inbox = conn.execute("SELECT in_inbox FROM messages WHERE id='a'").fetchone()[0]
            self.assertEqual(in_inbox, 1)
            conn.close()
            del os.environ["MAILCLEAN_HOME"]
