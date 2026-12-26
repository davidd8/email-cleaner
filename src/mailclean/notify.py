"""Decide whether it is time to clean up, and say so with a macOS notification."""
import subprocess
import time

from . import db
from .analyze import fmt_bytes


def reasons(a, cfg, outlook=None) -> list[str]:
    from .storage import fmt_runway

    out = []
    if outlook and outlook["runway_months"] is not None and outlook["runway_months"] < cfg["notify_runway_months"]:
        out.append(f"Only {fmt_bytes(outlook['free'])} of Google storage left, "
                   f"{fmt_runway(outlook['runway_months'])} at your pace")
    if a["reclaimable"] >= cfg["notify_reclaimable_gb"] * 1e9:
        out.append(f"{fmt_bytes(a['reclaimable'])} of mail can be safely deleted")
    return out


def send(title: str, message: str) -> bool:
    quote = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    script = f"display notification {quote(message)} with title {quote(title)}"
    try:
        subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=15)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def maybe_notify(conn, a, cfg, force=False, outlook=None) -> list[str]:
    """Notify if a threshold is crossed and we have not nagged recently. Returns the reasons."""
    why = reasons(a, cfg, outlook)
    if not why:
        return []
    last = float(db.get_meta(conn, "last_notified", 0))
    if not force and time.time() - last < cfg["notify_min_days_between"] * 86400:
        return why
    who = f" ({a['email']})" if a.get("email") else ""
    if send(f"Email Cleaner{who}: time to clean up", "; ".join(why) + ". Open the report with: mailclean serve --open"):
        db.set_meta(conn, "last_notified", time.time())
        conn.commit()
    return why
