"""Subscriptions page (/subscriptions, next to Transactions): every recurring charge, found from the transactions.

Server-rendered and JavaScript-free, laid out like the Transactions list: three tiles (active · a month · a year), category
chips (Streaming, Cloud & storage… your own list, guessed from the service and changeable), then one compact table
with a header row per category (count and cost a month) and one row per subscription (emoji, name, account and owner, how
often, price, cost a month, next charge, Edit). Folds hold other recurring charges (rent, gym, phone…), subscriptions
that seem to have stopped in the last 6 months, and a short how-it-works. Edit opens a drawer row under the charge: name,
description, category and whether it is a subscription; one small POST to /subscriptions (the server checks the page
token, or session + exact origin + CSRF on the host), stored per merchant series in `subscription_labels`. Detection
itself: tx_recurring (read time, nothing stored).
"""
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from html import escape
from urllib.parse import parse_qsl, urlencode

import subscriptions_chart
import subscriptions_credits
from tx_recurring import add_manual, delete_manual, load_manual
from transactions import period_snapshot
from tx_owners import PEOPLE
from tx_money import fmt
from tx_recurring import (CADENCE_OF, GROUP_EMOJI, GROUPS, KINDS, MANUAL_BASE, NAME_MAX, NOTE_MAX, SERVICE_EMOJI, SUBSCRIPTIONS, Recurring,
                          guess_group, guessed_name, known_name, label_of, load_labels, load_series, save_label)
from tx_recurring import _close, _same, charges_by_key, find_series, spending_rows

PATH = "/subscriptions"
HISTORY_DAYS = 400          # a yearly charge needs a year and a bit of history
CANCELLED_DAYS = 183        # "likely cancelled" looks back about 6 months
VIEWS = ("Household", "Young", "Nanami")
ERRORS = {"name": f"Names are up to {NAME_MAX} characters.", "note": f"Descriptions are up to {NOTE_MAX} characters.",
          "kind": "Pick whether this is a subscription.", "cancelled": "Pick a valid cancel date, or leave it empty.", "group": "Pick one of the listed categories.",
          "gone": "That charge is no longer recurring; reload the page.",
          "addname": "Give it a name (up to %d characters)." % NAME_MAX, "addamount": "Enter the price as a number, like 99.99.",
          "adddate": "Pick the date of its last charge (not in the future).", "addcard": "Pick the card it is charged to.",
          "addcadence": "Pick how often it charges."}
PER = {"weekly": "week", "every 2 weeks": "2 weeks", "monthly": "month", "quarterly": "quarter", "yearly": "year"}
COLUMNS = 7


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
    service: str                # the well-known service's name, or ''
    group: str                  # its category on this page: yours, else guessed
    group_set: bool = False     # you picked it
    charges: tuple = ()         # every charge at this merchant (date, amount, row_id), oldest first
    _today: object = None
    cancelled_on: object = None  # the day you said you cancelled it (a date), or None
    kept: bool = False           # you said you still pay for it (so it is never "likely cancelled")
    manual: bool = False         # added by hand (an annual one, say), not found from the transactions

    @property
    def charged_after_cancel(self):
        """Charges that still came more than 3 days after the day you cancelled (a bill already in flight is fine)."""
        if not self.cancelled_on:
            return []
        return [c for c in self.charges if c[0] > self.cancelled_on + timedelta(days=3)]

    @property
    def anchor(self):
        return self.series.rows[-1][2]

    @property
    def doubles(self):
        """Charges at this subscription's own price (to the cent or nearly) closer together than half a period: possible double
        payments. Returns [(earlier, later, amount)] over the last 13 months."""
        found, since = [], self._today - timedelta(days=HISTORY_DAYS)
        prices = {amount for _d, amount, _r in self.series.rows}       # Apple bills many things under one merchant name
        for a, b in zip(self.charges, self.charges[1:]):
            if (b[0] >= since and (b[0] - a[0]).days < self.series.period / 2 and _same(a[1], b[1])
                    and any(_same(b[1], price) for price in prices)):
                found.append((a[0], b[0], b[1]))
        return found

    @property
    def emoji(self):
        return SERVICE_EMOJI.get(self.service) or GROUP_EMOJI[self.group]


def _day(d, today):
    return f"{d:%b} {d.day}" + ("" if d.year == today.year else f", {d.year}")


def gather(db, view, today, *, household_matching=True):
    """Items for every series with a charge in this view over the last ~13 months (transfers left out)."""
    rows = spending_rows(db)
    recurring, by_key = Recurring(find_series(rows)), charges_by_key(rows)
    snap = period_snapshot(db, today - timedelta(days=HISTORY_DAYS), today + timedelta(days=1), view,
                           household_matching=household_matching, recurring=recurring)
    labels, items, seen = load_labels(db), [], set()
    for r in snap.rows:                                  # newest first: the first row met is the latest charge
        s = r["recurring"]
        if not s or r["pending"] or id(s) in seen:
            continue
        seen.add(id(s))
        label = label_of(s, labels)
        _amount, name, note, kind, group, cancelled, still = label or (None, "", "", "auto", "", "", False)
        cancelled_on = date.fromisoformat(cancelled) if cancelled else None
        kept = bool(still) and not cancelled_on
        service = known_name(s.name) or known_name(s.key[3])
        if kind == "auto":
            is_sub = (r["category"] or "").casefold() == SUBSCRIPTIONS.casefold() or bool(service)
        else:
            is_sub = kind == "sub"
        chosen = group in GROUP_EMOJI
        group = group if chosen else guess_group(service, r["category"])
        items.append(Item(s, r, name or guessed_name(s), bool(name or service), note, kind, is_sub,
                          (s.active(today) or kept) and not cancelled_on, service, group, chosen,
                          tuple(by_key.get(s.key, ())), today, cancelled_on, kept))
    items = merge_continuing(items + manual_items(db, view, today, items, labels))
    items.sort(key=lambda i: (-i.series.monthly_cost, i.name.casefold()))
    return items


def manual_items(db, view, today, found, labels):
    """Items for the subscriptions added by hand, in this view. One is dropped once the transactions show it themselves:
    a detected series on the same card at the same price with a charge within 5 days of the date you gave."""
    out = []
    for series, row in load_manual(db):
        if view != "Household" and row["owner"] not in (view, "Joint"):
            continue
        last, amount = series.last_date, series.amount
        if any(f.series.key[0] == series.key[0] and _same(f.series.amount, amount)
               and any(abs((d - last).days) <= 5 for d, _a, _r in f.series.rows) for f in found):
            continue
        label = label_of(series, labels)
        _a, name, note, kind, group, cancelled, still = label or (None, "", "", "auto", "", "", False)
        cancelled_on = date.fromisoformat(cancelled) if cancelled else None
        kept = bool(still) and not cancelled_on
        service = known_name(row["name"])
        chosen = group in GROUP_EMOJI or row["grp"] in GROUP_EMOJI
        group = group if group in GROUP_EMOJI else row["grp"] if row["grp"] in GROUP_EMOJI else guess_group(service, "")
        shown = {"currency": row["currency"], "category": "", "nickname": row["nickname"], "eff_owner": row["owner"]}
        out.append(Item(series, shown, name or row["name"], True, note or row["note"], kind, kind != "other",
                        (series.active(today) or kept) and not cancelled_on, service, group, chosen, tuple(series.rows), today,
                        cancelled_on, kept, True))
    return out


CONTINUES = Decimal("0.05")     # a bill that moves a few percent (cents of tax, one dip) is still the same one


def merge_continuing(items):
    """One subscription whose statement text changed (PayPal *Netflix, then Netflix) is two series that never overlap.
    When the same known service on the same card and currency, at the same price, picks up within two periods after
    an earlier series stopped, they are one subscription: the earlier one's charges join the later one's. "Same price"
    here is within 5%, because a bill that wobbles by cents (or dips once) splits into two series on its own."""
    items = list(items)
    merged = True
    while merged:
        merged = False
        for a in items:
            if not a.service:
                continue
            for b in items:
                if (b is a or b.service != a.service or b.series.key[0] != a.series.key[0]
                        or b.series.key[2] != a.series.key[2]
                        or not _close(a.series.amount, b.series.amount, CONTINUES)):
                    continue
                gap = (b.series.rows[0][0] - a.series.last_date).days
                if 0 < gap <= 2 * a.series.period + a.series.tolerance + 5:
                    b.kept = b.kept or a.kept                                    # what you said about the earlier one holds
                    b.note = b.note or a.note
                    seen = {c[2] for c in b.charges}
                    b.series = replace(b.series, rows=a.series.rows + b.series.rows)
                    b.charges = tuple(sorted(b.charges + tuple(c for c in a.charges if c[2] not in seen),
                                             key=lambda c: (c[0], c[2])))
                    items.remove(a)
                    merged = True
                    break
            if merged:
                break
    return items


def _money(value, currency):
    return escape(fmt(value, currency))


def _sums(items, attr):
    by = {}
    for i in items:
        c = i.row["currency"]
        by[c] = by.get(c, Decimal(0)) + getattr(i.series, attr)
    return " + ".join(_money(v, c) for c, v in sorted(by.items())) or _money(0, "USD")


def _after_credits(subs, offsets):
    """'after credits ≈ $X' for the month tile when a credit pays for part of the subscriptions, else ''."""
    if not offsets:
        return ""
    by = {}
    for i in subs:
        by[i.row["currency"]] = by.get(i.row["currency"], Decimal(0)) + i.series.monthly_cost
    parts = [_money(by.get(c, Decimal(0)) - v, c) for c, v in sorted(offsets.items()) if v]
    return f"≈ {' + '.join(parts)} after credits" if parts else ""


def _tiles(subs, others, offsets=None):
    count = len(subs)
    rises = sum(1 for i in subs if i.series.price_change > 0)
    extra = f'{len(others)} other recurring charge{"" if len(others) == 1 else "s"}'
    return ('<div class="stack-tiles">'
            f'<div class="stack-tile"><small>🔁 Active subscriptions</small><strong>{count}</strong>'
            f'<span class="stack-sub">{extra}</span></div>'
            f'<div class="stack-tile"><small>💸 A month</small><strong>{_sums(subs, "monthly_cost")}</strong>'
            f'<span class="stack-sub">{_after_credits(subs, offsets) or "yearly ones spread over 12 months"}</span></div>'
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


def _group_select(i):
    guess = guess_group(i.service, i.row["category"])
    options = (f'<option value=""{"" if i.group_set else " selected"}>🤖 Decide for me ({escape(guess)})</option>'
               + "".join(f'<option value="{escape(g)}"{" selected" if i.group_set and g == i.group else ""}>{e} {escape(g)}'
                         '</option>' for g, e in GROUPS))
    return f'<select name="group" aria-label="Category">{options}</select>'


def _span(first, last):
    """'2 years 3 months' between two dates (at least 1 month)."""
    months = max(1, (last.year - first.year) * 12 + last.month - first.month)
    years, months = divmod(months, 12)
    return " ".join(x for x in (f"{years} year{'s' if years != 1 else ''}" if years else "",
                                f"{months} month{'s' if months != 1 else ''}" if months else "") if x)


HISTORY_ROWS = 12


def _history(i, today):
    """When each recent charge happened, the gap from the one before, and a flag on a possible double payment."""
    s, c = i.series, i.row["currency"]
    if i.manual:
        return (f'<p class="bkt-note">✋ <strong>Added by hand.</strong> Last charge {_day(s.last_date, today)} for {_money(s.amount, c)}; '
                f'the next is expected around {_day(s.next_date, today)}. When your transactions show a second charge, it is '
                'found automatically and this entry steps aside.</p>')
    in_pattern = {rid for _d, _a, rid in s.rows}
    paid = sum(a for _d, a, _r in s.rows)
    first = s.rows[0][0]
    doubled = {later for _earlier, later, _a in i.doubles}
    lines = []
    for n, (day, amount, rid) in enumerate(reversed(i.charges[-HISTORY_ROWS:])):
        index = len(i.charges) - 1 - n
        before = i.charges[index - 1][0] if index else None
        gap = f"{(day - before).days} days after the one before" if before else "first charge we have"
        flags = ""
        if day in doubled:
            flags += ' <span class="amt-out" title="Same price twice within less than half a period">⚠️ possible double charge</span>'
        if rid not in in_pattern:
            flags += ' <span class="acct-sub" title="At this merchant but not on its regular schedule">other charge</span>'
        lines.append(f'<tr><td>{day:%b} {day.day}, {day.year}</td><td class="num">{_money(amount, c)}</td>'
                     f'<td class="acct-sub">{gap}{flags}</td></tr>')
    more = len(i.charges) - HISTORY_ROWS
    return (f'<div class="sub-history"><p class="bkt-note"><strong>Paying for {_span(first, today)}</strong> '
            f'(since {first:%b %Y}) · {len(s.rows)} regular charges · ≈ {_money(paid, c)} paid in total</p>'
            '<table class="acct-table tx-table tx-compact sub-hist"><thead><tr><th>Charged</th><th class="num">Amount</th>'
            f'<th>Gap</th></tr></thead><tbody>{"".join(lines)}</tbody></table>'
            + (f'<p class="acct-sub">Showing the latest {HISTORY_ROWS}; {more} earlier in the transactions.</p>' if more > 0 else "")
            + '</div>')


def _remove_form(i, view, cat, token, keep):
    """Only for a subscription added by hand: remove the entry (its name, note and cancel date go with it)."""
    if not i.manual:
        return ""
    hidden = "".join(f'<input type="hidden" name="{k}" value="{escape(str(v))}">'
                     for k, v in (("token", token), ("view", view), ("cat", cat), ("action", "delete"), ("row", i.anchor), *keep.items()))
    return (f'<form method="post" action="{PATH}" class="bkt-inline">{hidden}'
            '<button class="button secondary">🗑 Remove this entry</button></form>')


def _drawer(i, view, cat, token, today, keep):
    s = i.series
    hidden = "".join(f'<input type="hidden" name="{k}" value="{escape(str(v))}">'
                     for k, v in (("token", token), ("view", view), ("cat", cat), ("action", "save"), ("row", i.anchor),
                               *keep.items()))
    guess = guessed_name(s)
    return (f'<tr class="tx-drawer-row sub-drawer"><td colspan="{COLUMNS}"><div class="bkt-drawer-in">'
            + ('<p class="bkt-note">' if i.manual else f'<p class="bkt-note">Shows on your statement as “{escape(s.name)}”. ')
            + f'<a href="{escape(_charges_href(i, view))}">🧾 See its charges</a></p>{_history(i, today)}'
            f'<form method="post" action="{PATH}" class="bkt-form">{hidden}'
            f'<label class="bkt-field"><span>Name</span><input type="text" name="name" maxlength="{NAME_MAX}" '
            f'value="{escape(i.name if i.name != guess else "")}" placeholder="{escape(guess)}" autocomplete="off"></label>'
            f'<label class="bkt-field"><span>What is it? (optional)</span><input type="text" name="note" maxlength="{NOTE_MAX}" '
            f'value="{escape(i.note)}" placeholder="e.g. Nanami’s 200 GB iCloud, family plan" autocomplete="off"></label>'
            f'<label class="bkt-field"><span>Category</span>{_group_select(i)}</label>'
            f'<div class="bkt-field"><span>Subscription?</span>{_chips(i.kind)}</div>'
            f'<label class="bkt-chip sub-keep"><input type="checkbox" name="still_paying" value="1"{" checked" if i.kept else ""}>'
            '<span>✅ I still pay for this (keep it active even if no charge shows)</span></label>'
            '<label class="bkt-field"><span>I cancelled it on (leave empty if you still pay)</span>'
            f'<input type="date" name="cancelled_on" value="{i.cancelled_on.isoformat() if i.cancelled_on else ""}" '
            f'max="{(today + timedelta(days=366)).isoformat()}"></label>'
            '<button class="bkt-go">💾 Save</button></form>' + _remove_form(i, view, cat, token, keep) + '</div></td></tr>')


def _owner_pills(owner):
    """The Accounts / Transactions owner pills, read-only: Young and Nanami, lit for who pays (both lit = Joint)."""
    pills = "".join(f'<span class="pill-btn pill-static{" active" if owner in (p, "Joint") else ""}">{p}</span>' for p in PEOPLE)
    return f'<span class="inline-form owner-pills" title="Owner: {escape(owner)}" aria-label="Owner: {escape(owner)}">{pills}</span>'


def _row(i, view, cat, token, today, opened, keep, credit=""):
    s, r = i.series, i.row
    c = r["currency"]
    if i.cancelled_on:
        late = i.charged_after_cancel
        when = f'🛑 cancelled {_day(i.cancelled_on, today)}'
        if late:
            when += (f' <a class="amt-out" rel="nofollow" href="{escape(_link(view, cat=cat, open=i.anchor, **keep))}#sub-{i.anchor}" '
                     f'title="Charged again on {late[-1][0]:%b} {late[-1][0].day}, after you cancelled">'
                     '⚠️ still charged</a>')
    elif i.kept and s.next_date < today:
        when = (f'<span title="You said you still pay for it, but no charge came since {_day(s.last_date, today)}">'
                f'✅ kept · last {_day(s.last_date, today)}</span>')
    elif i.active:
        when = f'next ~{_day(s.next_date, today)}'
    else:
        when = f'<span title="No charge since its due date">last {_day(s.last_date, today)}</span>'
    change = ""
    if s.price_change:
        up = s.price_change > 0
        change = (f' <span class="{"amt-out" if up else "amt-in"}" title="Was {escape(fmt(s.previous_amount, c))} before '
                  f'{_day(s.last_date, today)}">{"▲" if up else "▼"}</span>')
    sub = escape(i.note) if i.note else escape(r["nickname"])
    owner = _owner_pills(r["eff_owner"])
    unsure = ('<span class="acct-sub" title="Added by hand">✋</span>' if i.manual else "" if i.named or i.note else
              ' <span class="acct-sub" title="Open Edit to name it or say what it is">✏️ name it?</span>')
    open_href = f'{_link(view, cat=cat, open=i.anchor, **keep)}#sub-{i.anchor}'
    close_href = f'{_link(view, cat=cat, **keep)}#sub-{i.anchor}'
    if opened:
        edit = f'<a class="sec-chip tx-edit" title="Close" href="{escape(close_href)}">Close</a>'
    else:
        edit = (f'<a class="sec-chip tx-edit" rel="nofollow" title="Charge history, name, category" '
                f'href="{escape(open_href)}">Edit</a>')
    doubles = i.doubles
    warn = ""
    if doubles:
        earlier, later, amount = doubles[-1]
        warn = (f' <a class="amt-out" rel="nofollow" href="{escape(open_href)}" title="Charged twice at {escape(fmt(amount, c))}: '
                f'{earlier:%b} {earlier.day} and {later:%b} {later.day}. Click for the history">⚠️ double charge?</a>')
    row = (f'<tr class="acct-row{"" if i.active else " tx-recur-off"}" id="sub-{i.anchor}">'
           f'<th scope="row" class="acct-cell"><div class="acct-info"><span class="acct-name">'
           f'<span class="tx-emoji" aria-hidden="true">{escape(i.emoji)}</span> '
           f'<a class="sub-name" rel="nofollow" href="{escape(close_href if opened else open_href)}" '
           f'title="Show when each charge happened">{escape(i.name)}</a>{warn}{unsure}{credit}</span>'
           f'<span class="acct-sub tx-acct" title="{escape(r["nickname"])} · statement name: {escape(s.name)}">{sub}</span></div></th>'
           f'<td class="owner-cell">{owner}</td>'
           f'<td class="cat-cell">{escape(s.cadence)}</td>'
           f'<td class="num" title="{escape(c)}">{_money(s.amount, c)}{change}</td>'
           f'<td class="num" title="Cost a month">{_money(s.monthly_cost, c)}</td>'
           f'<td class="date-cell">{when}</td>'
           f'<td class="act-cell">{edit}</td></tr>')
    return row + (_drawer(i, view, cat, token, today, keep) if opened else "")


def _table(items, view, cat, token, today, opened, keep, grouped=True, credits=None):
    """The Transactions-style table; with `grouped` a header row per category (in the page's category order)."""
    if not items:
        return ""
    head = ('<thead><tr><th>Subscription</th><th>Owner</th><th>How often</th><th class="num">Price</th>'
            '<th class="num">Per month</th><th>When</th><th><span class="sr">Edit</span></th></tr></thead>')
    body = []
    for group, emoji in GROUPS if grouped else ((None, ""),):
        part = [i for i in items if group is None or i.group == group]
        if not part:
            continue
        if group:
            gift = (credits or {}).get("groups", {}).get(group, "")
            body.append(f'<tr class="sub-group"><th colspan="{COLUMNS}" scope="colgroup">{emoji} {escape(group)}'
                        f' <span class="acct-sub">{len(part)} · {_sums(part, "monthly_cost")}/mo</span>{gift}</th></tr>')
        body.extend(_row(i, view, cat, token, today, i.anchor == opened, keep, (credits or {}).get("services", {}).get(i.service, "") if i.service else "") for i in part)
    return ('<div class="table-wrap tx-wrap"><table class="acct-table tx-table tx-compact sub-table">'
            + head + "<tbody>" + "".join(body) + "</tbody></table></div>")


def _chip_nav(items, view, cat, keep):
    """Category chips: All, then each category that has something, with how many."""
    counts = {g: sum(1 for i in items if i.group == g) for g, _e in GROUPS}
    links = [f'<a href="{escape(_link(view, **keep))}"{" aria-current=" + chr(34) + "page" + chr(34) if not cat else ""}>All</a>']
    links += [f'<a href="{escape(_link(view, cat=g, **keep))}"{" aria-current=" + chr(34) + "page" + chr(34) if g == cat else ""}>'
              f'{e} {escape(g)} <span class="acct-sub">{counts[g]}</span></a>' for g, e in GROUPS if counts[g] or g == cat]
    return f'<nav class="owner-tabs tx-tabs sub-cats" aria-label="Category">{"".join(links)}</nav>'


def _cancelled(items, view, cat, token, today, opened, keep):
    if not items:
        return ""
    items = sorted(items, key=lambda i: i.series.last_date, reverse=True)
    saved = _sums(items, "yearly_cost")
    return (f'<details class="stack-fold"{" open" if any(i.anchor == opened for i in items) else ""}>'
            f'<summary>🛑 Cancelled and likely cancelled ({len(items)})</summary>'
            '<p class="bkt-note">Ones you marked cancelled, and ones that were charged regularly and then stopped in the '
            'last 6 months: no charge since the due date. '
            f'If one is still active (a card change, a paused plan), it comes back on its next charge. '
            f'Together they were ≈ {saved} a year.</p>'
            + _table(items, view, cat, token, today, opened, keep, grouped=False) + '</details>')


def _credit_rows(programs, subs, today):
    """[(program, per_month, matched items, cost a month, offset)] for the credits that matter in this view."""
    out = []
    for program in programs:
        per_month = program.per_month(today)
        matched = [i for i in subs if i.row["currency"] == program.currency and program.applies_to(i)]
        cost = sum((i.series.monthly_cost for i in matched), Decimal(0))
        out.append((program, per_month, matched, cost, min(per_month, cost)))
    return out


def _credit_notes(rows):
    """Small notes for the list: on a category header and on a service's row."""
    groups, services = {}, {}
    for program, per_month, matched, cost, offset in rows:
        if not matched:
            continue
        c = program.currency
        text = f' <span class="acct-sub sub-credit" title="{escape(program.label)}">🎁 −{_money(per_month, c)}/mo credit</span>'
        if program.services:
            for name in program.services:
                services[name] = text
        else:
            for g in program.groups:
                if any(i.group == g for i in matched):
                    groups[g] = groups.get(g, "") + text
    return {"groups": groups, "services": services}


def _credits_fold(rows, today, cat):
    rows = [r for r in rows if r[2] or not cat]
    if not rows:
        return ""
    lines = []
    for program, per_month, matched, cost, offset in rows:
        c = program.currency
        if not matched:
            verdict = '<span class="acct-sub" title="No active subscription here matches this credit">nothing active to use it on</span>'
            pays, cost_cell = "–", "–"
        else:
            left = cost - per_month
            cost_cell = _money(cost, c)
            if left <= 0:
                extra = f" · {_money(-left, c)}/mo of credit left over" if left < 0 else ""
                verdict, pays = f'<span class="amt-in">✅ covered{extra}</span>', _money(0, c)
            else:
                pays, verdict = _money(left, c), '<span class="acct-sub">you pay the rest</span>'
        names = ", ".join(escape(i.name) for i in matched) or escape(", ".join(program.services or program.groups))
        last_day, last_amount = program.last
        lines.append(f'<tr><th scope="row" class="acct-cell"><span class="acct-name">🎁 {escape(program.label)}</span>'
                     f'<span class="acct-sub">last {_day(last_day, today)} · {_money(last_amount, c)}</span></th>'
                     f'<td class="num">{_money(per_month, c)}</td><td class="cat-cell">{names}</td>'
                     f'<td class="num">{cost_cell}</td><td class="num">{pays}</td><td>{verdict}</td></tr>')
    return ('<details class="stack-fold" open><summary>🎁 Credits back</summary>'
            '<p class="bkt-note">Card credits that pay for part of a subscription, set against what those subscriptions '
            'cost a month: a subscription fully covered is free, one only partly covered costs the rest. A monthly credit '
            'counts at its latest amount; an occasional one is spread over the year.</p>'
            '<div class="table-wrap tx-wrap"><table class="acct-table tx-table tx-compact sub-table"><thead><tr>'
            '<th>Credit</th><th class="num">Credit a month</th><th>Pays for</th><th class="num">They cost</th>'
            '<th class="num">You pay</th><th>Verdict</th></tr></thead><tbody>' + "".join(lines) + '</tbody></table></div></details>')


def _add_form(db, view, token, cat, keep, today):
    """The fold for adding a subscription by hand (an annual one that has only charged once, say)."""
    accounts = [r for r in db.execute("SELECT id, nickname, owner FROM accounts WHERE excluded=0 ORDER BY owner, nickname")
                if view == "Household" or r[2] in (view, "Joint")]
    if not accounts:
        return ""
    hidden = "".join(f'<input type="hidden" name="{k}" value="{escape(str(v))}">'
                     for k, v in (("token", token), ("view", view), ("cat", cat), ("action", "add"), *keep.items()))
    cards = "".join(f'<option value="{a[0]}">{escape(a[1])} · {escape(a[2])}</option>' for a in accounts)
    cadences = "".join(f'<option value="{k}"{" selected" if k == "yearly" else ""}>{k.capitalize()}</option>'
                       for k in ("yearly", "monthly", "quarterly", "every 2 weeks", "weekly"))
    groups = '<option value="">🤖 Decide for me</option>' + "".join(f'<option value="{escape(g)}">{e} {escape(g)}</option>' for g, e in GROUPS)
    return ('<details class="stack-fold" id="add"><summary>➕ Add a subscription by hand</summary>'
            '<p class="bkt-note">For one the dashboard cannot see yet, like an annual subscription that has only charged once. '
            'Enter it as it appears on your card; once your transactions show a second charge it is found automatically and '
            'this entry steps aside.</p>'
            f'<form method="post" action="{PATH}" class="bkt-form sub-add">{hidden}'
            f'<label class="bkt-field"><span>Name</span><input type="text" name="name" maxlength="{NAME_MAX}" required '
            'placeholder="e.g. NordVPN" autocomplete="off"></label>'
            '<div class="bkt-row"><label class="bkt-field"><span>Price</span><input type="text" name="amount" inputmode="decimal" '
            'required placeholder="99.99" autocomplete="off"></label>'
            f'<label class="bkt-field"><span>How often</span><select name="cadence">{cadences}</select></label></div>'
            '<div class="bkt-row"><label class="bkt-field"><span>Last charged on</span>'
            f'<input type="date" name="last_date" required max="{today.isoformat()}"></label>'
            f'<label class="bkt-field"><span>Charged to</span><select name="card" required>{cards}</select></label></div>'
            f'<label class="bkt-field"><span>Category</span><select name="group">{groups}</select></label>'
            f'<label class="bkt-field"><span>What is it? (optional)</span><input type="text" name="note" maxlength="{NOTE_MAX}" '
            'autocomplete="off"></label>'
            '<button class="bkt-go">➕ Add</button></form></details>')


def info():
    return ('<details class="nw-info"><summary>ℹ️ How subscriptions are found</summary><ul>'
            '<li>From your synced transactions, nothing to set up: the same merchant on the same account, the same price '
            '(one price change allowed), at a regular gap. Weekly needs 4 charges, every 2 weeks, monthly and quarterly 3, '
            'yearly 2 at the exact same price. A new one shows up after that many charges.</li>'
            '<li>A well-known service (Netflix, Spotify, iCloud…) is named for you; anything else shows its statement '
            'name: rename or describe it with Edit. Your name and note stay with it, also after a price change.</li>'
            '<li>🔁 <strong>Categories</strong> (Streaming, Cloud &amp; storage…) are guessed from the service and yours to change with Edit. <strong>Subscriptions</strong> are the charges in the Subscriptions category or from a well-known '
            'service; everything else regular (rent, a gym, insurance) is under Other recurring charges. Edit moves '
            'one either way.</li>'
            '<li>💸 A month and 📅 A year add up the active subscriptions at their latest price; a yearly one counts '
            'a twelfth a month.</li>'
            '<li>✅ A subscription that moved to new statement text (PayPal *Netflix, then Netflix) is one subscription, not two. One wrongly shown as likely cancelled can be kept with <em>I still pay for this</em> in Edit.</li><li>🛑 <strong>Cancelled</strong>: one you marked cancelled with Edit leaves the totals at once and warns if it is still charged. <strong>Likely cancelled</strong>: a subscription whose charge is overdue (a monthly one gets a '
            'missed month of grace), with its last charge in the last 6 months.</li>'
            '<li>Transfers and card payments are never listed. Owners follow the account (or the transaction’s own '
            'owner).</li></ul></details>')


def _tabs(view, allowed_views, keep):
    return ('<div class="top-bar bkt-top"><nav class="owner-tabs" aria-label="Whose subscriptions">' + "".join(
        f'<a href="{escape(_link(v, **keep))}"' + (' aria-current="page"' if v == view else "") + f'>{v}</a>'
        for v in VIEWS if v in allowed_views) + '</nav></div>')


def chart_options(data):
    """(range, ahead, other) from a query or form dict; Problem on anything unknown."""
    range_key = data.get("range", subscriptions_chart.DEFAULT_RANGE)
    ahead_key = data.get("ahead", subscriptions_chart.DEFAULT_AHEAD)
    other = data.get("other", "")
    mode = data.get("mode", subscriptions_chart.DEFAULT_MODE)
    if (range_key not in {k for k, _l, _m in subscriptions_chart.RANGES}
            or ahead_key not in {k for k, _l, _m in subscriptions_chart.AHEAD} or other not in ("", "1")
            or mode not in {k for k, _l in subscriptions_chart.MODES}):
        raise Problem(400, "Unknown chart option.")
    return range_key, ahead_key, other == "1", mode


def chart_keep(range_key, ahead_key, other_on, mode=subscriptions_chart.DEFAULT_MODE):
    """The chart settings that differ from the defaults, as link/form fields (so a click elsewhere keeps them)."""
    keep = {}
    if range_key != subscriptions_chart.DEFAULT_RANGE:
        keep["range"] = range_key
    if ahead_key != subscriptions_chart.DEFAULT_AHEAD:
        keep["ahead"] = ahead_key
    if other_on:
        keep["other"] = "1"
    if mode != subscriptions_chart.DEFAULT_MODE:
        keep["mode"] = mode
    return keep


def _params(query):
    pairs = parse_qsl(query or "", keep_blank_values=True)
    data = dict(pairs)
    if len(data) != len(pairs) or set(data) - {"view", "open", "error", "cat", "range", "ahead", "other", "mode"}:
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
    cat = data.get("cat", "")
    if cat and cat not in GROUP_EMOJI:
        raise Problem(400, "Unknown category.")
    range_key, ahead_key, other_on, mode = chart_options(data)
    keep = chart_keep(range_key, ahead_key, other_on, mode)
    opened = int(data["open"]) if data.get("open", "").isdigit() and len(data["open"]) < 19 else None
    error = ERRORS.get(data.get("error", ""))
    everything = gather(db, view, today, household_matching="Household" in allowed_views)
    shown = [i for i in everything if not cat or i.group == cat]
    subs = [i for i in shown if i.is_sub and i.active]
    others = [i for i in shown if not i.is_sub and i.active]
    cutoff = today - timedelta(days=CANCELLED_DAYS)
    cancelled = [i for i in shown if i.cancelled_on or (i.is_sub and not i.active and i.series.last_date >= cutoff)]
    notice = f'<p class="notice" role="alert">{escape(error)}</p>' if error else ""
    empty = ('<p class="bkt-empty">🔁 No subscriptions found yet. They show up once a charge has repeated (3 monthly '
             'charges, 2 yearly). Something missing? Mark it under Other recurring charges.</p>')
    other_fold = ""
    if others:
        other_fold = (f'<details class="stack-fold"{" open" if any(i.anchor == opened for i in others) else ""}>'
                      f'<summary>🧾 Other recurring charges ({len(others)})</summary>'
                      '<p class="bkt-note">Regular charges that are not subscriptions: rent, a gym, insurance, a phone '
                      'bill. Open Edit to move one to Subscriptions.</p>'
                      + _table(others, view, cat, token, today, opened, keep) + '</details>')
    chips = _chip_nav([i for i in everything if (i.is_sub and i.active) or not i.is_sub or i.group == cat], view, cat, keep)

    def chart_links(**changes):
        merged = {**keep, **{k: v for k, v in changes.items()}}
        defaults = {"range": subscriptions_chart.DEFAULT_RANGE, "ahead": subscriptions_chart.DEFAULT_AHEAD, "other": "",
                    "mode": subscriptions_chart.DEFAULT_MODE}
        return _link(view, cat=cat, **{k: v for k, v in merged.items() if v != defaults.get(k)})

    programs = subscriptions_credits.load(db, view, today)
    credit_rows = _credit_rows(programs, subs, today)
    offsets = {}
    for program, _pm, matched, _cost, offset in credit_rows:
        if matched:
            offsets[program.currency] = offsets.get(program.currency, Decimal(0)) + offset
    eligible = [i for i in everything if i.is_sub or other_on]
    chart = subscriptions_chart.render(eligible, [i for i in eligible if not cat or i.group == cat], today, range_key,
                                       ahead_key, mode, chart_links, other_on=other_on)
    return (_tabs(view, allowed_views, keep) + notice
            + '<section class="subs" aria-labelledby="subs-heading"><h2 id="subs-heading" class="sr">Subscriptions</h2>'
            + _tiles(subs, others, offsets) + chart + chips
            + (_table(subs, view, cat, token, today, opened, keep, credits=_credit_notes(credit_rows)) or empty)
            + _credits_fold(credit_rows, today, cat) + other_fold
            + _cancelled(cancelled, view, cat, token, today, opened, keep) + _add_form(db, view, token, cat, keep, today)
            + info() + '</section>')


def post(db, data, *, allowed_views):
    """After the server's POST guards, inside the caller's BEGIN IMMEDIATE. Returns the 303 location."""
    view = data.get("view", "Household")
    if view not in VIEWS or view not in allowed_views:
        raise Problem(403, "Account view not authorized.")
    action = data.get("action")
    cat = data.get("cat", "")
    cat = cat if cat in GROUP_EMOJI else ""
    keep = chart_keep(*chart_options(data))
    if action == "add":
        return _post_add(db, data, view, cat, keep)
    if action not in ("save", "delete") or not data.get("row", "").isdigit() or len(data["row"]) > 18:
        raise Problem(400, "Unknown subscriptions action.")
    row = int(data["row"])
    manual = {s.rows[-1][2]: s for s, _r in load_manual(db)}
    if action == "delete":
        if row in manual:
            delete_manual(db, row - MANUAL_BASE)
        return _link(view, cat=cat, **keep)
    series = manual.get(row) or Recurring(load_series(db)).by_row.get(row)
    if series is None:
        return _link(view, cat=cat, error="gone", **keep)
    back = lambda **extra: _link(view, cat=cat, open=row, **keep, **extra) + f"#sub-{row}"
    kind = data.get("kind", "auto")
    if kind not in KINDS:
        return back(error="kind")
    group = data.get("group", "")
    if group and group not in GROUP_EMOJI:
        return back(error="group")
    cancelled_on = data.get("cancelled_on", "").strip()
    if cancelled_on:
        try:
            date.fromisoformat(cancelled_on)
        except ValueError:
            return back(error="cancelled")
    for field_name, limit in (("name", NAME_MAX), ("note", NOTE_MAX)):
        value = " ".join(data.get(field_name, "").split())
        if len(value) > limit or not value.isprintable():
            return back(error=field_name)
    save_label(db, series, name=data.get("name", ""), note=data.get("note", ""), kind=kind, group=group,
               cancelled_on=cancelled_on, still_paying=data.get("still_paying") == "1")
    return back()


def _post_add(db, data, view, cat, keep):
    """Add a subscription by hand. The card must be one this view may see."""
    try:
        card = int(data.get("card", ""))
    except ValueError:
        return _link(view, cat=cat, error="addcard", **keep) + "#add"
    owner = db.execute("SELECT owner FROM accounts WHERE id=? AND excluded=0", (card,)).fetchone()
    if owner is None or (view != "Household" and owner[0] not in (view, "Joint")):
        return _link(view, cat=cat, error="addcard", **keep) + "#add"
    try:
        new = add_manual(db, account_id=card, name=data.get("name", ""), amount=data.get("amount", ""),
                         cadence=data.get("cadence", ""), last_date=data.get("last_date", ""), group=data.get("group", ""),
                         note=data.get("note", ""))
    except ValueError as exc:
        code = {"name": "addname", "amount": "addamount", "cadence": "addcadence", "date": "adddate", "card": "addcard"}.get(str(exc), str(exc))
        return _link(view, cat=cat, error=code, **keep) + "#add"
    anchor = MANUAL_BASE + new
    return _link(view, cat=cat, open=anchor, **keep) + f"#sub-{anchor}"
