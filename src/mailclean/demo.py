"""Build a synthetic mailbox so the report can be previewed without Gmail access."""
import random
import time

from . import db

DAY = 86_400_000


def build(conn, n_scale=1.0, seed=7):
    rnd = random.Random(seed)
    now = int(time.time() * 1000)
    me = "you@example.com"
    rows, counter = [], [0]

    def add(addr, name, subject, age_days, size, *, cat="primary", unread=0, bulk=False, sent=False,
            starred=0, thread=None, to="", labels=0, trash=0, spam=0, attach=0):
        counter[0] += 1
        mid = f"demo{counter[0]:07d}"
        rows.append({
            "id": mid, "thread_id": thread or mid, "internal_date": now - int(age_days * DAY),
            "size": int(size), "from_addr": addr, "from_name": name, "from_domain": addr.split("@")[1],
            "to_addrs": to, "subject": subject, "list_id": f"<{addr.split('@')[1]}>" if bulk else "",
            "unsub": f"<https://{addr.split('@')[1]}/unsubscribe?u=demo>" if bulk else "",
            "labels": "", "category": cat, "unread": unread, "starred": starred, "important": 0,
            "in_inbox": 1, "sent": int(sent), "trash": trash, "spam": spam, "user_labels": labels,
            "_attach": attach,
        })
        return mid

    def n(x):
        return max(1, int(x * n_scale))

    # Newsletters and stores you never open.
    for brand, per_week, kb in [("Daily Deals Depot", 6, 95), ("TravelBargains", 3, 140), ("StyleBox", 4, 180),
                                ("Gadget Weekly", 1, 220), ("FitFuel", 2, 120), ("HomeGoods Outlet", 3, 160)]:
        addr = f"news@{brand.lower().replace(' ', '')}.example"
        for i in range(n(per_week * 52 * 4)):
            add(addr, brand, rnd.choice(["Up to 40% off this weekend", "New arrivals picked for you",
                                         "Last chance: sale ends tonight", "Your weekly picks"]),
                rnd.uniform(1, 1460), rnd.gauss(kb, kb / 4) * 1000, cat="promotions",
                unread=int(rnd.random() < 0.97), bulk=True)
    # A newsletter you do read.
    for i in range(n(200)):
        add("editor@goodreads-weekly.example", "The Long Read", f"Issue #{300 - i}", i * 7 + 2, 60_000,
            cat="updates", unread=int(rnd.random() < 0.15), bulk=True)
    # A list that went quiet three years ago.
    for i in range(n(400)):
        add("list@oldstartup.example", "OldStartup Community", "Community digest", 1100 + i * 2, 85_000,
            cat="forums", unread=int(rnd.random() < 0.5), bulk=True)
    # Social notifications.
    for i in range(n(2500)):
        add("notification@socialnet.example", "SocialNet", rnd.choice(
            ["Alex commented on your post", "You have 3 new notifications", "Sam liked your photo"]),
            rnd.uniform(1, 2000), 45_000, cat="social", unread=int(rnd.random() < 0.7), bulk=True)
    # Services: codes, shipping, receipts.
    for i in range(n(1500)):
        kind = rnd.random()
        subject = ("Your verification code" if kind < 0.3 else "Your package has shipped" if kind < 0.6
                   else "Your receipt from ShopCo" if kind < 0.85 else "Your monthly statement is ready")
        add("no-reply@shopco.example", "ShopCo", subject, rnd.uniform(1, 2500), rnd.uniform(20, 90) * 1000,
            cat="updates", unread=int(rnd.random() < 0.4))
    # People you correspond with, some with big attachments.
    for person in ["maria", "jordan", "priya", "tom", "wei"]:
        addr = f"{person}@friends.example"
        for i in range(n(120)):
            thread = f"t-{person}-{i}"
            age = rnd.uniform(1, 3000)
            big = rnd.random() < 0.12
            add(addr, person.title(), rnd.choice(["Photos from the trip", "Re: dinner Friday?", "Draft v2"]),
                age, rnd.uniform(6, 24) * 1e6 if big else rnd.uniform(8, 60) * 1000, thread=thread, attach=int(big),
                starred=int(rnd.random() < 0.03))
            if rnd.random() < 0.6:
                add(me, "You", "Re: dinner Friday?", age - 0.2, rnd.uniform(5, 30) * 1000, sent=True,
                    thread=thread, to=addr)
    # Things you sent with heavy attachments.
    for i in range(n(60)):
        add(me, "You", "Scans attached", rnd.uniform(40, 3000), rnd.uniform(5, 22) * 1e6, sent=True,
            to="office@accountant.example", attach=1)
    # The same big file received three times.
    for i in range(n(8)):
        for copy in range(3):
            add("reports@vendor.example", "Vendor Reports", f"Quarterly export {i}", 200 + i * 30 + copy,
                3_400_000 + i, cat="updates", unread=1, attach=1)
    # Trash and spam.
    for i in range(n(150)):
        add("x@junk.example", "Junk", "You won", rnd.uniform(0, 29), 30_000, spam=1, unread=1)
    for i in range(n(80)):
        add("news@stylebox.example", "StyleBox", "Deleted promo", rnd.uniform(0, 29), 150_000, trash=1, bulk=True)

    conn.execute("DELETE FROM messages")
    db.upsert(conn, rows)
    conn.executemany("UPDATE messages SET has_attachment=? WHERE id=?", [(r["_attach"], r["id"]) for r in rows])
    db.set_meta(conn, "email", me)
    count, size = conn.execute("SELECT COUNT(*), SUM(size) FROM messages").fetchone()
    t = db.now_ms()
    conn.execute("INSERT INTO scans(started_at, finished_at, messages, bytes, added, removed, refreshed) "
                 "VALUES(?, ?, ?, ?, ?, 0, 0)", (t, t, count, size, count))
    # A nearly full 15 GB account, so the storage view has something to say.
    from . import storage

    conn.executescript(storage.SCHEMA)
    conn.execute("DELETE FROM storage")
    conn.execute("DELETE FROM drive_files")
    gmail = size
    conn.execute("INSERT INTO storage VALUES(?, ?, ?, ?, ?)",
                 (t, 15 * 10**9, 15 * 10**9 - 92_000_000, int(7.9e9), 410_000_000))
    for i, (name, mb) in enumerate([("Wedding raw footage.mov", 2300), ("Backup 2021.zip", 1400),
                                    ("Conference talk recording.mp4", 880), ("Design archive.psd", 610),
                                    ("Old laptop documents.zip", 450), ("Scans 2019.pdf", 120)]):
        conn.execute("INSERT INTO drive_files VALUES(?, ?, ?, ?, ?, ?, ?)",
                     (f"f{i}", name, "application/octet-stream", mb * 10**6, "2022-03-0%d" % (i + 1), "",
                      "https://drive.google.com/"))
    conn.commit()
    return count
