"""Move suggested mail to Trash, and bring it back. Nothing here deletes permanently."""
from . import db


def _chunks(items, n):
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _each(svc, ids, method, body=None):
    """Fallback: per-message trash/untrash/modify in batches of 50."""
    done = []

    def callback(request_id, response, exception):
        if exception is None:
            done.append(request_id)

    for chunk in _chunks(ids, 50):
        batch = svc.new_batch_http_request(callback=callback)
        for mid in chunk:
            kw = {"userId": "me", "id": mid}
            if body is not None:
                kw["body"] = body
            batch.add(getattr(svc.users().messages(), method)(**kw), request_id=mid)
        batch.execute()
    return done


def _relabel(svc, ids, body, fallback, fallback_body=None, on_chunk=None):
    from googleapiclient.errors import HttpError

    done = []
    for chunk in _chunks(ids, 1000):
        try:
            svc.users().messages().batchModify(userId="me", body={"ids": chunk, **body}).execute(num_retries=5)
            chunk_done = list(chunk)
        except HttpError as err:
            if err.resp.status != 400:
                raise
            chunk_done = _each(svc, chunk, fallback, fallback_body)
        if chunk_done:
            done.extend(chunk_done)
            if on_chunk:
                on_chunk(chunk_done)
    return done


def _ensure_columns(conn):
    """Older databases lack was_inbox (whether a trashed message sat in the Inbox, so undo can put it back)."""
    if "was_inbox" not in {r[1] for r in conn.execute("PRAGMA table_info(actions)")}:
        conn.execute("ALTER TABLE actions ADD COLUMN was_inbox INTEGER DEFAULT 0")
        conn.commit()


def trash(svc, conn, messages, plan_key) -> tuple[int, int]:
    """messages: rows with id and size. Returns (run_id, count trashed)."""
    _ensure_columns(conn)
    run_id = db.now_ms()
    inbox = {r[0] for ids in _chunks([m["id"] for m in messages], 500) for r in conn.execute(
        f"SELECT id FROM messages WHERE in_inbox=1 AND id IN ({','.join('?' * len(ids))})", ids)}
    sizes = {m["id"]: m["size"] for m in messages}

    def record(chunk_done):
        conn.executemany(
            "INSERT INTO actions(run_id, ts, plan, message_id, size, was_inbox) VALUES(?, ?, ?, ?, ?, ?)",
            [(run_id, run_id, plan_key, mid, sizes[mid], int(mid in inbox)) for mid in chunk_done],
        )
        conn.executemany("UPDATE messages SET trash=1, in_inbox=0 WHERE id=?", [(mid,) for mid in chunk_done])
        conn.commit()

    done = _relabel(svc, list(sizes), {"addLabelIds": ["TRASH"], "removeLabelIds": ["INBOX"]}, "trash",
                    on_chunk=record)
    return run_id, len(done)


def runs(conn):
    return conn.execute(
        "SELECT run_id, plan, COUNT(*) AS n, SUM(size) AS bytes, MIN(undone) AS undone "
        "FROM actions GROUP BY run_id ORDER BY run_id DESC").fetchall()


def undo(svc, conn, run_id) -> int:
    _ensure_columns(conn)
    rows = conn.execute("SELECT message_id, was_inbox FROM actions WHERE run_id=? AND undone=0", (run_id,)).fetchall()
    ids = [r[0] for r in rows]

    def record_untrash(chunk_done):
        conn.executemany("UPDATE actions SET undone=1 WHERE run_id=? AND message_id=?",
                         [(run_id, m) for m in chunk_done])
        conn.executemany("UPDATE messages SET trash=0 WHERE id=?", [(m,) for m in chunk_done])
        conn.commit()

    done = _relabel(svc, ids, {"removeLabelIds": ["TRASH"]}, "untrash", on_chunk=record_untrash)
    back = sorted({r[0] for r in rows if r[1]} & set(done))  # these sat in the Inbox before
    if back:
        def record_inbox(chunk_done):
            conn.executemany("UPDATE messages SET in_inbox=1 WHERE id=?", [(m,) for m in chunk_done])
            conn.commit()

        _relabel(svc, back, {"addLabelIds": ["INBOX"]}, "modify",
                 fallback_body={"addLabelIds": ["INBOX"]}, on_chunk=record_inbox)
    return len(done)
