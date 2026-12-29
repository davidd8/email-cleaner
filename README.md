# Email Cleaner (mailclean)

Your Google storage is nearly full, and Gmail's own advice stops at "large" and "old".
Email Cleaner scans the whole mailbox, tells you how long your space will last, and proposes
specific groups of mail to delete, ranked by how safe they are to remove. You clean up from a
local web page or the command line.

![Google storage: free space, time left, and how much to delete](docs/storage.png)

It reads **metadata only** (sender, subject, date, size, labels), never message bodies.
Everything stays on your Mac in `data/`. It never deletes permanently: it moves mail to
Gmail's Trash, and `undo` brings it back.

This is a personal tool shared as is, with no support promise. Look at what a plan contains
(`show`, or the report) before you trash it.

## How it helps

The screenshots below come from `./mailclean demo`, a synthetic mailbox, so you can
reproduce them without connecting Gmail.

### 1. Know how much you actually need to delete

Gmail, Drive and Photos share one quota. The report opens with the free space, the time
until it runs out at your pace, and how much to free to be safe for 6, 12 or 24 months,
next to what mail and the trash folders can contribute. You stop when you have enough
headroom, without guessing.

### 2. Delete by sender, safest first

![Suggestions grouped by safety, with a Trash button per sender](docs/plans.png)

Suggestions are built from how you treat each sender: whether you open their mail, reply,
star or file it. They come in three tiers: **Safe**, **Likely safe** and **Review first**.
Mail you starred, replied to or labelled, recent mail, and anything that looks like a record
(receipts, tickets, statements) is held back, and the report says how much and why.

With `./mailclean serve --open` every sender, group and large message has a Trash button.
The first click arms it, the second moves the mail to Gmail's Trash, and the button becomes
an Undo. Unsubscribe links sit next to the senders that are still writing, which is what
slows the growth down.

### 3. See where the space went

![Storage by year, monthly intake, by category and by message size](docs/trends.png)

Storage by year received, monthly intake for the last three years, Gmail category, message
size, the senders and domains that hold the most, and the largest individual messages.

### The same from the command line

    $ ./mailclean plans

      PLAN                  TIER            MESSAGES       SIZE
      ignored-senders       Safe               3,865     540 MB
      dormant-senders       Safe                 400      34 MB
      old-social            Safe               2,272     102 MB
      stale-notifications   Likely safe          786      44 MB
      old-bulk              Likely safe          125     7.5 MB
      large-old             Review first         101    1.38 GB
      ...
      Safe + likely safe: 729 MB   Review first: 1.44 GB

    $ ./mailclean storage

    Google storage for you@example.com: 14.91 GB of 15.00 GB used, 92 MB free
      At that pace the free space lasts about 2 months.

      To be safe for  6 months: free up 173 MB
      To be safe for 12 months: free up 439 MB
      To be safe for 24 months: free up 969 MB

    $ ./mailclean show ignored-senders                       # who and what, before deleting
    $ ./mailclean trash ignored-senders --sender news@stylebox.example
    $ ./mailclean undo                                       # changed your mind

A weekly background run keeps the numbers fresh and sends a macOS notification when space
is running short or there is enough to clean up. It never deletes anything on its own.

## Requirements and install

- macOS (notifications and the weekly schedule use `osascript` and `launchd`; scanning and
  the report are plain Python)
- Python 3.10 or newer

      git clone https://github.com/davidd8/email-cleaner.git && cd email-cleaner
      python3 -m venv .venv
      .venv/bin/pip install -r requirements.txt

## Preview without touching Gmail

    ./mailclean demo --open

Builds a synthetic mailbox and opens the report, so you can see what you will get.

## One-time setup (about 5 minutes)

Google requires your own OAuth client for a tool like this.

1. Open <https://console.cloud.google.com/>, create a project (any name).
2. **APIs & Services > Library**: enable **Gmail API** and **Google Drive API** (Drive is only
   used for the storage quota and file sizes).
3. **APIs & Services > OAuth consent screen** (Google Auth Platform):
   - Audience **Internal** if this is a Google Workspace account. Otherwise **External**,
     add your own address as a test user.
   - With External, set the publishing status to **In production** once it works. In
     "Testing" Google expires the sign-in after 7 days, which breaks the weekly schedule.
     (You will see an "unverified app" warning when signing in; that is expected for a
     personal tool.)
4. **Clients > Create client > Desktop app**, download the JSON and save it as
   `data/credentials.json`.
5. Run `./mailclean auth`. A browser opens; approve read-only access.

> **Note:** The initial `./mailclean scan` of a real Gmail account can take several minutes to
> fully index (about 45 messages/second to stay within Gmail's rate limits — roughly 10 minutes
> for 25,000+ messages, or longer for very large mailboxes). Progress is saved after every batch,
> so it is safe to interrupt and resume; later scans are incremental and finish quickly.

### Shortcut: borrow another local app's Google client

If a local NextAuth project of yours already has a Google client with Gmail access,
point `data/config.json` at its `.env` and skip steps 1-4:

    { "oauth_env_file": "/path/to/that-project/.env" }

`./mailclean auth` then signs in with that client. Google only redirects to that app's
registered callback (`http://localhost:3000/api/auth/callback/google`), so port 3000 must
be free for the minute the sign-in takes. mailclean keeps its own token in `data/`; it
does not read or change the other app's database. The client's id and secret are read from
that `.env` and stored in the token file, as with any Google sign-in.

## Use

    ./mailclean scan            # first run indexes everything (about 45 messages/second,
                                # so ~10 min for 26k messages; safe to interrupt and resume)
    ./mailclean report --open   # the full report
    ./mailclean plans           # the deletion plans, in the terminal
    ./mailclean show old-promotions [--sender news@shop.com] [--csv list.csv]
    ./mailclean trash old-promotions --dry-run
    ./mailclean trash old-promotions      # asks you to type a confirmation
    ./mailclean undo                      # restores the last batch from Trash
    ./mailclean serve --open              # the report as a local page with a Trash button per sender
                                          # (click twice to confirm; each button becomes an Undo)

Moving mail to Trash needs one more sign-in, `./mailclean auth --write`, which grants
`gmail.modify`. Scanning keeps using the read-only token. `auth --no-browser` prints the
sign-in link so you can paste it into another browser profile.

`serve` shows the same report from a small server on 127.0.0.1 with working buttons: one per
sender, one per group, and one per message in the review groups. A first click arms the
button, a second within a few seconds moves the mail to Trash, and the button then becomes
an Undo. It refuses to act on a scan older than 48 hours, as `trash` does.

To work with several accounts, give each its own data folder:
`./mailclean --home data/personal scan` (and the same flag on every other command). Space is actually freed when Trash is emptied:
Gmail does it after 30 days, or you can empty it in Gmail.

## How it decides

Gmail's own suggestions are mostly "large" and "old". This looks at your behavior per sender:

| Plan | Tier | Rule |
|---|---|---|
| `ignored-senders` | Safe | Bulk senders (have an unsubscribe header) with 5+ messages that you open far less than your mail in general, never replied to, never starred |
| `dormant-senders` | Safe | Bulk senders silent for 2+ years |
| `old-promotions` | Safe | Promotions older than 180 days |
| `old-social` | Safe | Social / Forums older than 180 days |
| `stale-notifications` | Likely safe | Automated mail over a year old whose subject shows it has expired (codes, shipping, digests, calendar replies) |
| `unread-updates` | Likely safe | Machine-sent Updates, unread, over a year old |
| `old-bulk` | Likely safe | Any other bulk-sender mail over a year old, read or not |
| `regular-senders` | Review | Senders you do read that still write regularly (10+ a year, 10 MB+ in total): their mail over a year old. Add your own with `retention_senders` |
| `large-old` | Review | Over 5 MB and over a year old, including mail you sent |
| `duplicates` | Review | Same sender, subject and size; newest copy kept |

Never suggested in the Safe / Likely tiers: starred mail, anything under 30 days old,
threads you replied in, mail from people you have written to, mail under your own labels,
and subjects that look like records (receipt, invoice, ticket, statement, ...). The report
shows how much was held back and why. Each message is in one plan only, so sizes add up.

Tune any threshold in `data/config.json`; the keys and defaults are in
`src/mailclean/config.py`. Example:

    { "notify_runway_months": 6, "notify_reclaimable_gb": 0.5, "never_touch_senders": ["@mybank.com"] }

`retention_senders` sets your own keep-window for a sender you do read, in days. Their older
mail then appears under `regular-senders`, even if they are someone you have written to:

    { "retention_senders": { "news@site.com": 180, "@school.org": 365 } }

## Google storage: how much to delete

Gmail, Drive and Photos share one quota, so the report opens with the account-wide picture:

    ./mailclean storage         # free space, pace, how much to free for 6 / 12 / 24 months,
                                # what mail and the trash folders can contribute, largest Drive files

It needs read-only Drive *metadata* access (quota, file names and sizes; never contents), which
`./mailclean auth` asks for, and the **Google Drive API** enabled in the same Google Cloud
project. Every scan records a reading. The pace starts as "mail only"; after two weeks of
readings it is measured across all three services. Photos has no usable size API, so it is
shown as what remains after Drive and Gmail; clean it up at one.google.com/storage/management.

## Notifications and weekly runs

    ./mailclean check                       # notify now if a threshold is crossed
    ./mailclean schedule install --day sun --hour 9
    ./mailclean schedule status | remove

The schedule is a macOS launchd agent that runs `./mailclean run`: incremental scan, rebuild
the report, and a notification when your free Google storage would last less than
`notify_runway_months` (default 3) or safe + likely-safe mail reaches `notify_reclaimable_gb`
(default 1 GB). At most one notification per `notify_min_days_between` days. It never deletes
anything on its own.

Note: mail sizes are Gmail's per-message estimates, so the Gmail share is approximate.

## Development

    PYTHONPATH=src:tests .venv/bin/python -m unittest discover -s tests

## License

MIT, see [LICENSE](LICENSE).
