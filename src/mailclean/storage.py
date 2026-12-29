"""Google account storage (shared by Drive, Gmail and Photos): how full, how fast, how much to free."""
from . import db
from .analyze import fmt_bytes, safe_term

SCHEMA = """
CREATE TABLE IF NOT EXISTS storage (
    ts INTEGER, limit_bytes INTEGER, usage INTEGER, usage_drive INTEGER, usage_drive_trash INTEGER
);
CREATE TABLE IF NOT EXISTS drive_files (
    id TEXT PRIMARY KEY, name TEXT, mime TEXT, size INTEGER, modified TEXT, viewed TEXT, link TEXT
);
"""
DAY_MS = 86_400_000
MONTH_DAYS = 30.44
HORIZONS = (6, 12, 24)  # months


def refresh(svc, conn, top=100):
    """Record a quota snapshot and the largest files you own in Drive (names and sizes only)."""
    conn.executescript(SCHEMA)
    quota = svc.about().get(fields="storageQuota").execute(num_retries=5)["storageQuota"]
    num = lambda key: int(quota[key]) if key in quota else None
    conn.execute("INSERT INTO storage VALUES(?, ?, ?, ?, ?)",
                 (db.now_ms(), num("limit"), num("usage") or 0, num("usageInDrive") or 0,
                  num("usageInDriveTrash") or 0))
    files = svc.files().list(
        q="'me' in owners and trashed = false", orderBy="quotaBytesUsed desc", pageSize=top, spaces="drive",
        fields="files(id,name,mimeType,quotaBytesUsed,modifiedTime,viewedByMeTime,webViewLink)",
    ).execute(num_retries=5).get("files", [])
    conn.execute("DELETE FROM drive_files")
    conn.executemany("INSERT OR REPLACE INTO drive_files VALUES(?, ?, ?, ?, ?, ?, ?)",
                     [(f["id"], f.get("name", ""), f.get("mimeType", ""), int(f.get("quotaBytesUsed", 0)),
                       f.get("modifiedTime", "")[:10], f.get("viewedByMeTime", "")[:10], f.get("webViewLink", ""))
                      for f in files])
    conn.commit()


def _measured_growth(snaps):
    """Bytes per month across all services, from snapshots at least two weeks apart."""
    latest = snaps[-1]
    older = [s for s in snaps if latest["ts"] - s["ts"] >= 14 * DAY_MS]
    if not older:
        return None
    first = older[0]
    return (latest["usage"] - first["usage"]) / ((latest["ts"] - first["ts"]) / DAY_MS) * MONTH_DAYS


def outlook(conn, a):
    """Combine the latest quota snapshot with the mail analysis. None until storage has been read."""
    conn.executescript(SCHEMA)
    snaps = conn.execute("SELECT * FROM storage ORDER BY ts").fetchall()
    if not snaps:
        return None
    s = snaps[-1]
    limit, usage, drive = s["limit_bytes"], s["usage"], s["usage_drive"]
    gmail = min(a["total_bytes"], max(0, usage - drive))
    measured = _measured_growth(snaps)
    if measured and measured > 0:
        rate, measured_all = measured, True
    else:  # not enough history yet (or you just cleaned up): fall back to how fast mail alone arrives
        rate, measured_all = a["growth_per_month"], False
    free = limit - usage if limit else None
    tiers = a["tier_bytes"]
    sources = [
        ("Mail: safe to delete", tiers.get("safe", 0)),
        ("Mail: likely safe", tiers.get("likely", 0)),
        ("Mail: review first", tiers.get("review", 0)),
        ("Gmail Trash and Spam (empty them)", a["trash"][0] + a["spam"][0]),
        ("Drive trash (empty it)", s["usage_drive_trash"]),
    ]
    return {
        "ts": s["ts"], "limit": limit, "usage": usage, "free": free,
        "drive": drive, "drive_trash": s["usage_drive_trash"], "gmail": gmail,
        "other": max(0, usage - drive - gmail),  # Photos, plus rounding between Google's and our mail sizes
        "rate": rate, "measured_all": measured_all,
        "runway_months": (free / rate) if free is not None and rate > 0 else None,
        "targets": [(m, max(0, rate * m - free)) for m in HORIZONS] if free is not None else [],
        "sources": sources,
        "easy_total": sum(b for _, b in sources),
        "files": conn.execute("SELECT * FROM drive_files ORDER BY size DESC").fetchall(),
    }


def fmt_runway(months) -> str:
    if months is None:
        return "unknown"
    if months < 1.5:
        days = months * MONTH_DAYS
        if days < 10:
            n = max(1, round(days))
            return f"about {n} day{'s' if n != 1 else ''}"
        return f"about {round(days / 7)} weeks"
    if months < 24:
        return f"about {round(months)} months"
    return f"about {months / 12:.0f} years"


def print_outlook(o, email=""):
    if o["limit"]:
        print(f"\nGoogle storage for {email}: {fmt_bytes(o['usage'])} of {fmt_bytes(o['limit'])} used, "
              f"{fmt_bytes(o['free'])} free")
    else:
        print(f"\nGoogle storage for {email}: {fmt_bytes(o['usage'])} used (no fixed limit reported)")
    print(f"  Drive {fmt_bytes(o['drive'])} (of which trash {fmt_bytes(o['drive_trash'])})   "
          f"Gmail about {fmt_bytes(o['gmail'])}   Photos and other about {fmt_bytes(o['other'])}")
    basis = "measured across all three services" if o["measured_all"] else \
        "mail only so far; Drive and Photos growth is measured once there are two weeks of scans"
    print(f"  Growing about {fmt_bytes(o['rate'])} a month ({basis})")
    if o["targets"]:
        print(f"  At that pace the free space lasts {fmt_runway(o['runway_months'])}.\n")
        for months, need in o["targets"]:
            print(f"  To be safe for {months:>2} months: " + (f"free up {fmt_bytes(need)}" if need else "nothing to do"))
    print("\n  Where it can come from:")
    for label, size in o["sources"]:
        print(f"    {label:<36}{fmt_bytes(size):>10}")
    if o["files"]:
        print("\n  Largest files you own in Drive:")
        for f in o["files"][:15]:
            print(f"    {fmt_bytes(f['size']):>9}  {f['modified']}  {safe_term(f['name'])[:70]}")
    print()
