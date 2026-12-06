"""Accounts net worth block: History | Projection | Scenarios sub-tabs, currency chips, and the scope carried through links/forms.

Plain server-rendered links; no JavaScript. `Scope` is a `str` (the owner view, so existing code keeps working) that also
carries which sub-tab is open and which currency (if any) was chosen explicitly.
"""
from contextlib import closing
import re
import sqlite3
from html import escape
from urllib.parse import parse_qs, urlencode

import net_marks
from history import history_panel
from history_chart import DEFAULT_RANGE, GROUPS, RANGES
import projections_ui
import scenarios_ui
from projections import available_currencies, eligible_accounts

CHARTS = ("history", "projection", "scenarios")
ANCHOR = ""      # no #fragment: it jumped the clicked block to the top of the window; dashboard.js keeps the scroll instead
KEEP = object()


class Scope(str):
    """view + chart + currency. `str(scope)` is the view, so `scope == "Young"` and `f"{scope}"` behave as before."""

    def __new__(cls, view="Household", chart="history", currency=None, accounts=frozenset(), span=DEFAULT_RANGE, group="category"):
        scope = super().__new__(cls, view)
        scope.chart, scope.currency, scope.accounts = chart, currency, frozenset(accounts)
        scope.span, scope.group = span, group       # History chart: time range and grouping
        return scope

    def but(self, *, view=None, chart=None, currency=KEEP, accounts=KEEP, span=None, group=None):
        out = Scope(str(self) if view is None else view, self.chart if chart is None else chart,
                    self.currency if currency is KEEP else currency, self.accounts if accounts is KEEP else accounts,
                    self.span if span is None else span, self.group if group is None else group)
        out.db = self.db
        return out

    def toggled(self, account_id):
        """The History scope with this account added to (or removed from) the account filter."""
        return self.but(chart="history", accounts=self.accounts ^ {account_id})

    params = {}     # the request's query (first values); the Scenarios tab reads its inputs from it
    db = None       # database path, set for form-derived scopes so a redirect never points at a vanished currency

    def resolved_url(self):
        """The redirect target after a write: drop the currency if this view no longer has it (no 400 after a POST)."""
        scope = self
        if self.currency and self.db:
            with closing(sqlite3.connect(self.db)) as db:
                if self.currency not in available_currencies(eligible_accounts(db, str(self))):
                    scope = self.but(currency=None)
        return scope.url()

    def url(self, anchor=False):
        query = {}
        if self != "Household":
            query["view"] = str(self)
        if self.currency:
            query["currency"] = self.currency
        if self.chart != "history":
            query["chart"] = self.chart
        if self.accounts:
            query["acct"] = _ids(self.accounts)
        if self.chart == "history":
            if self.span != DEFAULT_RANGE:
                query["range"] = self.span
            if self.group != "category":
                query["group"] = self.group
        return "/" + ("?" + urlencode(query) if query else "") + (ANCHOR if anchor else "")


def _ids(accounts):
    return ",".join(str(i) for i in sorted(accounts))


def _parse_ids(text):
    """Account ids from "3,7", or None if malformed."""
    if text == "":
        return frozenset()
    if not re.fullmatch(r"[0-9]{1,19}(,[0-9]{1,19}){0,99}", text):
        return None
    return frozenset(int(i) for i in text.split(","))


def parse(query, people):
    """Scope from a query string, or ValueError(message) for a 400. Unknown parameters are ignored."""
    values = parse_qs(query, keep_blank_values=True)
    view, chart = values.get("view", ["Household"]), values.get("chart", ["history"])
    if len(view) != 1 or view[0] not in ("Household", *people):
        raise ValueError("Unknown inventory view.")
    if len(chart) != 1 or chart[0] not in CHARTS:
        raise ValueError("Unknown chart.")
    currency = values.get("currency")
    if currency is not None and (len(currency) != 1 or not re.fullmatch("[A-Z]{3}", currency[0])):
        raise ValueError("Unknown currency.")
    acct = values.get("acct", [""])
    accounts = _parse_ids(acct[0]) if len(acct) == 1 else None
    if accounts is None:
        raise ValueError("Unknown account filter.")
    span, group = values.get("range", [DEFAULT_RANGE]), values.get("group", ["category"])
    if len(span) != 1 or span[0] not in dict(RANGES):
        raise ValueError("Unknown time range.")
    if len(group) != 1 or group[0] not in dict(GROUPS):
        raise ValueError("Unknown grouping.")
    scope = Scope(view[0], chart[0], currency[0] if currency else None, accounts, span[0], group[0])
    scope.params = {k: v[0] for k, v in values.items() if v}
    return scope


def from_form(data, people, db_path=None):
    """The scope an account-table form was submitted from (hidden fields `view`, `nw_chart`, `nw_currency`)."""
    view = data.get("view", "Household")
    chart, currency = data.get("nw_chart", "history"), data.get("nw_currency", "")
    accounts = _parse_ids(data.get("nw_acct", "")) or frozenset()
    span, group = data.get("nw_range", DEFAULT_RANGE), data.get("nw_group", "category")
    scope = Scope(view if view in ("Household", *people) else "Household", chart if chart in CHARTS else "history",
                  currency if re.fullmatch("[A-Z]{3}", currency) else None, accounts,
                  span if span in dict(RANGES) else DEFAULT_RANGE, group if group in dict(GROUPS) else "category")
    scope.db = db_path
    return scope


def hidden(view):
    """Hidden inputs that carry owner view, open tab and chosen currency through an account-table POST."""
    out = f'<input type="hidden" name="view" value="{escape(str(view))}">'
    if isinstance(view, Scope):
        if view.chart != "history":
            out += f'<input type="hidden" name="nw_chart" value="{escape(view.chart)}">'
        if view.currency:
            out += f'<input type="hidden" name="nw_currency" value="{escape(view.currency)}">'
        if view.accounts:
            out += f'<input type="hidden" name="nw_acct" value="{_ids(view.accounts)}">'
        if view.chart == "history" and view.span != DEFAULT_RANGE:
            out += f'<input type="hidden" name="nw_range" value="{escape(view.span)}">'
        if view.chart == "history" and view.group != "category":
            out += f'<input type="hidden" name="nw_group" value="{escape(view.group)}">'
    return out


def projection_href(scope):
    return scope.url(anchor=True)


def _tabs(scope):
    def link(label, chart):
        target = scope.but(chart=chart)
        return (f'<a href="{escape(target.url(anchor=True) if chart == "history" else projection_href(target))}"'
                + (' aria-current="page"' if scope.chart == chart else "") + f'>{label}</a>')
    return (f'<nav class="owner-tabs nw-tabs" aria-label="Net worth chart">{link("History", "history")}'
            f'{link("Projection", "projection")}{link("Scenarios", "scenarios")}</nav>')


def _chips(scope, currencies):
    if len(currencies) < 2:
        return ""
    history = scope.chart == "history"
    chosen = scope.currency if history else (scope.currency or (scenarios_ui.default_currency(currencies)
                                                                if scope.chart == "scenarios" else currencies[0]))
    items = ([("All", None)] if history else []) + [(code, code) for code in currencies]
    links = "".join(
        f'<a href="{escape(scope.but(currency=code).url(anchor=True))}"'
        + (' aria-current="page"' if code == chosen else "") + f'>{escape(label)}</a>' for label, code in items)
    return f'<nav class="owner-tabs nw-chips" aria-label="Currency">{links}</nav>'


def history_controls(scope):
    """Time range and grouping chips above the History chart (plain links; the page reloads with the new choice)."""
    def chips(label, options, current, make):
        links = "".join(f'<a href="{escape(make(code).url())}"' + (' aria-current="page"' if code == current else "")
                        + f'>{escape(text)}</a>' for code, text in options)
        return f'<nav class="owner-tabs nw-chips hist-chips" aria-label="{label}">{links}</nav>'
    return ('<div class="hist-controls">' + chips("Time range", RANGES, scope.span, lambda c: scope.but(span=c))
            + chips("Group by", GROUPS, scope.group, lambda c: scope.but(group=c)) + '</div>')


def owner_links(db, scope, people):
    """Owner tabs: keep the chart; keep the currency only where the target view has it."""
    out = []
    for label in ("Household", *people):
        code = scope.currency if scope.currency in available_currencies(eligible_accounts(db, label)) else None
        target = scope.but(view=label, currency=code, accounts=frozenset())
        out.append(f'<a href="{escape(target.url(anchor=scope.chart != "history" or bool(code)))}"'
                   + (' aria-current="page"' if label == scope else "") + f'>{label}</a>')
    return "".join(out)


def account_filter(scope, names):
    """The "Showing: A, B · Show all accounts" bar above History when account names in the table were clicked."""
    if not scope.accounts:
        return ""
    chips = "".join(
        f'<a class="nw-acct-chip" href="{escape(scope.toggled(i).url())}" title="Remove from the filter">'
        f'{escape(names.get(i, f"Account {i}"))} <span aria-hidden="true">×</span>'
        f'<span class="sr"> (remove)</span></a>'
        for i in sorted(scope.accounts, key=lambda i: names.get(i, "").lower()))
    clear = escape(scope.but(accounts=frozenset()).url())
    return (f'<div class="nw-acct-filter" role="status"><span>History for:</span>{chips}'
            f'<a class="nw-acct-clear" href="{clear}">Show all accounts</a></div>')


def scenarios_args(projection):
    return dict(token=projection["token"], section_for=projection["section_for"], places=projection["places"],
                today=projection["today"],
                suggestions=projection.get("scenario_suggestions", projection["suggestions"]))


def scenarios_fragment(db, scope, projection):
    """Only the Scenarios result area (the slider fetch). ValueError(message) if the currency is not in this view."""
    currencies = available_currencies(eligible_accounts(db, str(scope)))
    if scope.currency and scope.currency not in currencies:
        raise ValueError("Currency is unavailable in this view.")
    args = scenarios_args(projection)
    args.pop("token")
    return scenarios_ui.fragment(db, scope, scope.currency or scenarios_ui.default_currency(currencies), scope.params, **args)


class Net:
    def __init__(self, links, html, currencies):
        self.links, self.html, self.currencies = links, html, currencies


def build(db, scope, people, *, timeline, money, has_backdated, projection=None, form_state=None, names=None,
          points=None, info=None):
    """Everything the Accounts page needs above the table. ValueError(message) if the currency is not in this view.

    The Projection panel is built only when that tab is open. `projection` = the server-side inputs it needs
    (token, section_for, places, today, suggestions); `form_state` = (attempted values, errors) after a refused save."""
    currencies = available_currencies(eligible_accounts(db, scope))
    if scope.currency and scope.currency not in currencies:
        raise ValueError("Currency is unavailable in this view.")
    if scope.chart == "projection":
        attempted, errors = form_state or (None, None)
        panel = projections_ui.embed(db, str(scope), scope.currency or currencies[0], attempted=attempted, errors=errors,
                                     **{k: v for k, v in projection.items() if k != "scenario_suggestions"})
    elif scope.chart == "scenarios":
        panel = scenarios_ui.build(db, scope, scope.currency or scenarios_ui.default_currency(currencies), scope.params,
                                    **scenarios_args(projection))
    else:
        stacked = None
        if points is not None:
            found = {c: net_marks.for_view(db, str(scope), c) for c in currencies}
            marks = {c: m for c, (m, _) in found.items()}
            who = {c: w for c, (_, w) in found.items()}
            stacked = dict(points=points, info=info or {}, group=scope.group, range=scope.span, marks=marks, marks_who=who,
                           section_for=(projection or {}).get("section_for"), controls=history_controls(scope))
        panel = account_filter(scope, names or {}) + history_panel(
            timeline, money, has_backdated=has_backdated, currency=scope.currency, chart=stacked)
    html = (f'<div id="net-worth" class="nw"><div class="nw-bar">{_tabs(scope)}{_chips(scope, currencies)}</div>'
            f'{panel}</div>')
    return Net(owner_links(db, scope, people), html, currencies)
