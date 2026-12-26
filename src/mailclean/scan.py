"""Incremental Gmail metadata scan.

Every run lists all message ids (cheap), fetches metadata only for ids not seen
before, drops ids that no longer exist, and uses the Gmail history API to
refresh messages whose labels changed (read, starred, trashed...) since last time.
"""
import sys
import time
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr

from . import db

HEADERS = ["From", "To", "Cc", "Subject", "List-Id", "List-Unsubscribe"]
FIELDS = "id,threadId,labelIds,sizeEstimate,internalDate,payload/headers"
CATEGORIES = {
    "CATEGORY_PROMOTIONS": "promotions", "CATEGORY_SOCIAL": "social",
    "CATEGORY_UPDATES": "updates", "CATEGORY_FORUMS": "forums",
}
RETRYABLE = {403, 429, 500, 502, 503}


def _decode(value):
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def parse_message(msg: dict) -> dict:
    """Turn a Gmail API message (format=metadata) into a db row."""
    headers = {}
    for h in msg.get("payload", {}).get("headers", []):
        headers.setdefault(h["name"].lower(), h["value"])
    labels = msg.get("labelIds", [])
    name, addr = parseaddr(headers.get("from", ""))
    addr = addr.lower().strip()
    sent = "SENT" in labels
    to_addrs = ""
    if sent:
        pairs = getaddresses([headers.get("to", ""), headers.get("cc", "")])
        to_addrs = ",".join(sorted({a.lower() for _, a in pairs if "@" in a}))
    category = next((CATEGORIES[l] for l in labels if l in CATEGORIES), "primary")
    return {
        "id": msg["id"],
        "thread_id": msg.get("threadId"),
        "internal_date": int(msg.get("internalDate", 0)),
        "size": int(msg.get("sizeEstimate", 0)),
        "from_addr": addr,
        "from_name": _decode(name)[:200],
        "from_domain": addr.rsplit("@", 1)[-1] if "@" in addr else "",
        "to_addrs": to_addrs,
        "subject": _decode(headers.get("subject", ""))[:500],
        "list_id": headers.get("list-id", "")[:300],
        "unsub": headers.get("list-unsubscribe", "")[:1000],
        "labels": ",".join(labels),
        "category": category,
        "unread": int("UNREAD" in labels),
        "starred": int("STARRED" in labels),
        "important": int("IMPORTANT" in labels),
        "in_inbox": int("INBOX" in labels),
        "sent": int(sent),
        "trash": int("TRASH" in labels),
        "spam": int("SPAM" in labels),
        "user_labels": sum(1 for l in labels if l.startswith("Label_")),
    }


def list_ids(svc, query=None, progress=None) -> set:
    ids = set()
    api = svc.users().messages()
    req = api.list(userId="me", maxResults=500, includeSpamTrash=True, q=query,
                   fields="messages/id,nextPageToken")
    while req is not None:
        resp = req.execute(num_retries=6)
        ids.update(m["id"] for m in resp.get("messages", []))
        if progress:
            progress(len(ids))
        req = api.list_next(req, resp)
    return ids


def changed_since(svc, history_id) -> set | None:
    """Ids touched since history_id, or None if Gmail no longer has that history."""
    from googleapiclient.errors import HttpError

    ids = set()
    api = svc.users().history()
    req = api.list(userId="me", startHistoryId=history_id, maxResults=500,
                   fields="history/messages/id,nextPageToken")
    try:
        while req is not None:
            resp = req.execute(num_retries=6)
            for h in resp.get("history", []):
                ids.update(m["id"] for m in h.get("messages", []))
            req = api.list_next(req, resp)
    except HttpError as e:
        if e.resp.status == 404:
            return None
        raise
    return ids


def fetch(svc, ids, cfg, on_rows, say) -> tuple[int, int]:
    """Fetch metadata for ids in throttled batches. Returns (fetched, failed)."""
    from googleapiclient.errors import HttpError

    todo = list(ids)
    total, done, failed, attempts = len(todo), 0, 0, {}
    size, interval = cfg["batch_size"], cfg["batch_interval_s"]
    started = time.time()
    backoff = 0.0
    while todo:
        chunk, todo = todo[:size], todo[size:]
        rows, retry = [], []

        def callback(request_id, response, exception):
            nonlocal failed
            if exception is None:
                rows.append(parse_message(response))
            elif isinstance(exception, HttpError) and exception.resp.status == 404:
                pass  # deleted between listing and fetching
            elif isinstance(exception, HttpError) and exception.resp.status in RETRYABLE \
                    and attempts.get(request_id, 0) < 6:
                attempts[request_id] = attempts.get(request_id, 0) + 1
                retry.append(request_id)
            else:
                failed += 1

        t0 = time.time()
        batch = svc.new_batch_http_request(callback=callback)
        for mid in chunk:
            batch.add(svc.users().messages().get(userId="me", id=mid, format="metadata",
                                                 metadataHeaders=HEADERS, fields=FIELDS),
                      request_id=mid)
        try:
            batch.execute()
        except (HttpError, OSError) as e:  # whole batch failed: retry it all, a few times
            for mid in chunk:
                attempts[mid] = attempts.get(mid, 0) + 1
                if attempts[mid] <= 6:
                    retry.append(mid)
                else:
                    failed += 1
            rows = []
            say(f"\n  batch error ({e.__class__.__name__}), backing off")
        on_rows(rows)
        done += len(chunk) - len(retry)
        if retry:
            todo.extend(retry)
        # A few throttled items are normal and just go round again; only slow down
        # when most of a batch is being refused.
        if len(retry) * 2 > len(chunk):
            backoff = min(60.0, max(2.0, backoff * 2))
        else:
            backoff = 0.0
        rate = done / max(time.time() - started, 0.001)
        eta = (len(todo) / rate) if rate > 0 else 0
        say(f"\r  fetched {done:,}/{total:,}  ({rate:.0f}/s, ~{eta / 60:.0f} min left)   ", end="")
        time.sleep(max(0.0, interval - (time.time() - t0)) + backoff)
    if total:
        say("")
    return done - failed, failed


def run(svc, conn, cfg, full=False, quiet=False) -> dict:
    tty = sys.stdout.isatty()

    def say(text, end="\n"):
        if quiet or (text.startswith("\r") and not tty):
            return
        print(text, end=end, flush=True)

    started = db.now_ms()
    profile = svc.users().getProfile(userId="me").execute(num_retries=6)
    db.set_meta(conn, "email", profile["emailAddress"])
    conn.commit()  # never hold a write lock while talking to Gmail
    say(f"Scanning {profile['emailAddress']} (about {profile.get('messagesTotal', 0):,} messages)")

    say("Listing message ids...")
    remote = list_ids(svc, progress=lambda n: say(f"\r  {n:,} ids", end=""))
    say("")
    local = {r[0] for r in conn.execute("SELECT id FROM messages")}
    new, gone = remote - local, local - remote

    refresh = set()
    prev_history = db.get_meta(conn, "history_id")
    if full:
        refresh = remote & local
    elif prev_history and local:
        changed = changed_since(svc, prev_history)
        if changed is None:
            say("  Gmail's change history has expired; read/starred state of older mail may be "
                "stale. Run 'scan --full' to refresh everything.")
        else:
            refresh = (changed & remote) - new

    if gone:
        conn.executemany("DELETE FROM messages WHERE id=?", [(i,) for i in gone])
        conn.commit()
    say(f"  {len(new):,} new, {len(refresh):,} changed, {len(gone):,} deleted since last scan")

    def store(rows):
        if rows:
            db.upsert(conn, rows)
            conn.commit()  # commit per batch so an interrupted scan resumes where it stopped

    fetched, failed = fetch(svc, sorted(new | refresh, reverse=True), cfg, store, say)
    if failed:
        say(f"  {failed:,} messages could not be fetched; they will be retried next scan")

    say("Flagging messages with attachments...")
    with_attachment = list_ids(svc, query="has:attachment")
    conn.execute("UPDATE messages SET has_attachment=0")
    conn.executemany("UPDATE messages SET has_attachment=1 WHERE id=?", [(i,) for i in with_attachment])

    labels = svc.users().labels().list(userId="me").execute(num_retries=6).get("labels", [])
    conn.execute("DELETE FROM labels")
    conn.executemany("INSERT INTO labels(id, name, type) VALUES(?, ?, ?)",
                     [(l["id"], l.get("name", ""), l.get("type", "")) for l in labels])

    count, size = conn.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM messages").fetchone()
    conn.execute("INSERT INTO scans(started_at, finished_at, messages, bytes, added, removed, refreshed) "
                 "VALUES(?, ?, ?, ?, ?, ?, ?)",
                 (started, db.now_ms(), count, size, len(new), len(gone), len(refresh)))
    # The profile's historyId was read before listing, so nothing that changes mid-scan is missed.
    db.set_meta(conn, "history_id", profile["historyId"])
    conn.commit()
    say(f"Done: {count:,} messages, {size / 1e9:.2f} GB of mail indexed.")
    return {"messages": count, "bytes": size, "added": len(new), "removed": len(gone),
            "refreshed": len(refresh), "failed": failed}
