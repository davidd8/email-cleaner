"""SQLite store for message metadata. No message bodies are ever stored."""
import os
import sqlite3
import time

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT,
    internal_date INTEGER,      -- ms since epoch
    size INTEGER,               -- Gmail sizeEstimate, bytes
    from_addr TEXT,
    from_name TEXT,
    from_domain TEXT,
    to_addrs TEXT,              -- comma separated, only kept for mail you sent
    subject TEXT,
    list_id TEXT,
    unsub TEXT,                 -- List-Unsubscribe header
    labels TEXT,                -- comma separated label ids
    category TEXT,              -- primary/promotions/social/updates/forums
    unread INTEGER, starred INTEGER, important INTEGER, in_inbox INTEGER,
    sent INTEGER, trash INTEGER, spam INTEGER,
    user_labels INTEGER,        -- how many of your own labels are on it
    has_attachment INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_messages_from ON messages(from_addr);
CREATE TABLE IF NOT EXISTS labels (id TEXT PRIMARY KEY, name TEXT, type TEXT);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at INTEGER, finished_at INTEGER,
    messages INTEGER, bytes INTEGER, added INTEGER, removed INTEGER, refreshed INTEGER
);
CREATE TABLE IF NOT EXISTS actions (
    run_id INTEGER, ts INTEGER, plan TEXT, message_id TEXT, size INTEGER, undone INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

COLUMNS = [
    "id", "thread_id", "internal_date", "size", "from_addr", "from_name", "from_domain",
    "to_addrs", "subject", "list_id", "unsub", "labels", "category", "unread", "starred",
    "important", "in_inbox", "sent", "trash", "spam", "user_labels",
]


def connect() -> sqlite3.Connection:
    path = config.home() / "mail.db"
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # readers (report, storage) work while a scan writes
    conn.executescript(SCHEMA)
    for suffix in ("", "-wal", "-shm"):
        p = path.with_name(path.name + suffix)
        if p.exists():
            try:
                p.chmod(0o600)
            except OSError:
                pass
    return conn


def upsert(conn, rows):
    """Insert or refresh rows; has_attachment is managed separately and preserved."""
    cols = ", ".join(COLUMNS)
    marks = ", ".join("?" for _ in COLUMNS)
    updates = ", ".join(f"{c}=excluded.{c}" for c in COLUMNS if c != "id")
    conn.executemany(
        f"INSERT INTO messages ({cols}) VALUES ({marks}) ON CONFLICT(id) DO UPDATE SET {updates}",
        [[r.get(c) for c in COLUMNS] for r in rows],
    )


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, str(value)))


def all_messages(conn):
    return conn.execute("SELECT * FROM messages").fetchall()


def last_scan(conn):
    return conn.execute("SELECT * FROM scans WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()


def now_ms() -> int:
    return int(time.time() * 1000)
