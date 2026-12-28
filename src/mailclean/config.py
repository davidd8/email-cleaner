"""Paths and tunable settings. Override any default in <home>/config.json."""
import contextlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

DEFAULTS = {
    # --- suggestion rules -------------------------------------------------
    "min_age_days": 30,            # never suggest anything newer than this
    "promotions_days": 180,        # Promotions older than this are suggested
    "social_days": 180,            # Social / Forums older than this
    "notification_days": 365,      # expired notifications (codes, shipping, digests...)
    "unread_updates_days": 365,    # automated Updates you never opened
    "bulk_days": 365,              # any bulk-sender mail (read or not) older than this
    "dormant_days": 730,           # bulk senders silent for this long
    "regular_days": 365,           # senders you read that write regularly: mail older than this goes to review
    "regular_min_per_year": 10,    # ...they must have written at least this often in the last year
    "regular_min_mb": 10,          # ...and hold at least this much in total
    "retention_senders": {},       # your own rules: {"news@site.com": 180, "@school.org": 365} = days to keep
    "large_mb": 5,                 # "large message" threshold
    "large_days": 365,             # large messages older than this go to review
    "ignored_min_messages": 5,     # a sender needs this many messages to be judged
    "ignored_max_read_ratio": 0.10,  # ...and you opened at most this share of them
    "protect_labeled": True,       # mail you filed under your own labels is kept
    "keep_keywords": [             # subjects matching these are never auto-suggested
        "receipt", "invoice", "tax", "1099", "w-2", "w2", "statement", "contract",
        "agreement", "lease", "policy", "itinerary", "booking", "reservation",
        "ticket", "e-ticket", "boarding", "warranty", "license", "licence",
        "confirmation", "passport", "visa", "insurance", "mortgage", "deed",
        "escrow", "closing", "signed", "signature", "medical", "prescription", "diploma", "certificate",
    ],
    "never_touch_senders": [],     # addresses or "@domain.com" that are always kept
    # --- notifications ----------------------------------------------------
    "notify_runway_months": 3,     # notify when free Google storage lasts less than this
    "notify_reclaimable_gb": 1.0,  # ...or when safe+likely mail suggestions reach this
    "notify_min_days_between": 7,
    # --- Google sign-in -----------------------------------------------------
    # Instead of data/credentials.json, borrow the OAuth client of another local project:
    # path to a .env with GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and NEXTAUTH_URL (a NextAuth app).
    "oauth_env_file": None,
    # --- scanning ---------------------------------------------------------
    "batch_size": 20,              # per batch request; Gmail refuses part of larger batches
    "batch_interval_s": 0.45,      # 20 per 0.45s stays under Gmail's ~50 messages/second quota
}


def home() -> Path:
    h = Path(os.environ.get("MAILCLEAN_HOME") or PROJECT_ROOT / "data")
    h.mkdir(parents=True, exist_ok=True)
    try:
        h.chmod(0o700)  # mail metadata (senders, subjects) lives here
    except OSError as err:
        print(f"Warning: could not restrict permissions on {h}: {err}", file=sys.stderr)
    try:
        if stat.S_IMODE(h.stat().st_mode) & 0o077:
            print(f"Warning: {h} is accessible to other users; expected mode 0700.", file=sys.stderr)
    except OSError:
        pass
    return h


@contextlib.contextmanager
def write_private(path, newline=None):
    """Yield a UTF-8 file backed by a 0600 temp file, atomically moved into place on exit."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as f:
            yield f
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load() -> dict:
    cfg = dict(DEFAULTS)
    path = home() / "config.json"
    if path.exists():
        user = json.loads(path.read_text())
        unknown = set(user) - set(DEFAULTS)
        if unknown:
            raise SystemExit(f"Unknown keys in {path}: {', '.join(sorted(unknown))}")
        cfg.update(user)
    return cfg


def credentials_path() -> Path:
    for p in (home() / "credentials.json", PROJECT_ROOT / "credentials.json"):
        if p.exists():
            return p
    return home() / "credentials.json"
