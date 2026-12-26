import os
import tempfile
import unittest

from mailclean import actions, db


class FakeSvc:
    """Records batchModify bodies; enough of the Gmail client for actions.py."""

    def __init__(self):
        self.calls = []

    def users(self):
        return self

    def messages(self):
        return self

    def batchModify(self, userId, body):
        self.calls.append(body)
        return self

    def execute(self, num_retries=0):
        return {}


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
