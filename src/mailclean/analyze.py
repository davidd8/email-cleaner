"""Turn message metadata into usage trends and deletion suggestions.

Pure functions over rows (anything indexable by column name), so it is testable
without Gmail. Each message lands in at most one plan, so plan totals never
double count.
"""
import re
import time
from collections import Counter, defaultdict
from datetime import datetime

DAY_MS = 86_400_000

# Sender local parts that mean "a machine sent this".
MACHINE_RE = re.compile(
    r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|notifications?|notify|alerts?|mailer(-daemon)?|"
    r"news(letter)?s?|updates?|digest|marketing|promo(tions)?|offers?|deals)([-+_.].*)?$", re.I)

# Subjects whose value expires quickly.
STALE_RE = re.compile(
    r"verification code|security code|login code|sign[- ]?in code|one[- ]time|passcode|\botp\b|"
    r"reset your password|password reset|confirm your email|verify your (email|account)|"
    r"new (sign[- ]?in|login|device)|security alert|"
    r"has shipped|out for delivery|was delivered|delivered:|shipped:|on its way|arriving (today|tomorrow)|"
    r"\breminder\b|\bdigest\b|weekly (summary|report|update|recap)|daily (summary|digest|update|recap)|"
    r"monthly (summary|report|update|recap)|newsletter|"
    r"^(updated )?invitation:|^accepted:|^declined:|^canceled( event)?:|"
    r"\d+% off|ends (today|tonight|soon|tomorrow)|last chance|flash sale|"
    r"webinar|starts (today|tomorrow|soon|in \d+)|is (live|starting)|"
    r"(liked|commented on|mentioned you|replied to|shared|is now following|sent you|new follower|new message from)",
    re.I)

PLANS = [  # key, title, tier, explanation, Gmail search to eyeball it (or None)
    ("ignored-senders", "Senders you never open", "safe",
     "Bulk senders with a real track record in your mailbox whose mail you (almost) never opened, "
     "never replied to and never filed.", None),
    ("dormant-senders", "Mailing lists that went quiet", "safe",
     "Bulk senders that stopped writing long ago. Whatever they sent is very unlikely to matter now.", None),
    ("old-promotions", "Old promotions", "safe",
     "Mail Gmail filed under Promotions that is past its shelf life.",
     "category:promotions older_than:{promotions_days}d -is:starred"),
    ("old-social", "Old social and forum notifications", "safe",
     "Notifications from social networks and discussion lists; the content lives on the original site.",
     "(category:social OR category:forums) older_than:{social_days}d -is:starred"),
    ("stale-notifications", "Expired notifications", "likely",
     "Automated mail whose purpose has passed: sign-in codes, shipping updates, calendar replies, "
     "digests, sale reminders.", None),
    ("unread-updates", "Automated updates you never opened", "likely",
     "Old machine-sent mail in Updates that is still unread.",
     "category:updates is:unread older_than:{unread_updates_days}d"),
    ("old-bulk", "Old newsletters and mailing-list mail", "likely",
     "Mail from bulk senders (it carries an unsubscribe header) that is past its shelf life, whether or "
     "not you read it at the time.", None),
    ("regular-senders", "Regular senders that pile up", "review",
     "Senders that still write regularly, that you do open, and whose older mail has added up. Nothing here "
     "is unwanted mail; it is mail you have probably finished with. Recent messages are always kept.", None),
    ("large-old", "Large old messages", "review",
     "Big messages, mostly attachments. Often the best space win per click, but includes mail from "
     "real people, so look before deleting. Save any attachment you still want first.",
     "larger:{large_mb}M older_than:{large_days}d -is:starred"),
    ("duplicates", "Duplicate large messages", "review",
     "Same sender, subject and size more than once. The newest copy is kept.", None),
]
PLAN_INFO = {p[0]: p for p in PLANS}
TIERS = {"safe": "Safe", "likely": "Likely safe", "review": "Review first"}


class Sender:
    __slots__ = ("addr", "name", "domain", "n", "bytes", "unread", "first", "last", "bulk_n",
                 "starred", "labeled", "convo_n", "unsub", "unsub_date", "machine", "contact",
                 "bulk", "ignored", "dormant", "suggested_bytes", "suggested_n", "recent_n", "regular", "keep_days")

    def __init__(self, addr):
        self.addr, self.name, self.domain = addr, "", addr.rsplit("@", 1)[-1]
        self.n = self.bytes = self.unread = self.bulk_n = self.starred = self.labeled = self.convo_n = 0
        self.first, self.last = None, 0
        self.unsub, self.unsub_date = "", 0
        self.machine = bool(MACHINE_RE.match(addr.split("@", 1)[0]))
        self.contact = self.bulk = self.ignored = self.dormant = False
        self.suggested_bytes = self.suggested_n = self.recent_n = 0
        self.regular, self.keep_days = False, None

    @property
    def read_ratio(self):
        return 1 - self.unread / self.n if self.n else 0.0


class Plan:
    def __init__(self, key, cfg):
        _, self.title, self.tier, self.why, query = PLAN_INFO[key]
        self.key = key
        self.query = query.format(**cfg) if query else None
        self.messages = []
        self.bytes = 0

    def add(self, row):
        self.messages.append(row)
        self.bytes += row["size"]

    def by_sender(self):
        agg = defaultdict(lambda: [0, 0])
        for m in self.messages:
            a = agg[m["from_addr"]]
            a[0] += m["size"]
            a[1] += 1
        return sorted(((addr, b, n) for addr, (b, n) in agg.items()), key=lambda x: -x[1])


def unsubscribe_url(header: str) -> str:
    """First https link in a List-Unsubscribe header ('' if there is none)."""
    m = re.search(r"<(https://[^>\s]+)>", header or "")
    return m.group(1) if m else ""


def analyze(rows, cfg, now_ms=None, my_email=""):
    now_ms = now_ms or int(time.time() * 1000)
    my_email = (my_email or "").lower()
    live = [r for r in rows if not r["trash"] and not r["spam"]]
    inbound = [r for r in live if not r["sent"]]

    # --- who do you actually correspond with? ------------------------------
    contacts, my_threads = set(), set()
    for r in live:
        if r["sent"]:
            my_threads.add(r["thread_id"])
            contacts.update(a for a in (r["to_addrs"] or "").split(",") if a)
    contacts.discard(my_email)

    # --- per-sender profile ------------------------------------------------
    senders = {}
    for r in inbound:
        s = senders.get(r["from_addr"])
        if s is None:
            s = senders[r["from_addr"]] = Sender(r["from_addr"])
        s.n += 1
        s.bytes += r["size"]
        s.unread += r["unread"]
        s.starred += r["starred"]
        s.labeled += 1 if r["user_labels"] else 0
        s.convo_n += 1 if r["thread_id"] in my_threads else 0
        s.bulk_n += 1 if (r["unsub"] or r["list_id"]) else 0
        d = r["internal_date"]
        s.recent_n += 1 if d > now_ms - 365 * DAY_MS else 0
        s.first = d if s.first is None else min(s.first, d)
        if d >= s.last:
            s.last, s.name = d, r["from_name"] or s.name
        if r["unsub"] and d >= s.unsub_date:
            s.unsub, s.unsub_date = unsubscribe_url(r["unsub"]), d

    retention = {k.lower(): v for k, v in cfg["retention_senders"].items()}
    total_in = len(inbound) or 1
    unread_share = sum(r["unread"] for r in inbound) / total_in
    # "Unread" only means something relative to your own habits: a sender must be opened far less
    # often than your mail in general. If you open almost nothing, the signal is useless, so skip it.
    unread_signal = unread_share < 0.9
    max_read = min(cfg["ignored_max_read_ratio"], (1 - unread_share) * 0.25)
    for s in senders.values():
        s.contact = s.addr in contacts
        s.bulk = s.bulk_n * 2 >= s.n
        engaged = s.contact or s.convo_n or s.starred
        s.ignored = (unread_signal and s.bulk and not engaged and s.n >= cfg["ignored_min_messages"]
                     and s.read_ratio <= max_read)
        s.dormant = (s.bulk and not engaged and s.n >= 3
                     and s.last < now_ms - cfg["dormant_days"] * DAY_MS)
        # Still writing about monthly or more, and the pile is big enough to be worth a look.
        s.regular = (s.addr != my_email and not s.ignored and not s.dormant and s.recent_n >= cfg["regular_min_per_year"]
                     and s.bytes >= cfg["regular_min_mb"] * 1_000_000)
        # Senders you listed yourself: {"address or @domain": days to keep}.
        s.keep_days = retention.get(s.addr, retention.get("@" + s.domain))

    # --- protections ---------------------------------------------------------
    keep_re = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(k) for k in cfg["keep_keywords"]) + r")(?![a-z0-9])",
                         re.I) if cfg["keep_keywords"] else None
    never = {s.lower() for s in cfg["never_touch_senders"]}

    def age_days(r):
        return (now_ms - r["internal_date"]) / DAY_MS

    def protection(r, s):
        if r["starred"]:
            return "starred"
        if r["from_addr"] in never or "@" + r["from_domain"] in never:
            return "on your never-touch list"
        if age_days(r) < cfg["min_age_days"]:
            return "recent"
        if r["thread_id"] in my_threads:
            return "in a conversation you replied to"
        if s.contact and not s.bulk and s.keep_days is None:
            return "from someone you have written to"
        if cfg["protect_labeled"] and r["user_labels"]:
            return "filed under your own label"
        if keep_re and keep_re.search(r["subject"] or ""):
            return "looks like a record (receipt, ticket, statement...)"
        return None

    def candidate(r, s):
        age, cat = age_days(r), r["category"]
        if s.keep_days is not None:  # your own rule for this sender replaces the automatic ones
            return "regular-senders" if age > s.keep_days else None
        if s.ignored:
            return "ignored-senders"
        if s.dormant:
            return "dormant-senders"
        if cat == "promotions" and age > cfg["promotions_days"]:
            return "old-promotions"
        if cat in ("social", "forums") and age > cfg["social_days"]:
            return "old-social"
        automated = s.bulk or s.machine or cat == "updates"
        if automated and age > cfg["notification_days"] and STALE_RE.search(r["subject"] or ""):
            return "stale-notifications"
        if cat == "updates" and r["unread"] and (s.bulk or s.machine) and age > cfg["unread_updates_days"]:
            return "unread-updates"
        if s.bulk and age > cfg["bulk_days"]:
            return "old-bulk"
        if s.regular and age > cfg["regular_days"]:
            return "regular-senders"
        return None

    plans = {key: Plan(key, cfg) for key, *_ in PLANS}
    held_back = defaultdict(lambda: [0, 0])  # reason -> [bytes, n]
    assigned = set()
    for r in inbound:
        s = senders[r["from_addr"]]
        key = candidate(r, s)
        if not key:
            continue
        reason = protection(r, s)
        if reason:
            held_back[reason][0] += r["size"]
            held_back[reason][1] += 1
            continue
        plans[key].add(r)
        assigned.add(r["id"])
        s.suggested_bytes += r["size"]
        s.suggested_n += 1

    # --- review tier: judged on size, not on who sent it (includes mail you sent) ---
    large_bytes = cfg["large_mb"] * 1_000_000
    groups = defaultdict(list)
    for r in live:
        if r["id"] in assigned or r["starred"] or age_days(r) < cfg["min_age_days"]:
            continue
        if r["from_addr"] in never or "@" + r["from_domain"] in never:
            continue
        if r["size"] >= large_bytes and age_days(r) > cfg["large_days"]:
            plans["large-old"].add(r)
            assigned.add(r["id"])
        elif r["size"] >= 500_000:
            groups[(r["from_addr"], r["subject"], r["size"])].append(r)
    for group in groups.values():
        if len(group) > 1:
            group.sort(key=lambda r: r["internal_date"], reverse=True)
            for r in group[1:]:
                plans["duplicates"].add(r)
                assigned.add(r["id"])
    for p in plans.values():
        p.messages.sort(key=lambda r: -r["size"])

    tier_bytes = Counter()
    for p in plans.values():
        tier_bytes[p.tier] += p.bytes

    # --- trends --------------------------------------------------------------
    by_year, by_month = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0])
    by_category = defaultdict(lambda: [0, 0])
    buckets = [("Under 100 KB", 0), ("100 KB to 1 MB", 100_000), ("1 to 5 MB", 1_000_000),
               ("5 to 10 MB", 5_000_000), ("10 MB and up", 10_000_000)]
    by_size = [[label, 0, 0] for label, _ in buckets]
    attach_bytes = 0
    for r in live:
        dt = datetime.fromtimestamp(r["internal_date"] / 1000)
        for agg, k in ((by_year, dt.year), (by_month, (dt.year, dt.month)),
                       (by_category, "sent" if r["sent"] else r["category"])):
            agg[k][0] += r["size"]
            agg[k][1] += 1
        i = max(i for i, (_, floor) in enumerate(buckets) if r["size"] >= floor)
        by_size[i][1] += r["size"]
        by_size[i][2] += 1
        attach_bytes += r["size"] if r["has_attachment"] else 0

    now = datetime.fromtimestamp(now_ms / 1000)
    months = []
    y, m = now.year, now.month
    for _ in range(36):
        months.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()
    monthly = [(f"{y}-{m:02d}", *by_month.get((y, m), (0, 0))) for y, m in months]
    # Last 12 complete months of arrivals that are still stored = how fast the mailbox grows.
    growth_per_month = sum(b for _, b, _ in monthly[-13:-1]) / 12

    trash = [r for r in rows if r["trash"]]
    spam = [r for r in rows if r["spam"] and not r["trash"]]
    domains = defaultdict(lambda: [0, 0])
    for s in senders.values():
        domains[s.domain][0] += s.bytes
        domains[s.domain][1] += s.n

    return {
        "now_ms": now_ms,
        "email": my_email,
        "total_bytes": sum(r["size"] for r in rows),
        "total_n": len(rows),
        "live_bytes": sum(r["size"] for r in live),
        "live_n": len(live),
        "trash": (sum(r["size"] for r in trash), len(trash)),
        "spam": (sum(r["size"] for r in spam), len(spam)),
        "unread_share": unread_share,
        "unread_signal": unread_signal,
        "attachment_bytes": attach_bytes,
        "plans": [plans[key] for key, *_ in PLANS],
        "tier_bytes": dict(tier_bytes),
        "reclaimable": tier_bytes["safe"] + tier_bytes["likely"],
        "held_back": sorted(((k, b, n) for k, (b, n) in held_back.items()), key=lambda x: -x[1]),
        "senders": senders,
        "top_senders": sorted(senders.values(), key=lambda s: -s.bytes)[:40],
        "top_domains": sorted(((d, b, n) for d, (b, n) in domains.items()), key=lambda x: -x[1])[:15],
        "by_year": sorted((y, b, n) for y, (b, n) in by_year.items()),
        "monthly": monthly,
        "growth_per_month": growth_per_month,
        "by_category": sorted(((c, b, n) for c, (b, n) in by_category.items()), key=lambda x: -x[1]),
        "by_size": by_size,
        "largest": sorted(live, key=lambda r: -r["size"])[:40],
    }


def fmt_bytes(n: float) -> str:
    n = float(n)
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if abs(n) >= scale:
            value = n / scale
            return f"{value:.2f} {unit}" if unit == "GB" else f"{value:.0f} {unit}" if value >= 10 else f"{value:.1f} {unit}"
    return f"{n:.0f} B"


def fmt_date(ms) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d") if ms else ""


_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def safe_term(text) -> str:
    """Strip ANSI escape sequences and control characters before printing untrusted text."""
    return _CTRL_RE.sub(" ", _ANSI_RE.sub("", str(text or "")))
