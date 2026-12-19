"""Subscriptions page (/subscriptions, next to Transactions): every recurring charge, found from the transactions.

Server-rendered and JavaScript-free, in the Buckets look: three tiles (active · a month · a year), one card per active
subscription (name, price and how often, next charge, account, your note), a fold of other recurring charges (rent,
gym, phone… whatever is not a subscription), a fold of subscriptions that seem to have stopped in the last 6 months,
and a short how-it-works. A card's Manage drawer names or describes it and says whether it is a subscription; that is
one small POST to /subscriptions (the server checks the page token, or session + exact origin + CSRF on the host),
stored per merchant series in `subscription_labels`. Detection itself: tx_recurring (read time, nothing stored).
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from html import escape
from urllib.parse import parse_qsl, urlencode

from transactions import period_snapshot
from tx_categories import default_emoji
from tx_money import fmt
from tx_recurring import (KINDS, NAME_MAX, NOTE_MAX, SUBSCRIPTIONS, Recurring, guessed_name, known_name, label_of,
                          load_labels, load_series, save_label)

PATH = "/subscriptions"
HISTORY_DAYS = 400          # a yearly charge needs a year and a bit of history
CANCELLED_DAYS = 183        # "likely cancelled" looks back about 6 months
VIEWS = ("Household", "Young", "Nanami")
ERRORS = {"name": f"Names are up to {NAME_MAX} characters.", "note": f"Descriptions are up to {NOTE_MAX} characters.",
          "kind": "Pick whether this is a subscription.", "gone": "That charge is no longer recurring; reload the page."}
PER = {"weekly": "week", "every 2 weeks": "2 weeks", "monthly": "month", "quarterly": "quarter", "yearly": "year"}


class Problem(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass
class Item:
    series: object
    row: dict                   # its latest charge in this view (account, owner, category)
    name: str
    named: bool                 # you named it, or it is a well-known service
    note: str
    kind: str                   # your choice: auto / sub / other
    is_sub: bool
    active: bool

    @property
    def anchor(self):
        return self.series.rows[-1][2]


def _emoji(i):
    category = i.row["category"]
    return default_emoji(category) if category else ("📺" if i.is_sub else "🔁")


def _day(d, today):
    return f"{d:%b} {d.day}" + ("" if d.year == today.year else f", {d.year}")


def gather(db, view, today, *, household_matching=True):
    """Items for every series with a charge in this view over the last ~13 months (transfers left out)."""
    recurring = Recurring(load_series(db))
    snap = period_snapshot(db, today - timedelta(days=HISTORY_DAYS), today + timedelta(days=1), view,
                           household_matching=household_matching, recurring=recurring)
    labels, items, seen = load_labels(db), [], set()
    for r in snap.rows:                                  # newest first: the first row met is the latest charge
        s = r["recurring"]
        if not s or r["pending"] or id(s) in seen:
            continue
        seen.add(id(s))
        label = label_of(s, labels)
        _amount, name, note, kind = label or (None, "", "", "auto")
        known = known_name(s.name) or known_name(s.key[3])
        if kind == "auto":
            is_sub = (r["category"] or "").casefold() == SUBSCRIPTIONS.casefold() or bool(known)
        else:
            is_sub = kind == "sub"
        items.append(Item(s, r, name or guessed_name(s), bool(name or known), note, kind, is_sub, s.active(today)))
    items.sort(key=lambda i: (-i.series.monthly_cost, i.name.casefold()))
    return items


def _money(value, currency):
    return escape(fmt(value, currency))


def _sums(items, attr):
    by = {}
    for i in items:
        c = i.row["currency"]
        by[c] = by.get(c, Decimal(0)) + getattr(i.series, attr)
    return " + ".join(_money(v, c) for c, v in sorted(by.items())) or _money(0, "USD")


def _tiles(subs, others):
    count = len(subs)
    rises = sum(1 for i in subs if i.series.price_change > 0)
    extra = f'{len(others)} other recurring charge{"" if len(others) == 1 else "s"}'
    return ('<div class="stack-tiles">'
            f'<div class="stack-tile"><small>🔁 Active subscriptions</small><strong>{count}</strong>'
            f'<span class="stack-sub">{extra}</span></div>'
            f'<div class="stack-tile"><small>💸 A month</small><strong>{_sums(subs, "monthly_cost")}</strong>'
            '<span class="stack-sub">yearly ones spread over 12 months</span></div>'
            f'<div class="stack-tile"><small>📅 A year</small><strong>{_sums(subs, "yearly_cost")}</strong>'
            f'<span class="stack-sub">{f"▲ {rises} price rise" + ("" if rises == 1 else "s") if rises else "at today’s prices"}'
            '</span></div></div>')


def _link(view, **extra):
    query = {"view": view} if view != "Household" else {}
    query.update({k: v for k, v in extra.items() if v})
    return PATH + ("?" + urlencode(query) if query else "")


def _charges_href(i, view):
    return "/transactions?" + urlencode({"period": "1y", "view": view, "q": i.series.name[:100], "rec": "1"})


def _chips(chosen):
    options = (("auto", "🤖 Decide for me"), ("sub", "🔁 Subscription"), ("other", "🧾 Not a subscription"))
    return '<div class="bkt-chips" role="radiogroup" aria-label="Is this a subscription">' + "".join(
        f'<label class="bkt-chip"><input type="radio" name="kind" value="{value}"{" checked" if value == chosen else ""}>'
        f'<span>{text}</span></label>' for value, text in options) + '</div>'


def _manage(i, view, token, opened):
    s = i.series
    hidden = "".join(f'<input type="hidden" name="{k}" value="{escape(str(v))}">'
                     for k, v in (("token", token), ("view", view), ("action", "save"), ("row", i.anchor)))
    guess = guessed_name(s)
    return (f'<details class="bkt-drawer"{" open" if opened else ""}><summary>Manage</summary><div class="bkt-drawer-in">'
            f'<p class="bkt-note">Shows on your statement as “{escape(s.name)}”. '
            f'<a href="{escape(_charges_href(i, view))}">🧾 See its charges</a></p>'
            f'<form method="post" action="{PATH}" class="bkt-form">{hidden}'
            f'<label class="bkt-field"><span>Name</span><input type="text" name="name" maxlength="{NAME_MAX}" '
            f'value="{escape(i.name if i.name != guess else "")}" placeholder="{escape(guess)}" autocomplete="off"></label>'
            f'<label class="bkt-field"><span>What is it? (optional)</span><input type="text" name="note" maxlength="{NOTE_MAX}" '
            f'value="{escape(i.note)}" placeholder="e.g. Nanami’s 200 GB iCloud, family plan" autocomplete="off"></label>'
            f'<div class="bkt-field"><span>Subscription?</span>{_chips(i.kind)}</div>'
            '<button class="bkt-go">💾 Save</button></form></div></details>')


def _card(i, view, token, today, opened):
    s, r = i.series, i.row
    c = r["currency"]
    per = PER[s.cadence]
    side = (f'≈ {_money(s.monthly_cost, c)}/mo' if s.cadence in ("quarterly", "yearly")
            else f'{_money(s.yearly_cost, c)}/yr')
    meta = [f'📅 next ~{_day(s.next_date, today)}' if i.active else f'⏸️ last {_day(s.last_date, today)}',
            f'💳 {escape(r["nickname"])}', ("🤝 " if r["eff_owner"] == "Joint" else "👤 ") + escape(r["eff_owner"]),
            f'since {s.rows[0][0]:%b %Y} ({len(s.rows)} charges)']
    warn = ""
    if s.price_change:
        word = "Up" if s.price_change > 0 else "Down"
        warn = (f'<p class="{"bkt-warn" if s.price_change > 0 else "bkt-note"}">{"▲" if s.price_change > 0 else "▼"} '
                f'{word} from {_money(s.previous_amount, c)} on {_day(s.last_date, today)}</p>')
    note = f'<p class="sub-desc">{escape(i.note)}</p>' if i.note else ""
    hint = ("" if i.named or i.note else
            '<p class="bkt-note">✏️ Not sure what this is? Name it or describe it under Manage.</p>')
    return (f'<article class="bkt-card sub-card{"" if i.is_sub else " sub-other"}" id="sub-{i.anchor}">'
            f'<div class="bkt-head"><span class="bkt-emoji" aria-hidden="true">{escape(_emoji(i))}</span>'
            f'<h3>{escape(i.name)}</h3><span class="bkt-pill">🔁 {escape(s.cadence.capitalize())}</span></div>'
            f'<p class="bkt-amt"><strong>{_money(s.amount, c)}</strong> / {per}<span class="bkt-pct">{side}</span></p>'
            f'{note}<p class="bkt-meta">{" · ".join(meta)}</p>{warn}{hint}'
            f'{_manage(i, view, token, opened)}</article>')


def _grid(items, view, token, today, opened, empty=""):
    if not items:
        return empty
    return '<div class="bkt-grid">' + "".join(_card(i, view, token, today, i.anchor == opened) for i in items) + '</div>'


def _cancelled(items, view, token, today, opened):
    if not items:
        return ""
    rows = []
    for i in sorted(items, key=lambda i: i.series.last_date, reverse=True):
        s, c = i.series, i.row["currency"]
        rows.append(f'<li id="sub-{i.anchor}"><span>{escape(_emoji(i))} <strong>{escape(i.name)}</strong>'
                    f' · {_money(s.amount, c)}/{PER[s.cadence]} · last charged {_day(s.last_date, today)}'
                    f' · <small>saves ≈ {_money(s.yearly_cost, c)}/yr</small></span>'
                    f'<a class="button secondary" href="{escape(_charges_href(i, view))}">🧾 Charges</a></li>')
    return (f'<details class="stack-fold"{" open" if any(i.anchor == opened for i in items) else ""}>'
            f'<summary>🛑 Likely cancelled ({len(items)})</summary>'
            '<p class="bkt-note">Charged regularly, then stopped in the last 6 months: no charge since its due date. '
            'If one is still active (a card change, a paused plan), it comes back on its next charge.</p>'
            f'<ul class="bkt-done">{"".join(rows)}</ul></details>')


def info():
    return ('<details class="nw-info"><summary>ℹ️ How subscriptions are found</summary><ul>'
            '<li>From your synced transactions, nothing to set up: the same merchant on the same account, the same price '
            '(one price change allowed), at a regular gap. Weekly needs 4 charges, every 2 weeks, monthly and quarterly 3, '
            'yearly 2 at the exact same price. A new one shows up after that many charges.</li>'
            '<li>A well-known service (Netflix, Spotify, iCloud…) is named for you; anything else shows its statement '
            'name: rename or describe it under Manage. Your name and note stay with it, also after a price change.</li>'
            '<li>🔁 <strong>Subscriptions</strong> are the charges in the Subscriptions category or from a well-known '
            'service; everything else regular (rent, a gym, insurance) is under Other recurring charges. Manage moves '
            'one either way.</li>'
            '<li>💸 A month and 📅 A year add up the active subscriptions at their latest price; a yearly one counts '
            'a twelfth a month.</li>'
            '<li>🛑 <strong>Likely cancelled</strong>: a subscription whose charge is overdue (a monthly one gets a '
            'missed month of grace), with its last charge in the last 6 months.</li>'
            '<li>Transfers and card payments are never listed. Owners follow the account (or the transaction’s own '
            'owner).</li></ul></details>')


def _tabs(view, allowed_views):
    return ('<div class="top-bar bkt-top"><nav class="owner-tabs" aria-label="Whose subscriptions">' + "".join(
        f'<a href="{escape(_link(v))}"' + (' aria-current="page"' if v == view else "") + f'>{v}</a>'
        for v in VIEWS if v in allowed_views) + '</nav></div>')


def _params(query):
    pairs = parse_qsl(query or "", keep_blank_values=True)
    data = dict(pairs)
    if len(data) != len(pairs) or set(data) - {"view", "open", "error"}:
        raise Problem(400, "Invalid subscriptions link.")
    return data


def render(db, query, *, token, allowed_views, today):
    """The whole page body for GET /subscriptions. Caller owns the read snapshot and authorization."""
    data = _params(query)
    view = data.get("view", "Household")
    if view not in VIEWS:
        raise Problem(400, "Unknown account view.")
    if view not in allowed_views:
        raise Problem(403, "Account view not authorized.")
    opened = int(data["open"]) if data.get("open", "").isdigit() and len(data["open"]) < 19 else None
    error = ERRORS.get(data.get("error", ""))
    items = gather(db, view, today, household_matching="Household" in allowed_views)
    subs = [i for i in items if i.is_sub and i.active]
    others = [i for i in items if not i.is_sub and i.active]
    cutoff = today - timedelta(days=CANCELLED_DAYS)
    cancelled = [i for i in items if i.is_sub and not i.active and i.series.last_date >= cutoff]
    notice = f'<p class="notice" role="alert">{escape(error)}</p>' if error else ""
    empty = ('<p class="bkt-empty">🔁 No subscriptions found yet. They show up once a charge has repeated (3 monthly '
             'charges, 2 yearly). Something missing? Mark it under Other recurring charges.</p>')
    other_fold = ""
    if others:
        other_fold = (f'<details class="stack-fold"{" open" if any(i.anchor == opened for i in others) else ""}>'
                      f'<summary>🧾 Other recurring charges ({len(others)})</summary>'
                      '<p class="bkt-note">Regular charges that are not subscriptions: rent, a gym, insurance, a phone '
                      'bill. Open Manage to move one to Subscriptions.</p>'
                      + _grid(others, view, token, today, opened) + '</details>')
    return (_tabs(view, allowed_views) + notice
            + '<section class="bkt subs" aria-labelledby="subs-heading"><h2 id="subs-heading" class="sr">Subscriptions</h2>'
            + _tiles(subs, others) + _grid(subs, view, token, today, opened, empty) + other_fold
            + _cancelled(cancelled, view, token, today, opened) + info() + '</section>')


def post(db, data, *, allowed_views):
    """After the server's POST guards, inside the caller's BEGIN IMMEDIATE. Returns the 303 location."""
    view = data.get("view", "Household")
    if view not in VIEWS or view not in allowed_views:
        raise Problem(403, "Account view not authorized.")
    if data.get("action") != "save" or not data.get("row", "").isdigit() or len(data["row"]) > 18:
        raise Problem(400, "Unknown subscriptions action.")
    row = int(data["row"])
    series = Recurring(load_series(db)).by_row.get(row)
    if series is None:
        return _link(view, error="gone")
    kind = data.get("kind", "auto")
    if kind not in KINDS:
        return _link(view, open=row, error="kind") + f"#sub-{row}"
    for field_name, limit in (("name", NAME_MAX), ("note", NOTE_MAX)):
        value = " ".join(data.get(field_name, "").split())
        if len(value) > limit or not value.isprintable():
            return _link(view, open=row, error=field_name) + f"#sub-{row}"
    save_label(db, series, name=data.get("name", ""), note=data.get("note", ""), kind=kind)
    return _link(view, open=row) + f"#sub-{row}"
