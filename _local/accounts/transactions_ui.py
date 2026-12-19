"""Server-rendered /transactions fragments and form dispatch, not an HTTP server.

Parent MUST authenticate/authorize all three routes, pass a trusted allowed_views
set and session token, and retain Host/Origin, CSP, no-store and request-size
guards. Owner tabs are not account ACLs: hosted mode (`server.py --hosted --transactions`, L30b)
shows every signed-in member every transaction, by the household's decision (Young and Nanami see
everything); do not enable it for anyone else without real per-account authorization. For POST require exact path (no
query), application/x-www-form-urlencoded and strictly bounded raw bytes. Do not
use the baseline dict of first form values; duplicates must be rejected.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
import re
import secrets
import time
from urllib.parse import parse_qsl, urlencode

from html import escape as _esc  # noqa: F401
from decimal import Decimal
from tx_cashflow_chart import caption as cashflow_caption, flows as cashflow_flows, month_keys, section as cashflow_section, window_average
from tx_range import DEFAULT_PERIOD, PERIODS, add_months, comparisons as period_comparisons, earliest_date, resolve_span
from tx_bars import CURRENT, legend_chip, ordered, stacked_bar, tooltip
from tx_filters import currency_tabs, find_form, min_tabs, month_picker, pending_toggle, period_tabs, recent_months, view_tabs
from tx_info import info_box, notes_html
from tx_money import fmt, fmt_exact, sign_of
from tx_periods import month_add, month_label, spending_comparison
from logos import cached_logo, domain_for, fallback_svg
from tx_recurring import Recurring, load_series
from transactions import (CURRENCY, VIEWS, _midnight, category_context, edit_transaction, manual_index,
                          month_dates, period_snapshot, utc_date)
from pathlib import Path
from tx_categories import default_emoji, is_transfer_category, list_categories
from tx_owners import PEOPLE, effective, effective_owner_of
from tx_classifier import (enabled as classifier_enabled, get_setting, load_key, model_name, provider_for, run_classifier, set_setting,
                           stats as classifier_stats)


TRANSACTIONS = "/transactions"
EDIT = TRANSACTIONS + "/edit"
SYNC = TRANSACTIONS + "/sync"
_FILTERS = ("period", "month", "from", "to", "view", "currency", "q", "pending", "cat", "review", "min", "flow", "rec")
MAX_RANGE_MONTHS = 60
MIN_AMOUNTS = ("", "500", "1000", "5000", "10000")        # "larger than" list filters; the list only, never the totals
MAX_CAT_FILTER = 64          # categories chosen at once in the legend (more than there can be)
FLOWS = ("", "in", "out", "net")   # the summary line's Income / Spending / Net as list filters (the rows they count)


def month_index(month):
    return int(month[:4]) * 12 + int(month[5:]) - 1
ROW_CAP = 500        # a long period (All) lists the newest 500 rows and says so; totals and bars use every row
_MOVED = re.compile(r"(Young|Nanami|Unspecified)-([1-9][0-9]{0,18})")   # one-shot GET note after an owner click, not a filter


class RouteProblem(Exception):
    def __init__(self, status, message, body=None):
        super().__init__(message)
        self.status = status
        self.body = body  # Optional full rendered fragment (e.g. the page with the drawer kept open).


def problem_body(exc):
    """HTML fragment for a RouteProblem: the kept-open form page when there is one."""
    return exc.body or f'<p class="notice" role="alert">{escape(str(exc))}</p>'


def _params(raw, keys):
    if len(raw) > 8192 or re.search(r"%(?![0-9a-fA-F]{2})", raw):
        raise RouteProblem(400, "Invalid transaction form or query.")
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=len(keys))
    except ValueError:
        raise RouteProblem(400, "Invalid transaction form or query.") from None
    data = dict(pairs)
    if len(data) != len(pairs) or data.keys() - keys:
        raise RouteProblem(400, "Unexpected or duplicate transaction field.")
    return data


def _filters(data, allowed_views, default_month=None):
    view = data.get("view", next((v for v in VIEWS if v in allowed_views), "Household"))
    if view not in VIEWS:
        raise RouteProblem(400, "Unknown account view.")
    if view not in allowed_views:
        raise RouteProblem(403, "Account view not authorized.")
    period = data.get("period", DEFAULT_PERIOD)
    if period not in PERIODS:
        raise RouteProblem(400, "Unknown period.")
    month = data.get("month", "")
    if month:                      # an old link: one calendar month (wins over the period)
        try:
            month_dates(month)
        except ValueError as exc:
            raise RouteProblem(400, str(exc)) from None
    first, last = data.get("from", ""), data.get("to", "")
    if first or last:              # a range of months (either end alone = that one month); wins over the period
        first, last = first or last, last or first
        try:
            month_dates(first), month_dates(last)
        except ValueError as exc:
            raise RouteProblem(400, str(exc)) from None
        first, last = sorted((first, last))
        if month_index(last) - month_index(first) >= MAX_RANGE_MONTHS:
            raise RouteProblem(400, f"Choose at most {MAX_RANGE_MONTHS} months.")
        month = ""
    currency, q, pending, category, review, floor, flow, rec = (data.get(k, default) for k, default in
                                                                (("currency", ""), ("q", ""), ("pending", "1"), ("cat", ""),
                                                                 ("review", ""), ("min", ""), ("flow", ""), ("rec", "")))
    if ((currency and not CURRENCY.fullmatch(currency)) or len(q) > 100
            or (q and not q.isprintable()) or pending not in ("0", "1") or review not in ("", "1") or rec not in ("", "1")
            or floor not in MIN_AMOUNTS or flow not in FLOWS):
        raise RouteProblem(400, "Invalid transaction filter.")
    names = [n for n in category.splitlines() if n]      # several categories: one per line (a name has no newline)
    if len(names) > MAX_CAT_FILTER or any(len(n) > 48 or not n.isprintable() for n in names):
        raise RouteProblem(400, "Invalid transaction filter.")
    category = "\n".join(dict.fromkeys(names))
    return {"period": period, "month": month, "from": first, "to": last, "view": view, "currency": currency,
            "q": q, "pending": pending, "cat": category, "review": review, "min": floor, "flow": flow, "rec": rec}


def _hidden(data, **extra):
    return "".join(f'<input type="hidden" name="{name}" value="{escape(str(value)).replace(chr(10), "&#10;")}">'
                   for name, value in (data | extra).items())


def _option(value, label, chosen):
    return f'<option value="{escape(value)}"{" selected" if value == chosen else ""}>{escape(label)}</option>'


def _location(filters):
    keep = {k: v for k, v in filters.items() if k not in ("month", "from", "to", "min", "flow", "rec") or v}
    if keep.get("month") or keep.get("from"):
        keep.pop("period", None)       # a month or a range of months decides; no period is written
    return TRANSACTIONS + "?" + urlencode(keep)


def _stamp(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


_ORIGIN = {"manual": "(set by you)", "rule": "(merchant rule)", "stamp": "(saved rule)", "default": "(built-in default)",
           "suggested": "✨ suggested by AI"}
# Plain wording for the internal flow values (they stay as they are: Projections reads them). "Cash flow*" has no
# wording at all: an ordinary row carries no label, only transfers (↔️), card payments to confirm and pending do.
_FLOW_WORDS = {"Transfer (manual)": "marked as a transfer by you", "Transfer (merchant rule)": "transfer by merchant rule",
               "Transfer (category)": "transfer by category", "Matched transfer": "matched with its other side",
               "Review card credit": "card payment credit to confirm", "Pending": "pending"}


_ONE_OFF_TIP = ("one-off charge: this merchant is Subscriptions, but that only applies to its repeat charges, "
                "so this one shows as Shopping")


def _recurring_label(r):
    """The row's 🔁 mark (cadence, and when the next charge is expected), or ''."""
    s = r.get("recurring")
    if not s:
        return ""
    title = f"Recurring {s.cadence} charge · {len(s.rows)} so far · next expected around {s.next_date.isoformat()}"
    return f'<span class="acct-sub tx-flow tx-recur" title="{escape(title)}">🔁 {escape(s.cadence)}</span>'


def _flow_label(r):
    """The one short visible label of a row, or ''. The chip already says it for a category-less transfer."""
    if r["flow"] == "Review card credit":
        return "⚠️ to confirm"
    if r["flow"] == "Pending":
        return "pending"
    if r["refund"]:
        return "↩ refund"
    if r["effective_transfer"] and r["category"] and not is_transfer_category(r["category"]):
        return "↔️ transfer"
    return ""


def _data_dir(db):
    row = db.execute("PRAGMA database_list").fetchone()
    return Path(row[2]).parent if row and row[2] else None


def _auto_problem(db):
    """'' unless auto-categorize is on and something is actually wrong: no usable key, or paused after errors."""
    if not classifier_enabled(db):
        return ""
    key, _, problem = load_key(_data_dir(db))
    if key is None:
        return (problem or "No key found.") + " Nothing is sent without a key."
    if int(get_setting(db, "failures", "0") or 0) > 0 and int(get_setting(db, "next_try_at", "0") or 0) > time.time():
        return get_setting(db, "status", "") or "Paused after errors; will retry later."
    return ""


def _auto_checkbox(db, f, token):
    """The classifier's whole presence in the main view: one optional checkbox. It saves as it changes (a plain
    form submit without JS), and a small ⚠️ appears next to it only while something is wrong."""
    on, problem = classifier_enabled(db), _auto_problem(db)
    warn = (f' <span class="tx-warn" role="img" aria-label="Problem" title="{escape(problem)}">⚠️</span>' if problem else "")
    return (f'<form method="post" action="{EDIT}" class="tx-auto" data-autosubmit>'
            + _hidden(f, token=token, action="classifier")
            + f'<label title="Sends merchant names only to Anthropic"><input type="checkbox" name="enabled" value="1"'
            f'{" checked" if on else ""}> ✨ Auto-categorize with AI</label>{warn}'
            '<noscript><button class="button secondary">Save</button></noscript></form>')


def _categories_info(db, f, token):
    """The classifier's only home on the page: a section of the ℹ️ box with the privacy facts, the key/status
    lines and the "↻ Refresh categories" action (its own form: it must not carry the toggle's checkbox)."""
    on, st = classifier_enabled(db), classifier_stats(db)
    key, source, problem = load_key(_data_dir(db))
    via = " Sending through OpenCode." if key and provider_for(_data_dir(db)) == "opencode" else ""
    key_line = (f"Key found ({source}).{via}" if key else (problem or "No key found.") + " Nothing is sent without a key.")
    if not on:
        status = "Auto-categorize is off (tick ✨ Auto-categorize with AI to turn it on)."
    elif key is None:
        status = "On, but nothing is sent until a usable key is found."   # never next to a stale "last run" line
    else:
        status = st["status"] or "On, waiting for the next sync or a refresh."
    refresh = (f'<form method="post" action="{EDIT}" class="drawer-form tx-refresh">'
               + _hidden(f, token=token)
               + '<button class="button secondary" name="action" value="classify_now">↻ Refresh categories</button>'
               '</form>')
    bullets = (
        "✨ A category suggested by AI looks like any other chip (✨ in its tooltip). A category you choose is never "
        "overwritten or re-sent; a low-confidence guess shows as Uncategorized for you to pick.",
        "Only cleaned merchant names (no amounts, dates or accounts) are sent, once each.",
        "Only cleaned merchant text (for example “maple cafe”) leaves this computer, once per merchant: never amounts, "
        "dates, accounts, owners or ids.",
        "Descriptions that look like Zelle, Venmo, payroll, transfers or checks are not sent. A bare person’s name or "
        "an employer in a description cannot be recognised and would be sent.",
        "Suggestions never override anything you set and are not counted as confirmed.",
        f"{key_line} Model: {model_name()}.",
        status,
        f'Merchants so far: {st["suggested"]} suggested · {st["review"]} uncategorized · {st["pending"]} waiting.')
    return ("<h4>Categories</h4><ul>" + "".join(f"<li>{escape(t)}</li>" for t in bullets) + "</ul>" + refresh)


def _drawer(r, f, token, categories, manual, attempt, error):
    """One edit drawer per row: a single form and a single Save."""
    chosen = attempt.get("category", r["category"])
    names = list(categories) + ([chosen] if chosen and chosen not in categories else [])
    cats = _option("", "Uncategorized", chosen) + "".join(_option(c, c, chosen) for c in names)
    transfer = attempt.get("transfer") or (("yes" if r["is_transfer"] else "no") if r["transfer_manual"] else "auto")
    choices = "".join(_option(value, label, transfer) for value, label in
                      (("auto", "Automatic"), ("yes", "Yes, a transfer"), ("no", "No, not a transfer")))
    can_rule = not r["pending"] and bool(r["merchant"])
    rules = ""
    if can_rule:
        key = r["clean_key"]
        others = manual.get((r["account_id"], r["source"], r["currency"], key or r["merchant"]), 0) \
            - (1 if r["category_manual"] else 0)
        scope = f' matching “{escape(key)}”' if key else " with this exact description"
        note = (f" {others} other row(s) with a category you set by hand will not change." if others > 0 else "")
        rule_choice = attempt.get("merchant_transfer") or {None: "none", 1: "yes", 0: "no"}[r["merchant_transfer"]]
        rule_choices = "".join(_option(value, label, rule_choice) for value, label in
                               (("none", "No rule"), ("yes", "Yes, always a transfer"), ("no", "No, never a transfer")))
        who = escape((key or r["description"] or r["merchant"])[:40])
        rules = (f'<label class="check"><input type="checkbox" name="apply" value="1"'
                 f'{" checked" if attempt.get("apply") == "1" else ""}> Apply to this merchant on this account '
                 f'({escape(r["currency"])}){scope}.</label><small>{note.strip()}</small>'
                 f'<label>Always treat “{who}” on this account as a transfer'
                 f'<select name="merchant_transfer">{rule_choices}</select></label>')
    problem = f'<p class="notice" role="alert">{escape(error)}</p>' if error else ""
    return (
        f'<details class="inline-pop tx-drawer" open><summary class="sec-chip">Edit</summary>'
        f'<form method="post" action="{EDIT}" class="drawer-form tx-form">{problem}'
        + _hidden(f, token=token, row=r["row_id"])
        + f'<div class="tx-grid"><label>Category<select name="category">{cats}</select></label>'
        f'<label>New category<input name="new_category" maxlength="48" autocomplete="off" '
        f'value="{escape(attempt.get("new_category", ""))}" placeholder="e.g. Pets"></label>'
        '<button class="button secondary" name="action" value="add_category">Add category</button>'
        f'<label>Is this transaction a transfer?<select name="transfer">{choices}</select></label></div>'
        '<small class="tx-hint">Transfer = money between your own accounts; not counted as spending.</small>'
        + rules + '<div class="drawer-left"><button name="action" value="save">Save</button>'
        f'<a class="button secondary" href="{escape(_short_location(f))}#tx-{r["row_id"]}">Cancel</a></div>'
        '</form></details>')


DATA_UP = 'data-up="1" '


def _pick_menu(f, token, categories, current, *, row="", who="", rule=True, attempt=None, error=""):
    """The category menu of a row's chip, in the Accounts `.sec-menu` / `.sec-opt` look. One click on an emoji +
    category button posts it (no Save). The default button (first in tree order, so Enter in the name field) is
    the hidden "Add", never the first category."""
    attempt = attempt or {}
    def button(c):
        return (f'<button type="submit" name="pick" value="{escape(c)}" class="sec-opt{" active" if c == current else ""}">'
                f'{default_emoji(c)} {escape(c)}</button>')
    spend = [c for c in categories if not is_transfer_category(c)]
    moves = [c for c in categories if is_transfer_category(c)]
    buttons = "".join(button(c) for c in spend)
    none = (f'<button type="submit" name="pick" value="" class="sec-opt{" active" if current == "" else ""}">'
            '🏷️ Uncategorized</button>')
    problem = f'<p class="tx-menu-err" role="alert">{escape(error)}</p>' if error else ""
    apply = (f'<label class="check tx-apply"><input type="checkbox" name="apply" value="1"'
             f'{" checked" if attempt.get("apply") == "1" else ""}> Apply to all <strong class="tx-apply-who">'
             f'{escape(who)}</strong> on this account</label>') if rule else ""
    return (f'<form method="post" action="{EDIT}" class="sec-menu tx-menu">'
            + _hidden(f, token=token, row=row)
            + '<button type="submit" name="pick_new" value="1" class="sr" tabindex="-1" aria-hidden="true">Add</button>'
            + buttons + none
            + '<span class="tx-group" title="Money between your own accounts; not counted as spending">'
            'Not spending</span>' + "".join(button(c) for c in moves)
            + f'<span class="tx-new"><input name="new_category" maxlength="48" autocomplete="off" '
            f'placeholder="+ New category" aria-label="New category name" '
            f'value="{escape(attempt.get("new_category", ""))}">'
            '<button type="submit" name="pick_new" value="1" class="sec-opt">Add</button></span>'
            + apply + problem + '</form>')


def _chip_label(r):
    category = r["category"]
    if category:
        return f'{default_emoji(category)} {escape(category)}'
    if r["effective_transfer"]:
        return "↔️ Transfer"
    return "🏷️ Uncategorized"


def _category_cell(r, f, token, categories, *, up, opened, attempt, error):
    """The row's category chip + its popover (the menu itself is cloned from one <template> on open)."""
    can_rule = not r["pending"] and bool(r["merchant"])
    who = (r["clean_key"] or r["description"] or r["merchant"])[:40]
    origin = (_ONE_OFF_TIP if r.get("one_off") else _ORIGIN.get(r["category_source"]))
    tip = " · ".join(x for x in ("Change category", origin, _FLOW_WORDS.get(r["flow"], "")) if x)
    menu = (_pick_menu(f, token, categories, r["category"], row=r["row_id"], who=who, rule=can_rule,
                       attempt=attempt, error=error) if opened else "")
    return (f'<details class="inline-pop tx-pick{" up" if up else ""}"{" open" if opened else ""} '
            f'{DATA_UP if up else ""}data-row="{r["row_id"]}" data-cat="{escape(r["category"])}" data-who="{escape(who)}" '
            f'data-rule="{1 if can_rule else 0}"><summary class="sec-chip tx-chip'
            f'{"" if r["category"] or r["effective_transfer"] else " is-none"}" title="{escape(tip)}">'
            f'{_chip_label(r)} ▾</summary>{menu}</details>')


_FLOW_CHIP = {"in": "income (money in)", "out": "spending (money out)", "net": "the rows counted in Net"}


def _counted(r, flow):
    """True when the row is in the summary's figure for `flow` (the same rule as the totals in transactions.py)."""
    if r["pending"] or r["effective_transfer"] or r["flow"] == "Review card credit":
        return False
    amount = Decimal(r["amount"])
    if r["refund"]:                       # a refund lowers spending; it is not money in
        return flow in ("out", "net")
    return amount > 0 if flow == "in" else amount < 0 if flow == "out" else amount != 0


def _summary_card(currency, t, cmp, f):
    """Opening tag + compact per-currency summary; the caller appends the bars and </article>."""
    net = sign_of(t.net, currency)
    label = "🟢 Net saved" if net > 0 else "🔴 Net overspent" if net < 0 else "⚪ Net even"
    chips = "".join(f' <span class="partial-flag" title="Only the days with synced data are counted; nothing is '
                    f'extrapolated">{escape(n)}</span>' for n in cmp.notes)
    def item(flow, title, text):
        """One summary figure as a toggle: lists only the rows it counts (this currency); a second click clears."""
        active = f["flow"] == flow and f["currency"] == currency
        href = _location(dict(f, flow="", currency="") if active else dict(f, flow=flow, currency=currency))
        hint = "Click to show every transaction again" if active else "Click to list only these transactions"
        return (f'<a class="tx-sum-item{" is-active" if active else ""}" href="{escape(href)}"'
                f'{CURRENT if active else ""} title="{title}. {hint}">{text}</a>')

    line = ('<div class="tx-sum">'
            + item("in", "Money in; not verified income. Refunds in a category reduce spending instead. Transfers between "
                   "your own accounts are left out", f'💰 Income <strong>{fmt(t.credits, currency)}</strong>') + " "
            + item("out", "Money out. Pending items, transfers between your own accounts and card payments are left "
                   "out", f'💸 Spending <strong>{fmt(t.spending, currency)}</strong>') + " "
            + item("net", "Income minus spending for this period; not measured savings",
                   f'{label} <strong>{fmt(t.net, currency, absolute=True)}</strong>') + '</div>')
    confirm = ""
    if t.review_count:
        n = t.review_count
        active = f["review"] == "1" and f["currency"] == currency
        confirm = (f'<div class="tx-confirm"><a href="{escape(_location(dict(f, review="1", currency=currency)))}"'
                   f'{CURRENT if active else ""} title="Payments that arrived on a card with no '
                   f'matching payment from your bank yet; click to list them">⚠️ {n} card payment{"" if n == 1 else "s"} to confirm · '
                   f'{fmt(t.review, currency)}</a></div>')
    return (f'<article class="card tx-card"><div class="tx-card-head"><small>{escape(currency)}</small>{chips}</div>'
            + line + confirm)


def _short_location(f):
    """The page URL with only the non-default filters written (view always)."""
    defaults = {"period": DEFAULT_PERIOD, "pending": "1"}
    keep = {k: v for k, v in f.items() if k == "view" or (v != "" and v != defaults.get(k, ""))}
    return f"{TRANSACTIONS}?{urlencode(keep)}"


def _edit_href(f, row_id):
    """Short link that reopens this page with the row's drawer."""
    return f"{_short_location(f)}&edit={row_id}#tx-{row_id}"


def _owner_cell(r):
    """Young / Nanami pills with the Accounts classes; both active = Joint. Buttons belong to the page's one shared
    form (#tx-act) so a row costs a few hundred bytes, not a form. A click toggles this transaction only."""
    eff = r["eff_owner"]
    overridden = r["owner_override"] is not None and r["owner_override"] != r["owner"]
    pills = "".join(
        f'<button type="submit" form="tx-act" name="act" value="owner-{r["row_id"]}-{p}"'
        f' class="pill-btn{" active" if eff in (p, "Joint") else ""}"'
        f' aria-pressed="{"true" if eff in (p, "Joint") else "false"}">{p}</button>' for p in PEOPLE)
    cell = (f'<span class="inline-form owner-pills" title="Owner of this transaction (account owner: '
            f'{escape(r["owner"])})">{pills}</span>')
    if overridden:
        cell += (f' <button type="submit" form="tx-act" name="act" value="reset-{r["row_id"]}" class="icon-btn tx-reset"'
                 f' title="Overridden for this transaction. Reset to the account owner ({escape(r["owner"])})"'
                 f' aria-label="Reset owner to the account owner">↺</button>'
                 ' <span class="acct-sub tx-ovr">overridden</span>')
    return f'<td class="owner-cell">{cell}</td>'


def _moved_note(moved, f, allowed_views):
    """One line after an owner click that took the row out of the current view (validated, fixed wording)."""
    found = _MOVED.fullmatch(moved or "")
    if not found or f["view"] == "Household" or found[1] == f["view"]:
        return ""
    show = (f' · <a href="{escape(_location(dict(f, view="Household")) + "#tx-" + found[2])}">Show in Household</a>'
            if "Household" in allowed_views else "")
    where = "Now unassigned (no owner)" if found[1] == "Unspecified" else f"Moved to {found[1]}\'s view"
    return f'<p class="notice" role="status">{where}{show}</p>'


def _cats(f):
    return [n for n in f["cat"].split("\n") if n]


def _cat_location(f, names, currency):
    return _location(dict(f, cat="\n".join(names), currency=currency if names else ""))


def _bars(cmp, f, totals):
    """Spending by category: ONE stacked bar, then a legend of filter chips (active one highlighted, ✕ clears it).
    The comparison with the previous period of the same length is in each chip's tooltip."""
    c = cmp.currency
    if not cmp.current:
        return '<div class="acct-sub">📊 No posted spending reported.</div>'
    total = sum(cmp.current.values(), Decimal(0))
    prev_label = f"vs {cmp.prev_span.label}" if cmp.prev is not None else ""
    chosen = _cats(f) if f["currency"] == c else []
    folded = {n.casefold() for n in chosen}
    chips = []
    every = [n for n, _ in ordered(cmp.current)]
    for name, amount in ordered(cmp.current):
        active = name.casefold() in folded
        toggled = [n for n in chosen if n.casefold() != name.casefold()] if active else chosen + [name]
        alone = len(chosen) == 1 and active        # double-click: only this one, again = all
        others = [n for n in every if n.casefold() != name.casefold()]
        all_but = bool(others) and folded == {n.casefold() for n in others}   # Option-click: every category but this one, again = all
        chips.append(legend_chip(name, amount, total, c, _cat_location(f, toggled, c), active,
                                 tooltip(name, amount, total, c, cmp.prev, None, prev_label, ""),
                                 solo=_cat_location(f, [] if alone else [name], c),
                                 rest=_cat_location(f, [] if all_but else others, c)))
    if chosen:
        chips.append(f'<a class="tx-leg clear" href="{escape(_location(dict(f, cat="", currency="")))}" '
                     f'title="Show every category again">✕ Clear</a>')
    return (f'<section class="bars" aria-label="Spending by category in {escape(c)}">{stacked_bar(cmp.current, c)}'
            f'<div class="legend">{"".join(chips)}</div></section>')


def _amount(r):
    value = Decimal(r["amount"])
    shown = escape(fmt_exact(value, r["currency"]))
    if value == 0:
        return f'<span class="amt-zero">{shown}</span>'
    if r["effective_transfer"] or r["pending"]:
        return f'<span class="amt-neutral">{shown}</span>'
    return f'<span class="{"amt-in" if value > 0 else "amt-out"}">{shown}</span>'


def _logo(r, logo_dir):
    domain = domain_for(r["institution"], r["logo_domain"]) if logo_dir else ""
    if domain and cached_logo(logo_dir, domain, fetcher=None):  # cache only: no fetch at render
        return (f'<span class="logo-frame"><img class="inst-logo-img" src="/logo/{escape(domain)}" '
                'width="22" height="22" alt=""></span>')
    return fallback_svg(r["institution"])


def _row_listed(r, f, q, chosen):
    """The list filters (currency, search, category, minimum, flow, review): one rule for the list and the Cash flows chart."""
    if f["currency"] and f["currency"] != r["currency"]:
        return False
    if q and not any(q in r[k].casefold() for k in
                     ("description", "payee", "category", "nickname", "institution")) \
            and q not in _flow_label(r).casefold():
        return False
    if chosen and (r["category"] or "Uncategorized").casefold() not in chosen:
        return False
    if f["min"] and abs(Decimal(r["amount"])) <= Decimal(f["min"]):
        return False
    if f["flow"] and not _counted(r, f["flow"]):
        return False
    if f.get("rec") == "1" and not r["recurring"]:
        return False
    return f["review"] != "1" or r["flow"] == "Review card credit"


_FLOW_NOTE = {"in": "money in only", "out": "money out only", "net": "only the rows counted in Net"}
CASH_KINDS = frozenset(("checking", "savings", "saving", "cash", "credit card", "credit cards"))
CHART_MONTHS, CHART_MAX_MONTHS = 12, 36


def _cashflow(db, f, span, today, allowed_views, context, recurring=None):
    """The Cash flows block(s): the open view over the last 12 months (longer if the open period reaches back further),
    filtered by the same list filters as the rows below, with the open period highlighted and every month a link."""
    this = today.replace(day=1)
    first = min(add_months(this, -(CHART_MONTHS - 1)), span.start.replace(day=1))
    first = max(first, add_months(this, -(CHART_MAX_MONTHS - 1)))
    wide = period_snapshot(db, first, today + timedelta(days=1), f["view"], show_pending=False,
                           household_matching="Household" in allowed_views, context=context, recurring=recurring)
    q, chosen = f["q"].casefold().strip(), {n.casefold() for n in _cats(f)}
    rows = [r for r in wide.rows if _row_listed(r, dict(f, review=""), q, chosen)]
    note = "; ".join(x for x in (f'search “{f["q"]}”' if f["q"] else "", ", ".join(_cats(f)),
                                 f'larger than {f["min"]}' if f["min"] else "", _FLOW_NOTE.get(f["flow"], ""),
                                 "recurring charges only" if f.get("rec") == "1" else "") if x)
    href = lambda key: _location(dict(f, month=key, **{"from": "", "to": ""}))
    range_href = _location(dict(f, month="", **{"from": "FROMMONTH", "to": "TOMONTH"}))   # dashboard.js fills in a dragged range
    out = ""
    # Currencies come from the chart's own months, not the open period: a quiet period must not hide the history.
    for currency in sorted({r["currency"] for r in wide.rows if not r["pending"] and (not f["currency"] or r["currency"] == f["currency"])}):
        mine = [r for r in rows if r["currency"] == currency]
        seen = sorted({(r["posted_date"] or "")[:7] for r in wide.rows if r["currency"] == currency and not r["pending"]})
        if not seen:
            continue
        keys = month_keys(max(first, date.fromisoformat(seen[0] + "-01")), today)
        by = cashflow_flows(mine, keys)
        cash = [c for c in wide.coverage if c["currency"] == currency and c["linked"] and (c["kind"] or "").casefold() in CASH_KINDS]

        def partial_month(key):
            lo = (date.fromisoformat(key + "-01") - date(1970, 1, 1)).days * 86400
            return any(c["start_at"] is None or c["start_at"] > lo for c in cash)

        gaps = [dict(name=c["nickname"], since=None if c["start_at"] is None else utc_date(c["start_at"]))
                for c in cash if c["start_at"] is None or utc_date(c["start_at"]) > date.fromisoformat(keys[0] + "-01")]
        selected = {k for k in keys if date.fromisoformat(k + "-01") < span.end
                    and add_months(date.fromisoformat(k + "-01"), 1) > span.start}
        average = window_average(mine, max(span.start, first), span.end, today)        # the open period decides the average
        out += cashflow_section([(k, by[k]) for k in keys], currency, href=href, selected=selected,
                                partial={k for k in keys if partial_month(k)}, so_far=this.strftime("%Y-%m"),
                                gaps=gaps, filters_note=note, average=average,
                                average_text=cashflow_caption(span.label, average), range_href=range_href)
    return out


def _recurring_toggle(f):
    on = f["rec"] == "1"
    return ('<nav class="owner-tabs tx-tabs" aria-label="Recurring">'
            f'<a href="{escape(_location(dict(f, rec="" if on else "1")))}"{" aria-current=" + chr(34) + "page" + chr(34) if on else ""} '
            f'title="{"Show every transaction" if on else "Only charges that repeat (subscriptions, bills, memberships)"}">'
            '🔁 Recurring</a></nav>')


RECURRING_DAYS = 400        # a yearly charge needs a year and a bit of history to show up


def _recurring_panel(db, f, today, allowed_views, context, recurring):
    """Every recurring charge seen in the last ~13 months in this view: how often, the latest amount (and a price
    change), the cost per month, and when the next one is due (or that it seems to have stopped)."""
    snap = period_snapshot(db, today - timedelta(days=RECURRING_DAYS), today + timedelta(days=1), f["view"],
                           household_matching="Household" in allowed_views, context=context, recurring=recurring)
    seen = {}
    for r in snap.rows:
        s = r["recurring"]
        if s and not r["pending"] and (not f["currency"] or r["currency"] == f["currency"]):
            seen.setdefault(id(s), (s, r))
    if not seen:
        return ""
    items = sorted(seen.values(), key=lambda sr: (not sr[0].active(today), -sr[0].monthly_cost, sr[0].name.casefold()))
    per_month = {}
    lines = []
    for s, r in items:
        active = s.active(today)
        currency = r["currency"]
        if active:
            per_month[currency] = per_month.get(currency, Decimal(0)) + s.monthly_cost
        change = ""
        if s.price_change:
            up = s.price_change > 0
            change = (f' <span class="{"amt-out" if up else "amt-in"}" title="The charge before was '
                      f'{escape(fmt(s.previous_amount, currency))}">{"▲" if up else "▼"} was '
                      f'{escape(fmt(s.previous_amount, currency))}</span>')
        when = (f'next ~{s.next_date.isoformat()}' if active
                else f'<span title="No charge since {s.last_date.isoformat()}; it may have been cancelled">'
                     f'stopped? last {s.last_date.isoformat()}</span>')
        href = _location(dict(f, q=s.name[:100], rec="1", period="1y", month="", cat="", flow="", min="",
                              **{"from": "", "to": ""}))
        lines.append(
            f'<tr class="{"" if active else "tx-recur-off"}"><th scope="row"><a href="{escape(href)}">'
            f'{escape(default_emoji(r["category"]))} {escape(s.name)}</a>'
            f'<span class="acct-sub">{escape(r["nickname"])} · {escape(r["category"] or "Uncategorized")}</span></th>'
            f'<td>{escape(s.cadence)}</td>'
            f'<td class="num">{escape(fmt(s.amount, currency))}{change}</td>'
            f'<td class="num">{escape(fmt(s.monthly_cost, currency))}</td><td>{when}</td></tr>')
    total = " + ".join(f"{fmt(v, c)}/mo" for c, v in sorted(per_month.items())) or "none active"
    active_count = sum(1 for s, _r in items if s.active(today))
    return (f'<details class="tx-recurring"><summary><h3>🔁 Recurring charges</h3> '
            f'<span class="acct-sub">{active_count} active · about {escape(total)}</span></summary>'
            '<p class="acct-sub">Found from your history: the same merchant and account, a similar amount, at a regular '
            'gap (3 charges for weekly or monthly, 2 for yearly). Subscriptions only applies to these; a one-off charge '
            'at a subscription merchant shows as Shopping.</p>'
            '<div class="table-wrap"><table class="acct-table tx-table tx-compact"><thead><tr><th>Charge</th>'
            '<th>How often</th><th class="num">Latest</th><th class="num">Per month</th><th>When</th></tr></thead><tbody>'
            + "".join(lines) + '</tbody></table></div></details>')


def render_transactions(db, query, *, token, allowed_views, can_sync=False, today=None,
                        open_row=None, open_pick=None, attempt=None, error=None, logo_dir=None):
    """Return fragment for parent page()/send(); read DB in a single parent snapshot."""
    today = today or datetime.now(timezone.utc).date()
    data = _params(query, set(_FILTERS) | {"moved", "edit"})
    f = _filters(data, allowed_views)
    moved = _moved_note(data.get("moved"), f, allowed_views)
    if open_row is None and re.fullmatch(r"[1-9][0-9]{0,18}", data.get("edit", "")):
        open_row = int(data["edit"])        # the drawer is rendered only for this row: pages stay small
    context = category_context(db)
    recurring = Recurring(load_series(db))
    span = resolve_span(f, today, earliest_date(db))
    snap = period_snapshot(db, span.start, span.end, f["view"], show_pending=f["pending"] == "1",
                           household_matching="Household" in allowed_views, context=context, recurring=recurring)
    categories, manual = list_categories(db), manual_index(db)
    attempt = attempt or {}
    currencies = sorted({r["currency"] for r in snap.coverage} | ({f["currency"]} - {""}))
    stepper = ""
    if f["month"]:                         # an old month= link: the month stepper and a removable chip
        nav_args = lambda month: _location(dict(f, month=month))
        current_month = today.isoformat()[:7]
        next_link = (f'<a class="month-step" href="{escape(nav_args(month_add(f["month"], 1)))}" rel="next">'
                     f'{escape(month_label(month_add(f["month"], 1)))} →</a>' if f["month"] < current_month
                     else '<span class="month-step off">Current month</span>')
        stepper = (
            f'<nav class="month-nav" aria-label="Month"><a class="month-step" href="{escape(nav_args(month_add(f["month"], -1)))}" '
            f'rel="prev">← {escape(month_label(month_add(f["month"], -1)))}</a>'
            f'<strong>{escape(month_label(f["month"]))}</strong>{next_link}</nav>')
    search = (stepper + '<div class="tx-bar">' + period_tabs(f, _location) + recent_months(f, _location, today) + month_picker(f, _location, TRANSACTIONS, _hidden, today)
              + view_tabs(f, allowed_views, _location) + currency_tabs(f, currencies, _location)
              + pending_toggle(f, _location) + _recurring_toggle(f) + min_tabs(f, _location)
              + find_form(f, TRANSACTIONS, _hidden) + '</div>')
    sync = ""
    if can_sync and "Household" in allowed_views:
        sync = (f'<form method="post" action="{SYNC}" class="drawer-form">'
                + _hidden(f, token=token)
                + '<div class="drawer-left"><button title="Refreshes all linked accounts. Shares the balance sync '
                'quota.">Sync transactions</button></div></form>')
    coverage = []
    for r in snap.coverage:
        if r["end_at"] is not None:
            state = ("Synced for the whole period" if r["covered"] else "Synced for only part of this period")
            state += f' · {_stamp(r["start_at"])[:10]} to {_stamp(r["end_at"] - 1)[:10]} (UTC dates)'
        else:
            state = "Not synced yet" if r["linked"] else "Not linked; transaction data unavailable"
        coverage.append(f'<li>{escape(r["institution"])} · {escape(r["nickname"])}'
                        f' ({escape(r["currency"])}) — {state}</li>')
    comparisons = period_comparisons(db, span, f["view"], household_matching="Household" in allowed_views,
                                     today=today, context=context, snapshot=snap, recurring=recurring)
    totals = []
    for currency, t in sorted(snap.totals.items()):
        totals.append(_summary_card(currency, t, comparisons[currency], f)
                      + _bars(comparisons[currency], f, t) + '</article>')
    if not totals:
        summary = "<p>No posted data with sufficient coverage to report a zero.</p>"
    else:
        summary = '<div class="cards">' + "".join(totals) + "</div>" + notes_html()
    if not any(not r["pending"] for r in snap.rows) and totals:
        summary += '<p class="acct-sub">No posted transactions reported for this period in this view.</p>'
    summary += _cashflow(db, f, span, today, allowed_views, context, recurring)   # the trend the one-period card can't show
    summary += _recurring_panel(db, f, today, allowed_views, context, recurring)

    rows = []
    q = f["q"].casefold().strip()
    chosen = {n.casefold() for n in _cats(f)}

    def listed(r):
        return _row_listed(r, f, q, chosen)

    shown_rows = [r for r in snap.rows if listed(r)]
    hidden_rows = max(0, len(shown_rows) - ROW_CAP)
    shown_rows = shown_rows[:ROW_CAP]
    for index, r in enumerate(shown_rows):
        when = escape(r["posted_date"] or r["pending_date"])
        when_title = "Pending · provider or observed date" if r["pending"] else "Posted"
        payee = f' title="Payee: {escape(r["payee"])}"' if r["payee"] else ""
        marker = ('<span class="acct-sub tx-flag" title="Possible internal transfer · still counted. '
                  'If confirmed, mark each leg as Transfer.">↔️ possible transfer</span>' if r["suggested_transfer"] else "")
        label = _flow_label(r)
        flow = f'<span class="acct-sub tx-flow">{escape(label)}</span>' if label else ""
        shown = _category_cell(r, f, token, categories, up=index >= len(shown_rows) - 3,
                               opened=open_pick == r["row_id"], attempt=attempt, error=error if open_pick == r["row_id"] else "")
        drawer_row = ""
        if open_row == r["row_id"]:
            # The drawer opens in a row of its own below this one (like the Accounts drawer): the one-line row stays intact.
            edit = (f'<a class="sec-chip tx-edit" title="Close the editor" '
                    f'href="{escape(_short_location(f))}#tx-{r["row_id"]}">Close</a>')
            drawer_row = (f'<tr class="tx-drawer-row"><td colspan="6">'
                          f'{_drawer(r, f, token, categories, manual, attempt, error)}</td></tr>')
        else:
            edit = (f'<a class="sec-chip tx-edit" rel="nofollow" title="Edit this transaction" '
                    f'href="{escape(_edit_href(f, r["row_id"]))}">Edit</a>')
        rows.append(
            f'<tr class="acct-row" id="tx-{r["row_id"]}"><td class="date-cell" title="{when_title}">'
            f'<time datetime="{when}">{when}</time></td><th scope="row" class="acct-cell">'
            f'<div class="acct-with-logo">{_logo(r, logo_dir)}<div class="acct-info">'
            f'<span class="acct-name"{payee}><span class="tx-emoji" aria-hidden="true">{escape(r["emoji"] or default_emoji(r["category"], r["effective_transfer"]))}</span> {escape(r["description"] or "No description")}</span>'
            f'<span class="acct-sub tx-acct" title="SimpleFIN · {escape(r["institution"])} · {escape(r["nickname"])}">'
            f'{escape(r["nickname"])}</span></div></div></th>'
            + _owner_cell(r) +
            f'<td class="cat-cell">{shown}{flow}{_recurring_label(r)}{marker}</td>'
            f'<td class="num" title="{escape(r["currency"])}">{_amount(r)}</td>'
            f'<td class="act-cell">{edit}</td></tr>{drawer_row}')
    shared = (f'<form id="tx-act" method="post" action="{EDIT}" hidden>' + _hidden(f, token=token) + '</form>'
              + '<template id="tx-pick-tpl">' + _pick_menu(f, token, categories, None) + '</template>')
    table = (
        shared + '<div class="table-wrap tx-wrap"><table class="acct-table tx-table tx-compact"><thead><tr><th>Date</th>'
        '<th>Transaction</th><th>Owner</th><th>Category</th><th class="num">Amount</th>'
        '<th><span class="sr">Edit</span></th></tr></thead><tbody>'
        + "".join(rows) + "</tbody></table></div>" if rows else "<p>No transactions match this list.</p>")
    if hidden_rows:
        table += (f'<p class="acct-sub">Showing the newest {ROW_CAP:,} transactions; {hidden_rows:,} older ones are in '
                  'the totals but not listed. Pick a shorter period or search to narrow it.</p>')
    alert = f'<p class="notice" role="alert">{escape(error)}</p>' if error and open_pick is None else ""
    shown_names = {n for c in comparisons.values() for n in c.current}
    off_legend = [n for n in _cats(f) if n not in shown_names]
    cat_chip = (f'<p class="filter-chip">Category: {escape(", ".join(off_legend))} · '
                f'<a href="{escape(_location(dict(f, cat="")))}">✕ Clear</a></p>'
                if off_legend else "")      # an off-legend filter (e.g. an old link)
    flow_chip = (f'<p class="filter-chip">Showing {_FLOW_CHIP[f["flow"]]} only · '
                 f'<a href="{escape(_location(dict(f, flow="", currency="")))}">Clear filter</a></p>'
                 if f["flow"] else "")
    rec_chip = (f'<p class="filter-chip">Showing 🔁 recurring charges only · '
                f'<a href="{escape(_location(dict(f, rec="")))}">Clear filter</a></p>' if f["rec"] == "1" else "")
    review_chip = (f'<p class="filter-chip">Showing card payments to confirm only · '
                   f'<a href="{escape(_location(dict(f, review="", currency="")))}">Clear filter</a></p>'
                   if f["review"] == "1" else "")
    return (
        '<script defer src="/dashboard.js"></script>'
        '<section class="history" aria-labelledby="cash-flow"><h2 id="cash-flow">Monthly cash flow</h2>'
        + alert + moved + search + sync + '<div class="tx-tools">' + _auto_checkbox(db, f, token) + '</div>' + summary
        + '</section><section><h2>Transactions</h2>' + cat_chip + flow_chip + rec_chip + review_chip + table
        + info_box(coverage, can_sync=can_sync and "Household" in allowed_views,
                   categories_html=_categories_info(db, f, token)) + '</section>')


@dataclass(frozen=True)
class PostResult:
    location: str
    sync: bool = False
    include_pending: bool = False


def _classifier_action(db, data, f):
    """Toggle or run the classifier. Local only: the parent never routes this in hosted mode."""
    if data.get("enabled", "1") not in ("0", "1") or ("enabled" in data and data["action"] != "classifier"):
        raise RouteProblem(400, "Invalid classifier setting.")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if data["action"] == "classifier":
            turning_on = data.get("enabled") == "1"
            set_setting(db, "enabled", "1" if turning_on else "0")
            set_setting(db, "failures", 0)
            set_setting(db, "next_try_at", 0)
            set_setting(db, "status", "")
        else:  # an explicit "Classify now" clears an earlier pause/backoff
            set_setting(db, "failures", 0)
            set_setting(db, "next_try_at", 0)
    if data["action"] == "classify_now":
        run_classifier(db.execute("PRAGMA database_list").fetchone()[2], hosted=False)
    return PostResult(_location(f))


def post_transactions(db, path, body, *, token, allowed_views, can_sync=False):
    """Accept exact path and raw UTF-8 form bytes after parent HTTP guards.

    Owns edit BEGIN IMMEDIATE/commit; use a fresh connection. Sync only returns
    authorization + arguments; parent starts sync with no open DB transaction.
    """
    if path not in (EDIT, SYNC):
        raise RouteProblem(404, "Unknown transaction route.")
    if len(body) > 8192:
        raise RouteProblem(413, "Transaction form too large.")
    try:
        raw = body.decode("utf-8", "strict")
    except UnicodeError:
        raise RouteProblem(400, "Invalid transaction form.") from None
    keys = set(_FILTERS) | {"token"} | ({"row", "category", "new_category", "apply", "transfer",
                                         "merchant_transfer", "action", "enabled", "owner", "act",
                                         "pick", "pick_new"}
                                        if path == EDIT else {"include_pending"})
    data = _params(raw, keys)
    if not token or not secrets.compare_digest(data.get("token", "").encode("utf-8"), token.encode("utf-8")):
        raise RouteProblem(403, "Reload the transaction form and try again.")
    if "view" not in data:
        raise RouteProblem(400, "Choose an account view.")
    f = _filters(data, allowed_views, None)
    if "act" in data and path == EDIT:
        # A button of the page's shared form: "owner-<row>-<Person>" or "reset-<row>". Never mixed with row fields.
        act = re.fullmatch(r"(?:(owner)-([1-9][0-9]{0,18})-(Young|Nanami)|(reset)-([1-9][0-9]{0,18}))", data["act"])
        if not act or {"row", "action", "owner"} & data.keys():
            raise RouteProblem(400, "Invalid transaction action.")
        data = {k: v for k, v in data.items() if k != "act"} | (
            dict(action="owner", row=act[2], owner=act[3]) if act[1] else dict(action="owner_reset", row=act[5]))
    if path == SYNC:
        if not can_sync or "Household" not in allowed_views:
            raise RouteProblem(403, "Transaction sync not authorized or unavailable.")
        if data.get("include_pending", "1") not in ("0", "1"):
            raise RouteProblem(400, "Invalid pending option.")
        return PostResult(_location(f), True, True)       # pending items are always requested (and shown by default)
    if data.get("action") in ("classifier", "classify_now"):
        return _classifier_action(db, data, f)
    picked = [k for k in ("pick", "pick_new") if k in data]
    if picked:
        # The row chip's menu (one click saves). One choice per post; a typed name is only used by "Add".
        if len(picked) != 1 or "action" in data or data.get("pick_new", "1") != "1":
            raise RouteProblem(400, "Invalid category choice.")
        kind, value = picked[0], data[picked[0]]
        data = {k: v for k, v in data.items() if k not in ("pick", "pick_new")}
        data["action"] = kind
        if kind == "pick":
            data["category"] = value
            data.pop("new_category", None)
        elif kind == "pick_new":
            data.setdefault("new_category", "")
    row = data.get("row", "")
    if not re.fullmatch(r"[1-9][0-9]{0,18}", row) or int(row) > 2**63 - 1:
        raise RouteProblem(400, "Invalid transaction row.")
    action = data.get("action")
    if ((action in ("category", "rule") and "category" not in data)
            or (action == "transfer" and "transfer" not in data)
            or (action == "transfer_rule" and "merchant_transfer" not in data)
            or (action == "owner" and "owner" not in data)
            or data.get("apply", "1") != "1"):
        raise RouteProblem(400, "Incomplete transaction edit.")
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            span = resolve_span(f, datetime.now(timezone.utc).date(), earliest_date(db))
            if not edit_transaction(db, int(row), f["view"], f["month"] or span.month or "2000-01", action=action,
                                    span=(span.start, span.end),
                                    category=data.get("category", ""), transfer=data.get("transfer", ""),
                                    merchant_transfer=data.get("merchant_transfer", ""),
                                    new_category=data.get("new_category", ""), apply=data.get("apply") == "1",
                                    owner=data.get("owner", "")):
                raise RouteProblem(404, "Transaction not found in this view and period.")
            moved = None
            if action in ("owner", "owner_reset") and f["view"] != "Household":
                now = effective_owner_of(db, int(row))
                if now not in (f["view"], "Joint"):
                    moved = f"&moved={now}-{row}"      # the row left this view: say so on the next page
    except ValueError as exc:
        message = str(exc) or "Enter a printable category of up to 48 characters."
        try:
            picking = action in ("pick", "pick_new")
            body = render_transactions(db, urlencode(f), token=token, allowed_views=allowed_views,
                                       can_sync=can_sync, open_row=None if picking else int(row),
                                       open_pick=int(row) if picking else None, attempt=data, error=message)
        except Exception:
            body = None
        raise RouteProblem(422, message, body=body) from None
    return PostResult(_location(f) + (moved or "") + f"#tx-{row}")
