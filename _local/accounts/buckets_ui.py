"""Buckets page (L34): savings goals over the real accounts. Its own top-level page (/buckets, next to Transactions);
old `/?chart=buckets` links redirect here.

Server-rendered and JavaScript-free: every change is a small POST form to /buckets (the server checks the page token,
or session + exact origin + CSRF on the host) that redirects back here with the touched bucket's drawer open. Pills
are radio inputs styled as chips, never dropdowns; drawers are <details>, so nothing navigates away.

The screen: three tiles (in buckets · free cash · needed a month), one card per bucket (progress bar, status pill, the
monthly amount still needed), a "New bucket" fold with preset chips, a "By account" fold (balance, claimed by buckets,
free) and a "Done" fold for archived buckets. Rules and storage: buckets_store.
"""
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from html import escape
import sqlite3
import re
from urllib.parse import parse_qs, urlencode

import buckets_store as store
from projections import BUCKETS as SECTION_BUCKET, available_currencies, eligible_accounts, load_assumptions
from tx_money import fmt_exact, fmt_whole

PATH = "/buckets"
ZERO = Decimal(0)
ERRORS = {"name": "Give the bucket a short name (up to 40 characters).",
          "note": "Notes are up to 80 characters.",
          "emoji": "Pick one of the icons.", "owner": "Pick whose bucket this is.",
          "target": "Type a goal amount above zero, like 12,000.",
          "start": "“Already set aside” must be an amount like 1,250, or empty.",
          "amount": "Type an amount above zero, like 250.",
          "month": "Pick a month for the goal, or leave it empty.",
          "monthly": "The monthly amount must be like 500, or empty.",
          "credit_by": "Pick how the plan is credited.",
          "feed": "That account has no bank feed, so a transfer cannot be seen: credit on the 1st instead.",
          "mode": "Pick how the bucket is filled.",
          "account": "Pick the account this money sits in (an account in this currency).",
          "whole": "That account is used whole by one bucket or shared by several, not both.",
          "short": "That is more than this bucket holds.",
          "target_b": "Pick another bucket to move the money to.",
          "limit": f"At most {store.LIMIT} buckets here; delete a finished one first.",
          "active": "Confirm the delete first.",
          "gone": "That bucket no longer exists."}
LEVELS = {"good": ("🟢", "On track"), "behind": ("🟡", "Behind"), "far": ("🔴", "Way behind"),
          "late": ("🔴", "Past due"), "done": ("✅", "Funded"), "nodate": ("⚪", "No date")}
NEW_FIELDS = ("name", "emoji", "target", "month", "monthly", "credit_by", "owner", "mode", "account", "start")


def default_currency(currencies):
    return "USD" if "USD" in currencies else currencies[0]


# ---------------------------------------------------------------- the numbers
@dataclass
class Account:
    id: int
    label: str
    kind: str
    balance: Decimal
    asof: str
    owner: str
    excluded: bool
    liquid: bool
    visible: bool                   # in this owner view (and counted in totals)
    claimed: Decimal = ZERO          # by active buckets of every owner (a joint account is claimed once)
    whole: dict | None = None        # the bucket that uses this account whole
    planned: Decimal = ZERO          # running monthly plans drawn from it
    short: tuple | None = None       # (planned, grew a month) when its real growth is below its plans
    feed: bool = False               # has a bank transaction feed (B3: transfers can be matched)

    @property
    def free(self):
        return self.balance - self.claimed


@dataclass
class State:
    currency: str
    buckets: list                   # active, visible in this view
    done: list                      # archived, visible in this view
    accounts: dict                  # id -> Account (this currency)
    saving: Decimal | None          # Projection's monthly saving for this view, if saved
    others: list = field(default_factory=list)   # active share buckets (any owner) a move can go to
    today: date | None = None


def _plan(b):
    """The running monthly plan as a Decimal, or None (no plan, or paused)."""
    return Decimal(b["monthly"]) if b.get("monthly") and not b.get("paused") else None


def _finish(b, today):
    """'YYYY-MM' when the running plan fills the bucket (credits land on the 1st, from next month), or None."""
    plan, remaining = _plan(b), Decimal(b["target"]) - b["balance"]
    if plan is None or plan <= 0 or remaining <= 0:
        return None
    n = int(-(-remaining // plan))
    return store.add_months(store.today_month(today), min(n, 1200))


def _status(b, today):
    """level key + monthly amount still needed (None when there is no date or nothing is left).

    With a running plan the level compares the plan's finish month with the date (🟢 in time; 🟡 late but the plan
    covers at least half of what is needed a month; 🔴 below that). Without one, an even path from creation."""
    target, have = Decimal(b["target"]), b["balance"]
    if have >= target:
        return "done", None
    month = b["target_month"]
    if not month:
        return "nodate", None
    left = store.months_between(today, month)
    remaining = target - have
    if left < 0:
        return "late", remaining
    needed = remaining / max(left, 1)
    plan = _plan(b)
    if plan is not None:
        finish = _finish(b, today)
        if finish <= month:
            return "good", needed
        return ("behind" if plan * 2 >= needed else "far"), needed
    created = date.fromisoformat(b["created_at"][:10])
    total = max(store.months_between(created, month), 1)
    elapsed = min(max(store.months_between(created, store.today_month(today)), 0), total)
    expected = target * elapsed / total
    if have >= expected:
        return "good", needed
    return ("far" if needed > 2 * target / total else "behind"), needed


def gather(db, view, currency, *, today, section_for, places):
    rows = db.execute("""SELECT id, institution, nickname, kind, side, balance, asof, owner, excluded FROM accounts
                         WHERE currency=? AND side='asset'""", (currency,)).fetchall()
    accounts = {}
    for aid, inst, nick, kind, _side, bal, asof, owner, excluded in rows:
        visible = not excluded and (view == "Household" or owner in (view, "Joint"))
        accounts[aid] = Account(aid, nick or inst, kind, Decimal(bal), asof, owner, bool(excluded),
                                SECTION_BUCKET.get(section_for(kind)) in ("cash", "hysa"), visible)
    for a in accounts.values():
        a.feed = store.has_feed(db, a.id)
    ledger = store.ledger_totals(db)
    buckets = store.all_buckets(db, currency)
    for b in buckets:
        acct = accounts.get(b["account_id"])
        b["account"] = acct
        b["balance"] = (acct.balance if acct else ZERO) if b["mode"] == "account" else ledger.get(b["id"], ZERO)
        if not b["archived"] and acct:
            acct.claimed += b["balance"]
            if b["mode"] == "account":
                acct.whole = b
    short = {aid: (planned, grew) for aid, planned, grew in store.plan_shortfalls(db, today)}
    for b in buckets:
        last = db.execute("""SELECT amount, note FROM bucket_moves WHERE bucket_id=? AND plan_month != ''
                             ORDER BY plan_month DESC LIMIT 1""", (b["id"],)).fetchone()
        b["missed"] = last[1].split(" · ", 1)[1] if last and Decimal(last[0]) == 0 and " · " in last[1] else None
        b["level"], b["needed"] = _status(b, today)
        b["finish"] = _finish(b, today)
        acct = b["account"]
        b["over"] = (acct.balance - acct.claimed) if acct and acct.claimed > acct.balance and not b["archived"] else None
        if not b["archived"] and acct and b["monthly"] and not b["paused"]:
            acct.planned += Decimal(b["monthly"])
    for aid, value in short.items():
        if aid in accounts:
            accounts[aid].short = value
    mine = [b for b in buckets if view == "Household" or b["owner"] in (view, "Joint")]
    saving = None
    if db.execute("SELECT 1 FROM projection_assumptions WHERE view=? AND currency=?", (view, currency)).fetchone():
        a = load_assumptions(db, view, currency, places(currency))
        if a.income > 0 or a.spending > 0:
            saving = a.income - a.spending
    return State(currency, [b for b in mine if not b["archived"]], [b for b in mine if b["archived"]], accounts, saving,
                 [b for b in buckets if not b["archived"] and b["mode"] == "share"], today)


# ---------------------------------------------------------------- scope and urls
class Where(str):
    """The owner view (`str(where)`) plus the currency chosen explicitly (None = the default)."""

    def __new__(cls, view="Household", currency=None):
        where = super().__new__(cls, view)
        where.currency = currency
        return where


def parse(query, people):
    """(Where, params) from a query string, or ValueError(message) for a 400. Unknown parameters are ignored."""
    values = parse_qs(query, keep_blank_values=True)
    view = values.get("view", ["Household"])
    if len(view) != 1 or view[0] not in ("Household", *people):
        raise ValueError("Unknown inventory view.")
    currency = values.get("currency")
    if currency is not None and (len(currency) != 1 or not re.fullmatch("[A-Z]{3}", currency[0])):
        raise ValueError("Unknown currency.")
    return Where(view[0], currency[0] if currency else None), {k: v[0] for k, v in values.items() if v}


def legacy_redirect(query):
    """`/?chart=buckets&…` (the tab's old home, L34 B1) -> the same view on /buckets."""
    values = parse_qs(query)
    keep = {k: values[k][0] for k in ("view", "currency", "open", "new") if k in values}
    return PATH + ("?" + urlencode(keep) if keep else "")


def url(scope, *, open_=None, error=None, new=None, form=None):
    query = {}
    if str(scope) != "Household":
        query["view"] = str(scope)
    if scope.currency:
        query["currency"] = scope.currency
    if open_:
        query["open"] = str(open_)
    if new:
        query["new"] = new
    for k, v in (form or {}).items():
        if v:
            query["n_" + k] = v
    if error:
        query["bkt_error"] = error
    anchor = f"#bkt-{open_}" if open_ else "#bkt-new" if new else ""
    return PATH + ("?" + urlencode(query) if query else "") + anchor


def _int(value):
    try:
        number = int(value or 0)
    except ValueError:
        return None
    return number if 0 < number < 2 ** 62 else None


# ---------------------------------------------------------------- pieces
def _money(value, currency):
    return fmt_whole(value, currency)


def _month_text(month):
    y, m = map(int, month.split("-"))
    return date(y, m, 1).strftime("%b %Y")


def _hidden(token, scope, currency, **extra):
    fields = (("token", token), ("view", str(scope)), ("currency", currency), *extra.items())
    return "".join(f'<input type="hidden" name="{k}" value="{escape(str(v))}">' for k, v in fields)


def _chips(name, options, chosen, *, label):
    """Radio pills: options = (value, text, disabled-reason or '')."""
    out = []
    for value, text, why in options:
        attrs = (" checked" if value == chosen and not why else "") + (" disabled" if why else "")
        title = f' title="{escape(why)}"' if why else ""
        out.append(f'<label class="bkt-chip"{title}><input type="radio" name="{name}" value="{escape(value)}"{attrs}>'
                   f'<span>{text}</span></label>')
    return f'<div class="bkt-chips" role="radiogroup" aria-label="{escape(label)}">{"".join(out)}</div>'


def _bar(have, target):
    pct = 0 if target <= 0 else max(0, min(100, int(have * 100 / target)))
    return (f'<svg class="bkt-bar" viewBox="0 0 100 8" preserveAspectRatio="none" role="img" aria-label="{pct}% saved">'
            f'<rect class="bkt-track" width="100" height="8"/><rect class="bkt-fill" width="{pct}" height="8"/></svg>'), pct


def _tiles(state):
    c = state.currency
    held = sum((b["balance"] for b in state.buckets), ZERO)
    goal = sum((Decimal(b["target"]) for b in state.buckets), ZERO)
    liquid = [a for a in state.accounts.values() if a.visible and a.liquid]
    cash = sum((a.balance for a in liquid), ZERO)
    free = sum((a.free for a in liquid), ZERO)
    needed = sum((b["needed"] for b in state.buckets if b["needed"] is not None and b["level"] != "late"), ZERO)
    planned = sum((_plan(b) for b in state.buckets if _plan(b) is not None), ZERO)
    count = len(state.buckets)
    bits = [f"needed {_money(needed, c)}"]
    if state.saving is not None:
        bits.append(f"you save {_money(state.saving, c)}")
    plan = " · ".join(bits) + ("" if state.saving is not None or not count else " (set income in Projection to compare)")
    return ('<div class="stack-tiles">'
            f'<div class="stack-tile"><small>🪣 In buckets</small><strong>{_money(held, c)}</strong>'
            f'<span class="stack-sub">of {_money(goal, c)} goal · {count} bucket{"" if count == 1 else "s"}</span></div>'
            f'<div class="stack-tile"><small>💵 Free cash</small><strong>{_money(free, c)}</strong>'
            f'<span class="stack-sub">of {_money(cash, c)} cash &amp; savings</span></div>'
            f'<div class="stack-tile"><small>💸 Planned a month</small><strong>{_money(planned, c)}</strong>'
            f'<span class="stack-sub">{plan}</span></div></div>')


def _account_label(a, c):
    return f'🏦 {escape(a.label)} <small>{_money(a.balance, c)}</small>'


def _account_chips(state, chosen, mode, bucket_id=None):
    options = []
    for a in sorted((a for a in state.accounts.values() if a.visible), key=lambda a: (not a.liquid, a.label.lower())):
        why = ""
        if a.whole and a.whole["id"] != bucket_id:
            why = f"Used whole by {a.whole['name']}"
        options.append((str(a.id), _account_label(a, state.currency), why))
    if not options:
        return '<p class="bkt-note">No asset accounts in this currency and view yet: add one first.</p>'
    return _chips("account", options, str(chosen or ""), label="Account")


def _form_fields(state, people, values, bucket_id=None):
    """The fields shared by New bucket and Edit. `values` hold strings."""
    emojis = _chips("emoji", [(e, e, "") for e in store.EMOJIS], values.get("emoji") or "🪣", label="Icon")
    owners = _chips("owner", [(o, ("🤝 " if o == "Joint" else "👤 ") + escape(o), "") for o in ("Joint", *people)],
                    values.get("owner") or "Joint", label="Whose bucket")
    modes = _chips("mode", [("share", "🧩 Part of an account", ""), ("account", "🏦 A whole account", "")],
                   values.get("mode") or "share", label="How it is filled")
    credits = _chips("credit_by", [("calendar", "📅 On the 1st", ""), ("transfer", "🏦 When the transfer lands", "")],
                     values.get("credit_by") or "calendar", label="How the monthly amount is credited")
    return (f'<label class="bkt-field"><span>Name</span><input type="text" name="name" maxlength="{store.NAME_MAX}" '
            f'value="{escape(values.get("name", ""))}" required autocomplete="off"></label>'
            f'<div class="bkt-field"><span>Icon</span>{emojis}</div>'
            '<div class="bkt-row">'
            f'<label class="bkt-field"><span>🎯 Goal</span><input type="text" name="target" inputmode="decimal" '
            f'value="{escape(values.get("target", ""))}" placeholder="12,000" required autocomplete="off"></label>'
            f'<label class="bkt-field"><span>📅 By (optional)</span><input type="month" name="month" '
            f'value="{escape(values.get("month", ""))}" placeholder="2028-06" pattern="[0-9]{{4}}-[0-9]{{2}}"></label>'
            f'<label class="bkt-field"><span>💸 A month (optional)</span><input type="text" name="monthly" inputmode="decimal" '
            f'value="{escape(values.get("monthly", ""))}" placeholder="500" autocomplete="off"></label></div>'
            f'<div class="bkt-field"><span>Whose</span>{owners}</div>'
            f'<div class="bkt-field"><span>Filled from</span>{modes}</div>'
            f'<div class="bkt-field"><span>💸 Monthly amount credited (part of an account only)</span>{credits}</div>'
            f'<div class="bkt-field"><span>Account</span>{_account_chips(state, values.get("account"), values.get("mode"), bucket_id)}</div>')


def _new(scope, state, people, token, params):
    preset = params.get("new", "")
    values = {k: params.get("n_" + k, "") for k in NEW_FIELDS}
    if preset in store.PRESETS and not values["name"]:
        values["emoji"], values["name"] = store.PRESETS[preset]
    if not values["owner"]:
        values["owner"] = str(scope) if str(scope) != "Household" else "Joint"
    chips = "".join(f'<a href="{escape(url(scope, new=key))}"' + (' aria-current="page"' if key == preset else "")
                    + f'>{e} {escape(n)}</a>' for key, (e, n) in store.PRESETS.items())
    is_open = bool(preset) or not state.buckets
    return (f'<details class="stack-fold bkt-new" id="bkt-new"{" open" if is_open else ""}><summary>➕ New bucket</summary>'
            f'<nav class="owner-tabs bkt-presets" aria-label="Start from">{chips}</nav>'
            f'<form method="post" action="{PATH}" class="bkt-form">{_hidden(token, scope, state.currency, action="create")}'
            + _form_fields(state, people, values)
            + f'<label class="bkt-field"><span>💰 Already set aside (optional, part of an account only)</span>'
              f'<input type="text" name="start" inputmode="decimal" value="{escape(values["start"])}" placeholder="0" '
              'autocomplete="off"></label>'
            + '<button class="bkt-go">➕ Create bucket</button></form></details>')


def _history(moves, c):
    if not moves:
        return '<p class="bkt-note">No money added yet.</p>'
    icons = {"add": "➕", "spend": "➖", "move": "↔️", "adjust": "✏️"}
    rows = "".join(f'<li><span>{("⚠️" if Decimal(amount) == 0 else "💸") if plan else icons.get(kind, "")} {date.fromisoformat(at).strftime("%b %-d")}</span>'
                   f'<strong>{escape(fmt_exact(amount, c))}</strong><span class="bkt-mnote">{escape(note)}</span></li>'
                   for at, amount, kind, note, plan in moves)
    return f'<ul class="bkt-moves">{rows}</ul>'


def _drawer(db, scope, state, people, token, b, opened):
    c = state.currency
    h = lambda **kw: _hidden(token, scope, c, bucket=b["id"], **kw)
    parts = []
    if b["mode"] == "share":
        parts.append(
            f'<form method="post" action="{PATH}" class="bkt-inline">{h()}'
            '<input type="text" name="amount" inputmode="decimal" placeholder="Amount" aria-label="Amount" required autocomplete="off">'
            f'<input type="text" name="note" maxlength="{store.NOTE_MAX}" placeholder="Note (optional)" aria-label="Note" autocomplete="off">'
            '<button name="action" value="add">➕ Add</button>'
            '<button name="action" value="spend" class="secondary">➖ Spend</button></form>')
        targets = [o for o in state.others if o["id"] != b["id"]]
        if targets and b["balance"] > 0:
            parts.append(
                f'<form method="post" action="{PATH}" class="bkt-inline bkt-moveform">{h(action="move")}'
                '<input type="text" name="amount" inputmode="decimal" placeholder="Amount" aria-label="Amount to move" required autocomplete="off">'
                + _chips("to", [(str(o["id"]), f'{o["emoji"]} {escape(o["name"])}', "") for o in targets], "", label="Move to")
                + '<button class="secondary">↔️ Move</button></form>')
        parts.append(_history(store.recent_moves(db, b["id"]), c))
    else:
        acct = b["account"]
        parts.append(f'<p class="bkt-note">Follows <strong>{escape(acct.label)}</strong> live: {_money(acct.balance, c)} as of '
                     f'<time>{escape(acct.asof)}</time>.</p>' if acct else
                     '<p class="bkt-note">⚠️ Its account was removed: pick another one below.</p>')
    values = dict(name=b["name"], emoji=b["emoji"], target=format(Decimal(b["target"]), "f"), month=b["target_month"],
                  monthly=format(Decimal(b["monthly"]), "f") if b["monthly"] else "", credit_by=b["credit_by"],
                  owner=b["owner"], mode=b["mode"], account=str(b["account_id"] or ""))
    parts.append(f'<details class="bkt-edit"><summary>✏️ Edit</summary><form method="post" action="{PATH}" class="bkt-form">'
                 f'{h(action="edit")}{_form_fields(state, people, values, b["id"])}<button>💾 Save changes</button></form></details>')
    if b["monthly"]:
        parts.append(f'<form method="post" action="{PATH}" class="bkt-inline">'
                     + (h(action="resume") + '<button class="secondary">▶️ Resume the monthly plan</button>'
                        '<small>Starts again next month; paused months are not caught up.</small>' if b["paused"] else
                        h(action="pause") + '<button class="secondary">⏸️ Pause the monthly plan</button>'
                        '<small>Skip months (e.g. the transfer at the bank is off).</small>') + '</form>')
    left = (f' Its {_money(b["balance"], c)} goes back to free cash.' if b["mode"] == "share" and b["balance"] > 0 else "")
    parts.append(f'<form method="post" action="{PATH}" class="bkt-inline">{h(action="archive")}'
                 f'<button class="secondary">📦 Move to Done</button><small>{left.strip()}</small></form>')
    entries = db.execute("SELECT COUNT(*) FROM bucket_moves WHERE bucket_id=?", (b["id"],)).fetchone()[0]
    what = f'{escape(b["name"])}' + (f' and its {entries} entr{"y" if entries == 1 else "ies"}' if entries else "")
    parts.append(f'<details class="bkt-delete"><summary>🗑️ Delete bucket</summary>'
                 f'<form method="post" action="{PATH}" class="bkt-inline">{h(action="delete", confirm="1")}'
                 f'<small>Delete <strong>{what}</strong>? This can’t be undone. The money stays in the account; '
                 'only the label goes.</small>'
                 '<button class="bkt-del">Yes, delete</button>'
                 f'<a class="button secondary" href="{escape(url(scope, open_=b["id"]))}">Cancel</a></form></details>')
    return (f'<details class="bkt-drawer"{" open" if opened else ""}><summary>Manage</summary>'
            f'<div class="bkt-drawer-in">{"".join(parts)}</div></details>')


def _card(db, scope, state, people, token, b, opened):
    c = state.currency
    target = Decimal(b["target"])
    bar, pct = _bar(b["balance"], target)
    icon, word = LEVELS[b["level"]]
    meta = []
    if b["target_month"]:
        meta.append(f'📅 by {_month_text(b["target_month"])}')
    if b["needed"] is not None and b["level"] != "late":
        meta.append(f'needs {_money(b["needed"], c)}/mo')
    elif b["level"] == "late":
        meta.append(f'{_money(b["needed"], c)} to go')
    acct = b["account"]
    meta.append(("🏦 " if b["mode"] == "account" else "🧩 ") + (escape(acct.label) if acct else "account removed"))
    meta.append(("🤝 " if b["owner"] == "Joint" else "👤 ") + escape(b["owner"]))
    plan_line = ""
    if b["monthly"]:
        amount = _money(Decimal(b["monthly"]), c)
        if b["paused"]:
            plan_line = f'<p class="bkt-plan">⏸️ {amount}/mo plan paused</p>'
        elif b["level"] == "done":
            plan_line = f'<p class="bkt-plan">💸 {amount}/mo · goal reached</p>'
        else:
            when = _month_text(b["finish"]) if b["finish"] else "—"
            gap = ""
            if b["finish"] and b["target_month"] and b["finish"] > b["target_month"]:
                late = store.months_between(date.fromisoformat(b["target_month"] + "-01"), b["finish"])
                gap = f' · {late} month{"" if late == 1 else "s"} after your date'
            if b["mode"] != "share":
                nxt = " · follows the account"
            elif b["credit_by"] == "transfer":
                nxt = " · 🏦 when the transfer lands"
            else:
                nxt = f' · next {_month_text(store.add_months(store.today_month(state.today), 1))[:3]} 1'
            plan_line = f'<p class="bkt-plan">💸 {amount}/mo → done by {when}{gap}{nxt}</p>'
    warn = ""
    if b["over"] is not None:
        warn = (f'<p class="bkt-warn">⚠️ {escape(acct.label)} is {_money(-b["over"], c)} short of what its buckets '
                'claim (money was spent or moved).</p>')
    elif acct and acct.excluded:
        warn = '<p class="bkt-warn">⚠️ Its account is excluded from totals.</p>'
    elif b["monthly"] and not b["paused"] and b["mode"] == "share" and b["credit_by"] == "transfer" and acct and not acct.feed:
        warn = f'<p class="bkt-warn">⚠️ {escape(acct.label)} has no bank feed yet, so no transfer can be seen: the plan waits.</p>'
    elif b["missed"] and b["monthly"] and not b["paused"]:
        warn = (f'<p class="bkt-warn">⚠️ No {_money(Decimal(b["monthly"]), c)} transfer into '
                f'{escape(acct.label) if acct else "its account"} seen in {escape(b["missed"])}: nothing was added.</p>')
    elif acct and acct.short and b["monthly"] and not b["paused"]:
        warn = (f'<p class="bkt-warn">⚠️ {escape(acct.label)} should grow {_money(acct.short[0], c)}/mo for its plans; '
                f'it grew {_money(acct.short[1], c)} in the last month.</p>')
    return (f'<article class="bkt-card bkt-l-{b["level"]}" id="bkt-{b["id"]}">'
            f'<div class="bkt-head"><span class="bkt-emoji" aria-hidden="true">{b["emoji"]}</span>'
            f'<h3>{escape(b["name"])}</h3><span class="bkt-pill">{icon} {word}</span></div>'
            f'<p class="bkt-amt"><strong>{_money(b["balance"], c)}</strong> / {_money(target, c)}'
            f'<span class="bkt-pct">{pct}%</span></p>{bar}'
            f'<p class="bkt-meta">{" · ".join(meta)}</p>{plan_line}{warn}'
            f'{_drawer(db, scope, state, people, token, b, opened)}</article>')


def _by_account(state):
    c = state.currency
    rows = [a for a in state.accounts.values() if a.visible and (a.liquid or a.claimed or a.planned)]
    if not rows:
        return ""
    body = "".join(
        f'<tr{" class=bkt-over" if a.free < 0 else ""}><th scope="row">{escape(a.label)}</th>'
        f'<td>{_money(a.balance, c)}</td><td>{_money(a.claimed, c)}</td>'
        f'<td>{"⚠️ " if a.free < 0 else ""}{_money(a.free, c)}</td>'
        f'<td>{("⚠️ " if a.short else "") + _money(a.planned, c) if a.planned else "—"}</td></tr>'
        for a in sorted(rows, key=lambda a: (not a.liquid, a.label.lower())))
    return ('<details class="stack-fold"><summary>🏦 By account</summary><table class="bkt-table">'
            '<thead><tr><th scope="col">Account</th><th scope="col">Balance</th><th scope="col">In buckets</th>'
            f'<th scope="col">Free</th><th scope="col">💸 Plans a month</th></tr></thead><tbody>{body}</tbody></table></details>')


def _done(scope, state, token):
    if not state.done:
        return ""
    c = state.currency
    items = []
    for b in state.done:
        h = _hidden(token, scope, c, bucket=b["id"])
        items.append(f'<li id="bkt-{b["id"]}"><span>{b["emoji"]} <strong>{escape(b["name"])}</strong> · '
                     f'{_money(b["balance"], c)} of {_money(Decimal(b["target"]), c)}</span>'
                     f'<form method="post" action="{PATH}">{h}<button name="action" value="restore" class="secondary">↩️ Restore</button>'
                     f'<button name="action" value="delete" class="secondary bkt-del">🗑️ Delete</button></form></li>')
    return (f'<details class="stack-fold"><summary>✅ Done ({len(state.done)})</summary>'
            f'<ul class="bkt-done">{"".join(items)}</ul></details>')


def info():
    return ('<details class="nw-info"><summary>ℹ️ How buckets work</summary><ul>'
            '<li>Buckets label money you already have. Nothing moves between banks.</li>'
            '<li>🏦 <strong>A whole account</strong> is the bucket (a 529, a “House” savings account) and follows its '
            'balance after every sync. 🧩 <strong>Part of an account</strong> is what you add or spend by hand.</li>'
            '<li>💸 <strong>A month</strong>: on the 1st the dashboard adds that amount to a part-of-an-account bucket '
            '(it catches up if nobody opened it, never twice). Set up the matching transfer at your bank; ⚠️ shows when '
            'the account grows less than its plans. ⏸️ pauses; a whole-account plan only predicts the finish date.</li>'
            '<li>🏦 <strong>When the transfer lands</strong> (accounts with a bank feed): each month the deposits into the '
            'account pay its plans in turn; a bucket is credited the day they cover its amount. No deposit big enough by '
            'the 5th of the next month: ⚠️ that month is marked missed and nothing is added.</li>'
            '<li><strong>Free cash</strong> = checking and savings in this view minus what buckets claim from them.</li>'
            '<li>Status: with a monthly plan, 🟢 if it finishes by the date, 🟡 if later but the plan covers at least half '
            'of what is needed a month, 🔴 below that. Without a plan it compares with an even path from the day you made '
            'it. 🔴 also means past its date. Interest is ignored.</li>'
            '<li>📦 Done buckets stop claiming money and keep their history. 🗑️ Delete (in Manage, after a confirm) '
            'removes the bucket and its entries; the money stays in the account.</li></ul></details>')


# ---------------------------------------------------------------- the panel
def build(db, scope, currency, params, people, *, token, section_for, places, today):
    view = str(scope)
    state = gather(db, view, currency, today=today, section_for=section_for, places=places)
    opened = _int(params.get("open"))
    error = params.get("bkt_error")
    note = f'<p class="notice" role="alert">{escape(ERRORS[error])}</p>' if error in ERRORS else ""
    shorts = [a for a in state.accounts.values() if a.visible and a.short]
    note += "".join(f'<p class="notice bkt-short" role="status">⚠️ {escape(a.label)} should grow {_money(a.short[0], currency)}/mo '
                    f'for its bucket plans; it grew {_money(a.short[1], currency)} in the last month. Check the transfer at '
                    'the bank, or ⏸️ pause a plan.</p>' for a in shorts)
    if state.buckets:
        cards = "".join(_card(db, scope, state, people, token, b, b["id"] == opened) for b in state.buckets)
        grid = f'<div class="bkt-grid">{cards}</div>'
    else:
        grid = '<p class="bkt-empty">🪣 No buckets yet. Start one below: pick 🏠 House, 💍 Wedding, 🎓 College fund…</p>'
    return (f'<section class="bkt" id="bkt" aria-labelledby="bkt-heading">'
            '<h2 id="bkt-heading" class="sr">Savings goals</h2>'
            f'{note}{_tiles(state)}{grid}{_new(scope, state, people, token, params)}{_by_account(state)}'
            f'{_done(scope, state, token)}{info()}</section>')


def _pills(where, people, currencies, chosen):
    owners = "".join(f'<a href="{escape(url(Where(label, where.currency if label == where else None)))}"'
                     + (' aria-current="page"' if label == where else "") + f'>{label}</a>'
                     for label in ("Household", *people))
    out = f'<nav class="owner-tabs" aria-label="Inventory views">{owners}</nav>'
    if len(currencies) > 1:
        out += ('<nav class="owner-tabs nw-chips" aria-label="Currency">' + "".join(
            f'<a href="{escape(url(Where(str(where), code)))}"' + (' aria-current="page"' if code == chosen else "")
            + f'>{escape(code)}</a>' for code in currencies) + '</nav>')
    return f'<div class="top-bar bkt-top">{out}</div>'


def render(db, query, people, *, token, section_for, places, today):
    """The whole page body for GET /buckets: owner pills, currency chips, the panel. ValueError(message) -> 400."""
    where, params = parse(query, people)
    currencies = available_currencies(eligible_accounts(db, str(where)))
    if where.currency and where.currency not in currencies:
        raise ValueError("Currency is unavailable in this view.")
    currency = where.currency or default_currency(currencies)
    return (_pills(where, people, currencies, currency)
            + build(db, where, currency, params, people, token=token, section_for=section_for, places=places, today=today))


# ---------------------------------------------------------------- changes
def post(db_path, data, people, *, places, today):
    """After the server's POST guards. Returns (status, body, location): 303 back to the tab, or 422 for a bad scope."""
    view, currency = data.get("view", ""), data.get("currency", "")
    if view not in ("Household", *people):
        return 422, "Unknown view.", None
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        currencies = available_currencies(eligible_accounts(db, view))
        if currency not in currencies:
            return 422, "Currency is unavailable in this view.", None
        scope = Where(view, currency if currency != default_currency(currencies) else None)
        action, bucket_id, p = data.get("action", ""), _int(data.get("bucket")), places(currency)
        try:
            if action == "create":
                new_id = store.create(db, data, people, p, currency, today)
                return 303, "", url(scope, open_=new_id)
            if bucket_id is None:
                return 422, "Unknown bucket.", None
            if action == "edit":
                store.edit(db, bucket_id, data, people, p, currency, today)
            elif action in ("add", "spend"):
                store.add(db, bucket_id, data.get("amount"), data.get("note"), p, currency, today, spend=action == "spend")
            elif action == "move":
                store.move(db, bucket_id, data.get("to"), data.get("amount"), p, currency, today)
            elif action in ("pause", "resume"):
                store.set_paused(db, bucket_id, currency, action == "pause", today)
            elif action in ("archive", "restore"):
                store.set_archived(db, bucket_id, currency, action == "archive", today)
                return 303, "", url(scope, open_=bucket_id if action == "restore" else None)
            elif action == "delete":
                store.delete(db, bucket_id, currency, confirmed=data.get("confirm") == "1")
                return 303, "", url(scope)
            else:
                return 422, "Unknown action.", None
            return 303, "", url(scope, open_=bucket_id)
        except store.Refused as exc:
            db.rollback()
            code = "target_b" if exc.code == "target" and action == "move" else exc.code
            if action == "create":
                return 303, "", url(scope, new="1", error=code, form={k: data.get(k, "") for k in NEW_FIELDS})
            return 303, "", url(scope, open_=bucket_id, error=code)
