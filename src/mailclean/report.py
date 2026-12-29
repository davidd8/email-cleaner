"""Self-contained HTML report (no external assets, no network)."""
import math
from html import escape as e
from urllib.parse import quote

from .analyze import TIERS, fmt_bytes, fmt_date

TIER_ICON = {"safe": "✓", "likely": "◐", "review": "!"}

CSS = """
:root { color-scheme: light dark;
  --page:#f9f9f9; --surface:#ffffff; --text:#191919; --text-2:#666666; --grid:#e7e7e7; --axis:#c2c2c2;
  --border:rgba(11,11,11,.10); --series:#257de0; --series-2:#f47230; --series-3:#00b894; --track:#cce3fd; --good:#0aac23; --warn:#fbb315; --serious:#f18a59; }
@media (prefers-color-scheme: dark) { :root {
  --page:#0b0b0b; --surface:#191919; --text:#efefef; --text-2:#9c9c9c; --grid:#303030; --axis:#474747;
  --border:rgba(255,255,255,.10); --series:#338ced; --series-2:#e76624; --series-3:#00a888; --track:#0e3d7e; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--page); color:var(--text); font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; }
main { max-width:1040px; margin:0 auto; padding:32px 20px 80px; }
h1 { font-size:22px; margin:0; } h2 { font-size:17px; margin:40px 0 12px; } h3 { font-size:14px; margin:0 0 2px; }
.sub, .note { color:var(--text-2); } .note { font-size:13px; margin:8px 0 0; }
.card { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:16px 18px; margin:12px 0; }
.tiles { display:grid; grid-template-columns:repeat(5,1fr); gap:12px; margin-top:20px; }
.tile { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }
.tile .label { color:var(--text-2); font-size:12px; } .tile .value { font-size:24px; font-weight:600; line-height:1.3; }
.tile.hero .value { font-size:36px; line-height:1.15; } .tile .foot { color:var(--text-2); font-size:12px; }
.grid2 { display:grid; grid-template-columns:1fr 1fr; gap:12px; } .grid2 .card { margin:0; }
@media (max-width:760px) { .tiles, .grid2 { grid-template-columns:1fr 1fr; } .tile.hero { grid-column:1/-1; } .grid2 { grid-template-columns:1fr; } }
svg { width:100%; height:auto; display:block; } svg text { fill:var(--text-2); font-size:11px; font-variant-numeric:tabular-nums; }
.gridline { stroke:var(--grid); stroke-width:1; } .axis { stroke:var(--axis); stroke-width:1; }
.bar { fill:var(--series); } .hit { fill:transparent; } .hit:hover + .bar, .hit:focus + .bar { opacity:.75; } .hit:focus { outline:none; }
.hbars { display:grid; grid-template-columns:max-content 1fr max-content; gap:8px 12px; align-items:center; }
.hbars .lab { color:var(--text-2); } .hbars .val { font-variant-numeric:tabular-nums; text-align:right; }
.hbars .trk { height:14px; } .hbars .fill { height:14px; background:var(--series); border-radius:0 4px 4px 0; min-width:1px; }
.hrow { display:contents; } .hrow:hover .fill { opacity:.75; }
table { border-collapse:collapse; width:100%; font-size:13px; }
th { text-align:left; color:var(--text-2); font-weight:500; border-bottom:1px solid var(--axis); padding:6px 8px; white-space:nowrap; }
td { border-bottom:1px solid var(--grid); padding:6px 8px; vertical-align:top; overflow-wrap:anywhere; }
td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
.scroll { overflow-x:auto; } a { color:var(--series); }
details { margin-top:10px; } summary { cursor:pointer; color:var(--text-2); font-size:13px; }
.plan-head { display:flex; gap:16px; align-items:baseline; justify-content:space-between; flex-wrap:wrap; }
.plan-size { font-size:20px; font-weight:600; white-space:nowrap; }
.badge { display:inline-flex; gap:5px; align-items:center; font-size:12px; border:1px solid var(--border); border-radius:999px; padding:1px 9px; margin-left:8px; font-weight:500; }
.dot { width:8px; height:8px; border-radius:50%; display:inline-block; }
.dot.safe { background:var(--good); } .dot.likely { background:var(--warn); } .dot.review { background:var(--serious); }
code { font:12px ui-monospace,SFMono-Regular,Menlo,monospace; background:var(--page); border:1px solid var(--border); border-radius:5px; padding:2px 6px; }
.cmds { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-top:10px; font-size:13px; color:var(--text-2); }
button.act { font:inherit; font-size:12px; color:var(--text); background:var(--surface); border:1px solid var(--axis); border-radius:5px; padding:2px 9px; cursor:pointer; white-space:nowrap; }
button.act.armed { border-color:var(--serious); box-shadow:0 0 0 1px var(--serious); font-weight:600; }
button.act.done { color:var(--text-2); border-style:dashed; }
button.act:disabled { opacity:.5; cursor:default; }
#status { position:fixed; left:50%; bottom:16px; transform:translateX(-50%); max-width:min(640px,92vw); background:var(--text); color:var(--page); padding:9px 14px; border-radius:8px; font-size:13px; z-index:5; }
button.copy { font:inherit; font-size:12px; color:var(--text-2); background:none; border:1px solid var(--border); border-radius:5px; padding:1px 7px; cursor:pointer; }
.hero-num { font-size:48px; font-weight:600; line-height:1.1; }
.heroes { display:flex; flex-wrap:wrap; gap:8px 56px; align-items:flex-end; }
.hero-label { font-size:13px; color:var(--text-2); margin-bottom:2px; } .lead { font-size:15px; margin:6px 0 14px; }
.seg { display:flex; gap:2px; height:28px; } .seg > div { border-radius:4px; min-width:2px; color:#fff; font-size:12px; font-weight:500; line-height:28px; padding-left:8px; white-space:nowrap; overflow:visible; }
.seg > div:hover { opacity:.8; } .seg .free { background:var(--grid); color:var(--text); }
.legend { display:flex; gap:18px; flex-wrap:wrap; margin:8px 0 4px; font-size:13px; color:var(--text-2); }
.sw { width:10px; height:10px; border-radius:2px; display:inline-block; margin-right:6px; }
#tip { position:fixed; pointer-events:none; background:var(--text); color:var(--surface); padding:6px 9px; border-radius:6px; font-size:12px; z-index:9; max-width:280px; }
#tip b { display:block; font-size:13px; } .small { font-size:12px; color:var(--text-2); }
"""

JS = """
const tip = document.getElementById('tip');
function show(t, x, y) {
  tip.replaceChildren();
  const b = document.createElement('b'); b.textContent = t.dataset.v; tip.append(b);
  tip.append(document.createTextNode(t.dataset.l)); tip.hidden = false;
  const w = tip.offsetWidth;
  tip.style.left = Math.max(8, Math.min(x + 14, innerWidth - w - 8)) + 'px';
  tip.style.top = Math.max(8, y - 46) + 'px';
}
document.addEventListener('pointermove', ev => {
  const t = ev.target.closest && ev.target.closest('[data-v]');
  if (t) show(t, ev.clientX, ev.clientY); else tip.hidden = true;
});
document.addEventListener('focusin', ev => {
  const t = ev.target.closest && ev.target.closest('[data-v]');
  if (t) { const r = t.getBoundingClientRect(); show(t, r.left + r.width / 2, r.top); }
});
document.addEventListener('focusout', () => { tip.hidden = true; });
document.addEventListener('click', ev => {
  const b = ev.target.closest && ev.target.closest('button.copy');
  if (!b) return;
  navigator.clipboard.writeText(b.dataset.copy).then(() => { b.textContent = 'Copied'; setTimeout(() => b.textContent = 'Copy', 1200); });
});
"""

LIVE_JS = """
const TOKEN = document.body.dataset.token, statusBar = document.getElementById('status');
async function api(path, body) {
  const r = await fetch(path, {method: 'POST', body: JSON.stringify(body),
    headers: {'Content-Type': 'application/json', 'X-Mailclean-Token': TOKEN}});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('Request failed (' + r.status + ')'));
  return j;
}
function say(text) { statusBar.textContent = text; statusBar.hidden = !text; }
function idle(b) { clearTimeout(b._t); b.dataset.state = 'idle'; b.classList.remove('armed', 'done'); b.textContent = b.dataset.label; }
function planButton(b) { return b.closest('.card').querySelector('button.act.all'); }
function adjust(b, delta) {
  const all = planButton(b);
  if (all && all !== b) all.dataset.n = Math.max(0, Number(all.dataset.n) + delta);
}
document.addEventListener('click', async ev => {
  const b = ev.target.closest && ev.target.closest('button.act');
  if (!b || b.disabled) return;
  const state = b.dataset.state || 'idle';
  if (state === 'idle') {
    b.dataset.state = 'confirm'; b.classList.add('armed');
    b.textContent = 'Move ' + Number(b.dataset.n).toLocaleString() + ' to Trash?';
    b._t = setTimeout(() => idle(b), 6000);
    return;
  }
  clearTimeout(b._t); b.disabled = true; say('');
  try {
    if (state === 'confirm') {
      b.textContent = 'Working...';
      const body = {plan: b.dataset.plan, scope: b.dataset.scope};
      if (b.dataset.scope === 'sender') body.sender = b.dataset.sender ?? '';
      if (b.dataset.scope === 'message') body.id = b.dataset.id ?? '';
      const j = await api('/api/trash', body);
      b.dataset.run = j.run_id; b.dataset.moved = j.n; b.dataset.state = 'done';
      b.classList.remove('armed'); b.classList.add('done');
      b.textContent = 'In Trash (' + j.n.toLocaleString() + ') · Undo';
      adjust(b, -j.n);
      if (b.classList.contains('all')) b.closest('.card').querySelectorAll('button.act:not(.all)').forEach(x => { if (x.dataset.state !== 'done') x.disabled = true; });
      say('Moved ' + j.n.toLocaleString() + ' messages (' + j.size + ') to Gmail Trash. Space is freed when Trash is emptied.');
    } else {
      b.textContent = 'Restoring...';
      const j = await api('/api/undo', {run_id: b.dataset.run});
      adjust(b, j.n);
      if (b.classList.contains('all')) b.closest('.card').querySelectorAll('button.act:not(.all)').forEach(x => { x.disabled = false; });
      idle(b);
      say('Restored ' + j.n.toLocaleString() + ' messages from Trash.');
    }
  } catch (err) {
    if (state === 'confirm') idle(b); else b.textContent = 'In Trash (' + Number(b.dataset.moved).toLocaleString() + ') · Undo';
    say(err.message);
  }
  b.disabled = false;
});
"""


def _ticks(max_value):
    unit, scale = next(((u, s) for u, s in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)) if max_value >= s), ("B", 1))
    raw = max(max_value / scale, 1e-9) / 4
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    count = math.ceil(max_value / scale / step)
    return [(i * step * scale, f"{i * step:g} {unit}") for i in range(count + 1)]


def columns(items, label_every=1):
    """items: [(label, bytes, tooltip_detail)]. One series, so no legend."""
    W, H, left, right, top, bottom = 720, 230, 58, 8, 12, 26
    ticks = _ticks(max((v for _, v, _ in items), default=0) or 1)
    top_value = ticks[-1][0]
    plot_h = H - top - bottom
    slot = (W - left - right) / max(len(items), 1)
    bw = max(2.0, min(24.0, slot - 2))
    out = [f'<svg viewBox="0 0 {W} {H}" role="img">']
    for value, text in ticks:
        y = top + plot_h * (1 - value / top_value)
        cls = "axis" if value == 0 else "gridline"
        out.append(f'<line class="{cls}" x1="{left}" x2="{W - right}" y1="{y:.1f}" y2="{y:.1f}"/>')
        out.append(f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end">{e(text)}</text>')
    base = top + plot_h
    for i, (label, value, detail) in enumerate(items):
        cx = left + slot * (i + 0.5)
        h = plot_h * value / top_value
        x, y, r = cx - bw / 2, base - h, min(4.0, bw / 2, h)
        out.append(f'<rect class="hit" tabindex="0" x="{cx - slot / 2:.1f}" y="{top}" width="{slot:.1f}" '
                   f'height="{plot_h}" data-v="{e(fmt_bytes(value))}" data-l="{e(detail)}"/>')
        if h > 0:
            out.append(f'<path class="bar" pointer-events="none" d="M{x:.1f},{base} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} '
                       f'H{x + bw - r:.1f} Q{x + bw:.1f},{y:.1f} {x + bw:.1f},{y + r:.1f} V{base} Z"/>')
        if i % label_every == 0:
            out.append(f'<text x="{cx:.1f}" y="{H - 8}" text-anchor="middle">{e(str(label))}</text>')
    out.append("</svg>")
    return "".join(out)


def hbars(items):
    """items: [(label, bytes, tooltip_detail)]; value printed at the bar tip."""
    top = max((v for _, v, _ in items), default=0) or 1
    rows = []
    for label, value, detail in items:
        rows.append(f'<div class="hrow" tabindex="0" data-v="{e(fmt_bytes(value))}" data-l="{e(detail)}">'
                    f'<span class="lab">{e(label)}</span>'
                    f'<span class="trk"><div class="fill" style="width:{100 * value / top:.2f}%"></div></span>'
                    f'<span class="val">{fmt_bytes(value)}</span></div>')
    return f'<div class="hbars">{"".join(rows)}</div>'


def table(headers, rows, numeric=()):
    head = "".join(f'<th class="{"num" if i in numeric else ""}">{e(h)}</th>' for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f'<td class="{"num" if i in numeric else ""}">{c}</td>'
                                    for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def data_table(headers, rows):
    return f"<details><summary>Show data</summary>{table(headers, rows, numeric=range(1, len(headers)))}</details>"


def _gmail(email, fragment):
    return f"https://mail.google.com/mail/?authuser={quote(email)}#{fragment}"


def _link(url, text):
    return f'<a href="{e(url, quote=True)}" target="_blank" rel="noopener noreferrer">{e(text)}</a>'


def _cmd(text):
    return f'<code>{e(text)}</code> <button class="copy" data-copy="{e(text, quote=True)}">Copy</button>'


def _sender_cell(s_or_addr, name=""):
    addr = getattr(s_or_addr, "addr", s_or_addr)
    name = getattr(s_or_addr, "name", name)
    return f'{e(name)}<div class="small">{e(addr)}</div>' if name else e(addr)


def _act(plan, n, label="Trash", sender=None, mid=None, extra=""):
    if sender is not None:
        target = f' data-scope="sender" data-sender="{e(sender, quote=True)}"'
    elif mid is not None:
        target = f' data-scope="message" data-id="{e(mid, quote=True)}"'
    else:
        target = ' data-scope="all"'
    return (f'<button class="act{extra}" data-plan="{plan.key}"{target} data-n="{n}" '
            f'data-label="{e(label, quote=True)}">{e(label)}</button>')


def _plan_card(plan, a, live=False):
    senders, email = a["senders"], a["email"]
    count = len(plan.messages)
    badge = (f'<span class="badge"><span class="dot {plan.tier}"></span>{TIER_ICON[plan.tier]} '
             f'{TIERS[plan.tier]}</span>')
    parts = [f'<div class="card"><div class="plan-head"><div><h3>{e(plan.title)}{badge}</h3>'
             f'<div class="sub">{e(plan.why)}</div></div>'
             f'<div class="plan-size">{fmt_bytes(plan.bytes)} <span class="small">in {count:,} messages</span></div></div>']
    if not count:
        return parts[0] + '<p class="note">Nothing here right now.</p></div>'
    if plan.key in ("large-old", "duplicates"):  # judged message by message
        rows = [[fmt_date(m["internal_date"]), _sender_cell(m["from_addr"], m["from_name"]),
                 _link(_gmail(email, "all/" + m["thread_id"]), m["subject"] or "(no subject)"),
                 fmt_bytes(m["size"])] + ([_act(plan, 1, mid=m["id"])] if live else [])
                for m in plan.messages[:30]]
        detail = table(["Date", "From", "Subject (opens in Gmail)", "Size"] + ([""] if live else []), rows, numeric=(3,))
        label = f"Largest {len(rows)} of {count:,} messages"
    else:
        rows = []
        for addr, size, n in plan.by_sender()[:30]:
            s = senders[addr]
            unsub = _link(s.unsub, "Unsubscribe") if s.unsub else ""
            rows.append([_sender_cell(s), f"{n:,}", fmt_bytes(size), f"{s.read_ratio:.0%}", fmt_date(s.last), unsub]
                        + ([_act(plan, n, sender=addr)] if live else []))
        detail = table(["Sender", "Messages", "Size", "Opened", "Last mail", ""] + ([""] if live else []), rows,
                       numeric=(1, 2, 3))
        label = f"Top {len(rows)} of {len(plan.by_sender()):,} senders"
    parts.append(f"<details{' open' if live else ''}><summary>{label}</summary>{detail}</details>")
    cmds = f'Inspect: {_cmd("./mailclean show " + plan.key)} &nbsp; Move to Trash: {_cmd("./mailclean trash " + plan.key)}'
    if live:
        cmds = _act(plan, count, label=f"Trash all {count:,} in this group", extra=" all")
    if plan.query:
        cmds += " &nbsp; " + _link(_gmail(email, "search/" + quote(plan.query)), "Similar search in Gmail")
    parts.append(f'<div class="cmds">{cmds}</div></div>')
    return "".join(parts)


def _storage_card(o, a):
    """Account-wide storage: how full, how long it lasts, how much to free, and where from."""
    from .storage import fmt_runway

    parts = ['<h2>Google storage</h2><div class="card">']
    if not o["limit"]:
        parts.append(f'<div class="hero-num">{fmt_bytes(o["usage"])} used</div>'
                     '<p class="lead">Google reports no fixed limit for this account.</p>')
    else:
        basis = ("measured across Drive, Gmail and Photos" if o["measured_all"] else
                 "based on mail only for now; Drive and Photos growth is measured after two weeks of scans, "
                 "so the real pace is probably faster")
        parts.append(
            f'<div class="heroes"><div><div class="hero-label">Free space</div>'
            f'<div class="hero-num">{fmt_bytes(o["free"])}</div></div>'
            f'<div><div class="hero-label">Time until it runs out</div>'
            f'<div class="hero-num">{e(fmt_runway(o["runway_months"]))}</div></div></div>'
            f'<p class="lead">{fmt_bytes(o["usage"])} of {fmt_bytes(o["limit"])} used. You add about '
            f'{fmt_bytes(o["rate"])} a month ({basis}).</p>')
    whole = o["limit"] or o["usage"] or 1
    segments = [("Drive", o["drive"], "var(--series)"), ("Gmail", o["gmail"], "var(--series-2)"),
                ("Photos and other", o["other"], "var(--series-3)")]
    blocks, legend = [], []
    for name, size, color in segments:
        share = size / whole
        label = f"{share:.0%}" if share >= 0.06 else ""
        if size:
            blocks.append(f'<div tabindex="0" style="width:{share * 100:.2f}%;background:{color}" '
                          f'data-v="{fmt_bytes(size)}" data-l="{name}, {share:.0%} of your storage">{label}</div>')
        legend.append(f'<span><span class="sw" style="background:{color}"></span>{name} {fmt_bytes(size)}</span>')
    if o["limit"]:
        blocks.append(f'<div class="free" tabindex="0" style="flex:1" data-v="{fmt_bytes(o["free"])}" data-l="Free"></div>')
        legend.append(f'<span><span class="sw" style="background:var(--grid)"></span>Free {fmt_bytes(o["free"])}</span>')
    parts.append(f'<div class="seg">{"".join(blocks)}</div><div class="legend">{"".join(legend)}</div>'
                 '<p class="note">Gmail is the size of the mail indexed here; "Photos and other" is what remains '
                 'after Drive and Gmail.</p>')

    easy = o["easy_total"]
    mail_auto = a["reclaimable"]
    if o["targets"]:
        rows = []
        for months, need in o["targets"]:
            if not need:
                verdict = "Already covered"
            elif need <= mail_auto:
                verdict = "Covered by the safe and likely-safe mail below"
            elif need <= easy:
                verdict = "Covered by mail plus emptying the trash folders"
            else:
                verdict = f"Mail and trash cover {fmt_bytes(easy)}; the other {fmt_bytes(need - easy)} must come from Drive or Photos"
            rows.append([f"{months} months", fmt_bytes(need) if need else "nothing", verdict])
        parts.append("<br><h3>How much to delete</h3>"
                     + table(["To be safe for", "Free up", "Where that can come from"], rows, numeric=(1,)))
    parts.append("<br><h3>What is available</h3>"
                 + table(["Source", "Size"], [[e(label), fmt_bytes(size)] for label, size in o["sources"]]
                         + [["<b>Total without touching Drive files or Photos</b>", f"<b>{fmt_bytes(easy)}</b>"]],
                         numeric=(1,))
                 + '<p class="note">Deleted mail frees space only once the Gmail Trash is emptied. For Photos and a '
                 "cross-service view, Google's own tool is "
                 + _link("https://one.google.com/storage/management", "one.google.com/storage/management") + ".</p>")
    if o["files"]:
        rows = [[_link(f["link"], f["name"] or "(untitled)") if f["link"].startswith("https://") else e(f["name"]),
                 e(f["mime"].rsplit("/", 1)[-1].replace("vnd.google-apps.", "Google ")), e(f["modified"]),
                 e(f["viewed"] or "never"), fmt_bytes(f["size"])] for f in o["files"][:50]]
        total = sum(f["size"] for f in o["files"][:50])
        parts.append(f"<details><summary>Largest {len(rows)} files you own in Drive ({fmt_bytes(total)})</summary>"
                     + table(["File (opens in Drive)", "Type", "Modified", "Last opened by you", "Size"], rows,
                             numeric=(4,)) + "</details>")
    parts.append("</div>")
    return "".join(parts)


def render(a, cfg, scans=(), outlook=None, live_token=None, csp_nonce=None) -> str:
    """live_token: set when the page is served by `mailclean serve`, which adds working Trash buttons."""
    is_live = bool(live_token)
    live = a["live_bytes"] or 1
    review = a["tier_bytes"].get("review", 0)
    growth_year = a["growth_per_month"] * 12
    quota_foot = "all mail, excluding Trash and Spam"
    storage_card = _storage_card(outlook, a) if outlook else (
        '<p class="note">Google storage (Drive + Gmail + Photos) has not been read yet. '
        'Run <code>./mailclean auth</code> then <code>./mailclean storage</code>.</p>')
    tiles = f"""
<div class="tiles">
  <div class="tile {'' if outlook else 'hero'}"><div class="label">Mail stored</div><div class="value">{fmt_bytes(a['live_bytes'])}</div><div class="foot">{quota_foot}</div></div>
  <div class="tile"><div class="label">Messages</div><div class="value">{a['live_n']:,}</div><div class="foot">{a['unread_share']:.0%} of received mail unread</div></div>
  <div class="tile"><div class="label">Can be freed</div><div class="value">{fmt_bytes(a['reclaimable'])}</div><div class="foot">{a['reclaimable'] / live:.0%} of your mail, safe + likely safe</div></div>
  <div class="tile"><div class="label">Worth reviewing</div><div class="value">{fmt_bytes(review)}</div><div class="foot">large or duplicate, your call</div></div>
  <div class="tile"><div class="label">Growth</div><div class="value">{fmt_bytes(growth_year)}</div><div class="foot">per year at the last 12 months' pace</div></div>
</div>"""

    plans = "".join(_plan_card(p, a, is_live) for p in a["plans"])
    how = ("Buttons move mail to Gmail's Trash after a second click to confirm; each one turns into an Undo."
           if is_live else
           '"Move to Trash" is undoable for 30 days with <code>./mailclean undo</code>. '
           "For Trash buttons on this page, run <code>./mailclean serve</code>.")
    body_attr = f' data-token="{e(live_token, quote=True)}"' if is_live else ""
    live_js = LIVE_JS if is_live else ""
    held = ""
    if a["held_back"]:
        rows = [[e(reason), f"{n:,}", fmt_bytes(b)] for reason, b, n in a["held_back"]]
        held = ('<div class="card"><h3>Held back on purpose</h3><div class="sub">Mail that matched a rule above but '
                'was kept out of the suggestions.</div>'
                + table(["Why it was kept", "Messages", "Size"], rows, numeric=(1, 2)) + "</div>")
    caveat = ""
    if not a["unread_signal"]:
        caveat = ('<p class="note">Almost all of your received mail is unread, so "unread" says nothing about a '
                  'sender. "Senders you never open" is switched off; the other groups do not depend on it.</p>')

    years = [(str(y), b, f"{y}: {n:,} messages") for y, b, n in a["by_year"]]
    months = [(label[2:], b, f"{label}: {n:,} messages") for label, b, n in a["monthly"]]
    cats = [(c.title(), b, f"{c.title()}: {n:,} messages, {b / live:.0%} of mail") for c, b, n in a["by_category"]]
    sizes = [(label, b, f"{label}: {n:,} messages, {b / live:.0%} of mail") for label, b, n in a["by_size"]]
    trends = f"""
<div class="card"><h3>Storage by year received</h3><div class="sub">How much of today's mailbox each year still holds.</div>
{columns(years, label_every=max(1, math.ceil(len(years) / 14)))}
{data_table(["Year", "Size", "Messages"], [[y, fmt_bytes(b), f"{n:,}"] for y, b, n in a["by_year"]])}</div>
<div class="card"><h3>Monthly intake, last 36 months</h3><div class="sub">Size of mail received each month that is still stored. The current month is partial.</div>
{columns(months, label_every=6)}
{data_table(["Month", "Size", "Messages"], [[m, fmt_bytes(b), f"{n:,}"] for m, b, n in a["monthly"]])}</div>
<div class="grid2">
  <div class="card"><h3>By category</h3><div class="sub">Gmail's own tabs, plus mail you sent.</div><br>{hbars(cats)}</div>
  <div class="card"><h3>By message size</h3><div class="sub">{a['attachment_bytes'] / live:.0%} of your storage is mail with attachments.</div><br>{hbars(sizes)}
  {data_table(["Size class", "Size", "Messages"], [[l, fmt_bytes(b), f"{n:,}"] for l, b, n in a["by_size"]])}</div>
</div>"""

    sender_rows = []
    for s in a["top_senders"]:
        kind = "you write to them" if s.contact else "bulk" if s.bulk else "automated" if s.machine else ""
        sender_rows.append([_sender_cell(s), e(kind), f"{s.n:,}", fmt_bytes(s.bytes), f"{s.read_ratio:.0%}",
                            fmt_date(s.last), fmt_bytes(s.suggested_bytes) if s.suggested_bytes else ""])
    senders = table(["Sender", "Kind", "Messages", "Size", "Opened", "Last mail", "Suggested"], sender_rows,
                    numeric=(2, 3, 4, 6))
    largest = table(["Date", "From", "Subject (opens in Gmail)", "Size"],
                    [[fmt_date(m["internal_date"]), _sender_cell(m["from_addr"], m["from_name"]),
                      _link(_gmail(a["email"], "all/" + m["thread_id"]), m["subject"] or "(no subject)"),
                      fmt_bytes(m["size"])] for m in a["largest"]], numeric=(3,))

    bin_note = ""
    if a["trash"][0] or a["spam"][0]:
        bin_note = (f'<p class="note">Trash holds {fmt_bytes(a["trash"][0])} and Spam {fmt_bytes(a["spam"][0])}. '
                    'Both still count against your storage until Gmail empties them (30 days) or you empty them yourself.</p>')
    history = ""
    if len(scans) > 1:
        history = "<h2>Scan history</h2><div class='card'>" + table(
            ["Scanned", "Messages", "Size", "New", "Deleted"],
            [[fmt_date(s["finished_at"]), f"{s['messages']:,}", fmt_bytes(s["bytes"]), f"{s['added']:,}",
              f"{s['removed']:,}"] for s in scans], numeric=(1, 2, 3, 4)) + "</div>"

    script_attr = f' nonce="{e(csp_nonce, quote=True)}"' if csp_nonce else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Email Cleaner report</title>
<style>{CSS}</style></head><body{body_attr}><main>
<h1>Email Cleaner</h1><div class="sub">{e(a['email'])} · scanned {fmt_date(a['now_ms'])}</div>
{storage_card}
<h2>Mail</h2>
{tiles}{bin_note}
<h2>What to delete</h2>
<p class="sub">Each message appears in one group only, so the sizes add up. {how}</p>
{caveat}{plans}{held}
<h2>Usage and trends</h2>{trends}
<h2>Who fills your mailbox</h2><div class="card">{senders}</div>
<h2>Largest messages</h2><div class="card">{largest}</div>
{history}
</main><div id="tip" hidden></div><div id="status" role="status" hidden></div><script{script_attr}>{JS}{live_js}</script></body></html>"""
