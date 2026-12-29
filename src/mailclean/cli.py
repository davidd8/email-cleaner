"""Command line entry point: ./mailclean <command>."""
import argparse
import csv
import os
import subprocess
import sys
import time

from . import config


def _analysis(conn, cfg):
    from . import analyze, db

    rows = db.all_messages(conn)
    if not rows:
        raise SystemExit("No mail indexed yet. Run: ./mailclean scan   (or ./mailclean demo for a preview)")
    return analyze.analyze(rows, cfg, my_email=db.get_meta(conn, "email", ""))


def _refresh_storage(conn, interactive=True):
    """Read the Google storage quota if Drive access was granted; never blocks a scan."""
    from . import auth, storage

    try:
        storage.refresh(auth.get_service(interactive=False, api="drive"), conn)
        return True
    except auth.AuthNeeded:
        print("Google storage was not read: Drive access has not been granted. Run: ./mailclean auth")
    except Exception as err:  # e.g. the Drive API is not enabled in the Google Cloud project
        print(f"Google storage was not read: {str(err)[:300]}")
    return False


def _write_report(conn, cfg, a, out=None):
    from . import report, storage

    scans = conn.execute("SELECT * FROM scans WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 12").fetchall()
    path = out or config.home() / "report.html"
    with config.write_private(path) as f:
        f.write(report.render(a, cfg, scans, storage.outlook(conn, a)))
    return path


def _print_plans(a):
    from .analyze import TIERS, fmt_bytes

    print(f"\n{a['email']}: {fmt_bytes(a['live_bytes'])} in {a['live_n']:,} messages "
          f"(growing about {fmt_bytes(a['growth_per_month'] * 12)} a year)\n")
    print(f"  {'PLAN':<22}{'TIER':<14}{'MESSAGES':>10}{'SIZE':>11}")
    for p in a["plans"]:
        print(f"  {p.key:<22}{TIERS[p.tier]:<14}{len(p.messages):>10,}{fmt_bytes(p.bytes):>11}")
    print(f"\n  Safe + likely safe: {fmt_bytes(a['reclaimable'])}   "
          f"Review first: {fmt_bytes(a['tier_bytes'].get('review', 0))}")
    print("  Details: ./mailclean show <plan>    Full report: ./mailclean report --open\n")


def _find_plan(a, key):
    for p in a["plans"]:
        if p.key == key:
            return p
    raise SystemExit(f"Unknown plan '{key}'. Plans: " + ", ".join(p.key for p in a["plans"]))


def _select(plan, args):
    msgs = plan.messages
    if args.sender is not None:
        want = args.sender.lower()
        msgs = [m for m in msgs if m["from_addr"] == want or (want and m["from_domain"] == want.lstrip("@"))]
    if args.limit:
        msgs = msgs[:args.limit]
    return msgs


def _csv_safe(value) -> str:
    """Neutralize spreadsheet formula prefixes in untrusted CSV cells."""
    s = "" if value is None else str(value)
    if s and (s[0] in ("=", "+", "-", "@", "\t", "\r", "\n") or s.lstrip()[:1] in ("=", "+", "-", "@")):
        return "'" + s
    return s


def cmd_auth(args, cfg):
    from . import auth

    creds = auth.authorize(write=args.write, open_browser=not args.no_browser)
    svc = auth.get_service(write=args.write)
    print("Authorized as", svc.users().getProfile(userId="me").execute()["emailAddress"])
    if auth.DRIVE_META not in (creds.scopes or []):
        print("Drive access was not granted, so the Google storage view will be unavailable.")


def cmd_scan(args, cfg):
    from . import auth, db, scan

    conn = db.connect()
    scan.run(auth.get_service(), conn, cfg, full=args.full)
    _refresh_storage(conn)
    _print_plans(_analysis(conn, cfg))


def cmd_storage(args, cfg):
    from . import db, storage

    conn = db.connect()
    if conn.execute("SELECT 1 FROM scans WHERE finished_at IS NOT NULL LIMIT 1").fetchone():
        a = _analysis(conn, cfg)
    else:  # no finished mail scan yet: show the account-wide numbers on their own
        print("Mail has not been fully scanned yet, so the Gmail share and mail suggestions are missing below.")
        a = {"email": db.get_meta(conn, "email", ""), "total_bytes": 0, "growth_per_month": 0,
             "tier_bytes": {}, "trash": (0, 0), "spam": (0, 0), "reclaimable": 0}
    if not args.cached:
        _refresh_storage(conn)
    o = storage.outlook(conn, a)
    if not o:
        raise SystemExit("No storage reading yet.")
    storage.print_outlook(o, a["email"])


def cmd_report(args, cfg):
    from . import db

    conn = db.connect()
    path = _write_report(conn, cfg, _analysis(conn, cfg), args.out)
    print("Report written to", path)
    if args.open:
        subprocess.run(["open", str(path)])


def cmd_plans(args, cfg):
    from . import db

    _print_plans(_analysis(db.connect(), cfg))


def cmd_show(args, cfg):
    from . import db
    from .analyze import fmt_bytes, fmt_date, safe_term

    a = _analysis(db.connect(), cfg)
    plan = _find_plan(a, args.plan)
    msgs = _select(plan, args)
    if args.csv:
        with config.write_private(args.csv, newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "date", "from", "subject", "bytes", "unread"])
            for m in msgs:
                w.writerow([_csv_safe(m["id"]), fmt_date(m["internal_date"]), _csv_safe(m["from_addr"]),
                            _csv_safe(m["subject"]), m["size"], m["unread"]])
        print(f"Wrote {len(msgs):,} rows to {args.csv}")
        return
    print(f"\n{plan.title}: {len(msgs):,} messages, {fmt_bytes(sum(m['size'] for m in msgs))}\n{plan.why}\n")
    by = {}
    for m in msgs:
        entry = by.setdefault(m["from_addr"], [0, 0])
        entry[0] += m["size"]
        entry[1] += 1
    print(f"  {'SENDER':<46}{'MESSAGES':>9}{'SIZE':>10}")
    for addr, (size, n) in sorted(by.items(), key=lambda kv: -kv[1][0])[:25]:
        print(f"  {safe_term(addr)[:44]:<46}{n:>9,}{fmt_bytes(size):>10}")
    print("\n  Largest messages:")
    for m in msgs[:15]:
        print(f"  {fmt_date(m['internal_date'])}  {fmt_bytes(m['size']):>8}  "
              f"{safe_term(m['from_addr'])[:28]:<28}  {safe_term(m['subject'])[:50]}")
    print(f"\n  Narrow with --sender ADDRESS or --limit N. Move to Trash: ./mailclean trash {plan.key}\n")


def cmd_trash(args, cfg):
    from . import actions, auth, db
    from .analyze import fmt_bytes, fmt_date, safe_term

    conn = db.connect()
    a = _analysis(conn, cfg)
    last = db.last_scan(conn)
    if db.get_meta(conn, "email") == "you@example.com":
        raise SystemExit("This is the demo mailbox; there is nothing real to trash.")
    age_h = (db.now_ms() - last["finished_at"]) / 3.6e6 if last else 1e9
    if age_h > 48 and not args.stale_ok:
        raise SystemExit(f"Last scan was {age_h / 24:.0f} days ago, so stars and replies since then are unknown. "
                         "Run ./mailclean scan first (or pass --stale-ok).")
    plan = _find_plan(a, args.plan)
    msgs = _select(plan, args)
    if not msgs:
        raise SystemExit("Nothing matches.")
    size = fmt_bytes(sum(m["size"] for m in msgs))
    print(f"\n{plan.title}: {len(msgs):,} messages, {size}. Sample:")
    for m in msgs[:10]:
        print(f"  {fmt_date(m['internal_date'])}  {fmt_bytes(m['size']):>8}  "
              f"{safe_term(m['from_addr'])[:28]:<28}  {safe_term(m['subject'])[:50]}")
    if args.dry_run:
        print("\nDry run: nothing was changed.")
        return
    phrase = f"trash {len(msgs)}"
    print(f"\nThese will move to Gmail's Trash (recoverable for 30 days, or with ./mailclean undo).")
    try:
        answer = args.yes or input(f"Type '{phrase}' to continue: ").strip()
    except EOFError:  # no keyboard attached (run from a script or a non-interactive shell)
        raise SystemExit("\nNo keyboard input available here. Nothing was changed. "
                         "Run it in a terminal, or add --yes to skip the question.")
    if not args.yes and answer != phrase:
        raise SystemExit("Cancelled; nothing was changed.")
    run_id, n = actions.trash(auth.get_service(write=True), conn, msgs, plan.key)
    print(f"Moved {n:,} messages to Trash (run {run_id}). Space is freed once Trash is emptied: "
          "Gmail does that after 30 days, or empty it yourself in Gmail.")


def cmd_undo(args, cfg):
    from . import actions, auth, db
    from .analyze import fmt_bytes, fmt_date

    conn = db.connect()
    runs = actions.runs(conn)
    if args.list or not runs:
        for r in runs:
            print(f"  run {r['run_id']}  {fmt_date(r['run_id'])}  {r['plan']:<20} {r['n']:>7,} msgs  "
                  f"{fmt_bytes(r['bytes']):>9}  {'undone' if r['undone'] else ''}")
        if not runs:
            print("Nothing has been trashed with mailclean yet.")
        return
    run_id = args.run or next((r["run_id"] for r in runs if not r["undone"]), None)
    if run_id is None:
        raise SystemExit("Every run is already undone.")
    n = actions.undo(auth.get_service(write=True), conn, run_id)
    print(f"Restored {n:,} messages from Trash (run {run_id}). Mail Gmail already purged cannot come back.")


def cmd_serve(args, cfg):
    from . import db, serve

    conn = db.connect()
    if not db.all_messages(conn):
        raise SystemExit("No mail indexed yet. Run: ./mailclean scan")
    print("Reading the mailbox index...")

    def ready(url):
        print(f"Report with Trash buttons: {url}\nLeave this running while you use the page; Ctrl-C stops it.")
        if args.open:
            subprocess.run(["open", url])

    serve.serve(conn, cfg, port=args.port, on_ready=ready)


def cmd_check(args, cfg):
    from . import db, notify

    from . import storage

    conn = db.connect()
    a = _analysis(conn, cfg)
    why = notify.maybe_notify(conn, a, cfg, force=args.force, outlook=storage.outlook(conn, a))
    print("Time to clean up: " + "; ".join(why) if why else "Below your cleanup thresholds; nothing to do.")


def cmd_run(args, cfg):
    """What the weekly schedule runs: scan, report, notify. Never opens a browser."""
    from . import auth, db, notify, scan, storage

    print(time.strftime("--- %Y-%m-%d %H:%M"))
    conn = db.connect()
    try:
        svc = auth.get_service(interactive=False)
    except auth.AuthNeeded as err:
        notify.send("Email Cleaner needs attention", str(err))
        raise SystemExit(str(err))
    scan.run(svc, conn, cfg)
    _refresh_storage(conn)
    a = _analysis(conn, cfg)
    print("Report:", _write_report(conn, cfg, a))
    why = notify.maybe_notify(conn, a, cfg, outlook=storage.outlook(conn, a))
    print("Notified: " + "; ".join(why) if why else "Below thresholds.")


def cmd_schedule(args, cfg):
    from . import schedule

    {"install": lambda: schedule.install(args.day, args.hour), "remove": schedule.remove,
     "status": schedule.status}[args.action]()


def cmd_demo(args, cfg):
    from . import db, demo

    conn = db.connect()
    if db.get_meta(conn, "email", "you@example.com") != "you@example.com":
        raise SystemExit("This data folder holds a real mailbox; the demo will not overwrite it.")
    print(f"Built a synthetic mailbox of {demo.build(conn):,} messages in {config.home()}")
    a = _analysis(conn, cfg)
    _print_plans(a)
    path = _write_report(conn, cfg, a)
    print("Report written to", path)
    if args.open:
        subprocess.run(["open", str(path)])


def main(argv=None):
    p = argparse.ArgumentParser(prog="mailclean", description="Find out what fills your Gmail and what is safe to delete.")
    p.add_argument("--home", help="data folder (default: ./data, or $MAILCLEAN_HOME)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("auth", help="authorize access to Gmail")
    s.add_argument("--write", action="store_true", help="allow moving mail to Trash (instead of read-only)")
    s.add_argument("--no-browser", action="store_true",
                   help="only print the sign-in link, to paste into another browser or profile")
    s = sub.add_parser("scan", help="index message metadata (incremental after the first run)")
    s.add_argument("--full", action="store_true", help="re-fetch every message")
    s = sub.add_parser("report", help="write the HTML report")
    s.add_argument("--open", action="store_true")
    s.add_argument("--out")
    sub.add_parser("plans", help="print the deletion plans")
    s = sub.add_parser("storage", help="Google storage left (Drive + Gmail + Photos) and how much to free")
    s.add_argument("--cached", action="store_true", help="use the last reading instead of asking Google")
    for name, text in (("show", "list what a plan would delete"), ("trash", "move a plan's mail to Trash")):
        s = sub.add_parser(name, help=text)
        s.add_argument("plan")
        s.add_argument("--sender", help="only this address or domain")
        s.add_argument("--limit", type=int, help="only the N largest messages")
        if name == "show":
            s.add_argument("--csv", help="write the full list to a CSV file")
        else:
            s.add_argument("--dry-run", action="store_true")
            s.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
            s.add_argument("--stale-ok", action="store_true", help="allow acting on a scan older than 48h")
    s = sub.add_parser("undo", help="restore the last batch moved to Trash")
    s.add_argument("--run", type=int)
    s.add_argument("--list", action="store_true")
    s = sub.add_parser("serve", help="open the report as a local page with working Trash buttons")
    s.add_argument("--port", type=int, default=0, help="default: any free port")
    s.add_argument("--open", action="store_true", help="open it in the default browser")
    s = sub.add_parser("check", help="notify if cleanup thresholds are crossed")
    s.add_argument("--force", action="store_true", help="ignore the once-a-week limit")
    sub.add_parser("run", help="scan + report + notify (used by the schedule)")
    s = sub.add_parser("schedule", help="weekly background run")
    s.add_argument("action", choices=["install", "remove", "status"])
    s.add_argument("--day", default="sun", choices=["sun", "mon", "tue", "wed", "thu", "fri", "sat"])
    s.add_argument("--hour", type=int, default=9, choices=range(24), metavar="0-23")
    s = sub.add_parser("demo", help="preview with a synthetic mailbox (no Gmail access)")
    s.add_argument("--open", action="store_true")

    args = p.parse_args(argv)
    if args.home:
        os.environ["MAILCLEAN_HOME"] = args.home
    elif args.cmd == "demo" and not os.environ.get("MAILCLEAN_HOME"):
        os.environ["MAILCLEAN_HOME"] = str(config.PROJECT_ROOT / "data" / "demo")
    cfg = config.load()
    try:
        globals()["cmd_" + args.cmd](args, cfg)
    except KeyboardInterrupt:
        print("\nInterrupted. Progress is saved; run the command again to continue.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
