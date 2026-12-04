"""Click targets for the /transactions filters (L26 part 11): plain links in the Accounts `.owner-tabs` look, no
dropdowns, every state in the query string. Pure functions: `loc(filters)` builds a URL, `hidden(filters)` the hidden
inputs of the one small search form."""
from html import escape

from transactions import VIEWS
from tx_periods import month_label
from tx_range import NAMES, PERIODS, TILES

PEOPLE = ("Young", "Nanami")


def _tab(label, href, active, title=""):
    """An Accounts-style tab: `.owner-tabs a`, the active one marked aria-current."""
    return (f'<a href="{escape(href)}"{" aria-current=" + chr(34) + "page" + chr(34) if active else ""}'
            f'{" title=" + chr(34) + escape(title) + chr(34) if title else ""}>{label}</a>')


def view_after_click(view, person):
    """The Accounts rule for the person pills: a click toggles that person; both or neither = Household."""
    chosen = {view} & set(PEOPLE) ^ {person}
    return next(iter(chosen)) if len(chosen) == 1 else "Household"


def view_tabs(f, allowed_views, loc):
    """Young / Nanami. Household is neither pill active (or both toggled on). A pill the viewer may not open is
    shown but inert."""
    tabs = []
    for person in PEOPLE:
        target = view_after_click(f["view"], person)
        title = (f"Show only {person}'s transactions (joint accounts included)" if f["view"] != person
                 else "Back to the whole household")
        if target in allowed_views:
            tabs.append(_tab(person, loc(dict(f, view=target)), f["view"] == person, title))
        elif f["view"] == person:        # the viewer may not leave this view: show it as selected, not clickable
            tabs.append(f'<span class="cur" aria-current="page">{person}</span>')
        else:
            tabs.append(f'<span class="off" aria-disabled="true">{person}</span>')
    return f'<nav class="owner-tabs tx-tabs tx-views" aria-label="Whose transactions">{"".join(tabs)}</nav>'


def currency_tabs(f, currencies, loc):
    """Only when the data has more than one currency; each tab narrows the list (and its card) to that currency."""
    if len(currencies) < 2:
        return ""
    tabs = [_tab("All", loc(dict(f, currency="")), not f["currency"], "Every currency")]
    tabs += [_tab(escape(c), loc(dict(f, currency=c)), f["currency"] == c, f"Only {c} transactions") for c in currencies]
    return f'<nav class="owner-tabs tx-tabs tx-cur" aria-label="Currency">{"".join(tabs)}</nav>'


def pending_toggle(f, loc):
    on = f["pending"] == "1"
    return (f'<nav class="owner-tabs tx-tabs" aria-label="Pending">'
            + _tab("⏳ Pending", loc(dict(f, pending="0" if on else "1")), on,
                   "Showing pending transactions, if fetched. Click to hide" if on
                   else "Show pending transactions, if fetched") + '</nav>')


def find_form(f, action, hidden):
    keep = {k: v for k, v in f.items() if k != "q"}
    return (f'<form method="get" action="{action}" class="tx-find" data-autofilter role="search">{hidden(keep)}'
            f'<input type="search" name="q" value="{escape(f["q"])}" maxlength="100" placeholder="🔎 Find" '
            'aria-label="Find a merchant, account or category" autocomplete="off"></form>')


def period_tabs(f, loc):
    """30d · 90d · 6m · YTD · 1y · All as links. With an old `month=` link no tile is lit and a removable chip names
    the month (the stepper above it walks months)."""
    tabs = "".join(_tab(TILES[key], loc(dict(f, period=key, month="", **{"from": "", "to": ""})),
                        not f["month"] and not f["from"] and f["period"] == key,
                        NAMES[key].capitalize()) for key in PERIODS)
    chip = ""
    if f["month"]:
        chip = (f'<a class="filter-chip tx-monthchip" href="{escape(loc(dict(f, month="")))}" '
                f'title="Back to the rolling periods">📅 {escape(month_label(f["month"]))} ✕</a>')
    return f'<nav class="owner-tabs tx-tabs tx-periods" aria-label="Period">{tabs}</nav>{chip}'


def recent_months(f, loc, today):
    """This month, last month and the one before as one-click tabs (Dec · Nov · Oct); a second click goes back to
    the rolling periods."""
    here = today.year * 12 + today.month - 1
    tabs = []
    for n in range(here, here - 3, -1):
        m = f"{n // 12:04d}-{n % 12 + 1:02d}"
        on = f["from"] == f["to"] == m
        target = dict(f, month="", **{"from": "", "to": ""}) if on else dict(f, month="", **{"from": m, "to": m})
        tabs.append(_tab(escape(month_label(m)[:3]), loc(target), on,
                         "Back to the rolling periods" if on else month_label(m)))
    return f'<nav class="owner-tabs tx-tabs tx-recent" aria-label="Recent months">{"".join(tabs)}</nav>'


def _range_label(f):
    first, last = month_label(f["from"]), month_label(f["to"])
    return first if f["from"] == f["to"] else f"{first} – {last}"


def month_picker(f, loc, action, hidden, today):
    """One "📅 Months" button: the last twelve months as one-click links, and From / To for any other range."""
    here = today.year * 12 + today.month - 1
    months = [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(here - 11, here + 1)]
    grid = "".join(_tab(escape(month_label(m)[:3]) + (f" {m[2:4]}" if m[5:] == "01" or m == months[0] else ""),
                        loc(dict(f, month="", **{"from": m, "to": m})),
                        f["from"] == f["to"] == m, month_label(m)) for m in months)
    keep = {k: v for k, v in f.items() if k not in ("month", "from", "to", "period")}
    form = (f'<form method="get" action="{action}" class="tx-range">{hidden(keep)}'
            f'<label>From <input type="text" name="from" value="{escape(f["from"])}" placeholder="YYYY-MM" '
            f'pattern="[0-9]{{4}}-[0-9]{{2}}" maxlength="7" required></label>'
            f'<label>To <input type="text" name="to" value="{escape(f["to"])}" placeholder="YYYY-MM" '
            f'pattern="[0-9]{{4}}-[0-9]{{2}}" maxlength="7"></label><button>Show</button></form>')
    active = bool(f["from"])
    summary = f'📅 {escape(_range_label(f))}' if active else "📅 Months"
    clear = (f'<a class="filter-chip tx-monthchip" href="{escape(loc(dict(f, **{"from": "", "to": ""})))}" '
             'title="Back to the rolling periods" aria-label="Clear the month range">✕</a>' if active else "")
    return (f'<details class="tx-months{" on" if active else ""}"><summary>{summary}</summary>'
            f'<div class="tx-months-pop"><nav class="owner-tabs tx-tabs tx-month-grid" aria-label="Month">{grid}</nav>'
            f'{form}</div></details>{clear}')


def min_tabs(f, loc):
    """List-only filter: transactions larger than $500 / $1,000 / $5,000 / $10,000 (money in or out). Click again to clear."""
    tabs = "".join(_tab(label, loc(dict(f, min="" if f["min"] == value else value)), f["min"] == value,
                        f"Only transactions larger than {label[5:]}" if f["min"] != value else "Show all amounts")
                   for value, label in (("500", "&gt; $500"), ("1000", "&gt; $1,000"),
                                  ("5000", "&gt; $5,000"), ("10000", "&gt; $10,000")))
    return f'<nav class="owner-tabs tx-tabs" aria-label="Amount">{tabs}</nav>'
