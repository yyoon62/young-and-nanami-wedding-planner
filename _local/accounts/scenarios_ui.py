"""Scenarios tab (L33): a miniature of the public house-plan page inside Accounts, starting from the REAL balances.

Server-rendered, so it works without JavaScript: the sliders are one plain GET form (the URL carries every input, so a
link reproduces the view) and a button re-submits it. With JavaScript, dashboard.js fetches the same URL plus
`fragment=1` (debounced) and swaps in only the result area; the sliders themselves are never replaced, so a drag is
never interrupted.

Saved scenarios keep INPUTS only (scenarios_store); balances always come live from the accounts. Saving is a POST to
/scenarios with the same protections as every other form (server.py checks the token, or session + origin + CSRF on
the host). The save controls belong to one form (`#scn-save`) through the `form` attribute, so they can sit inside
the slider form without nesting forms; the slider values travel as hidden copies that dashboard.js keeps in step.
"""
from contextlib import closing
from datetime import date
from decimal import Decimal
from html import escape
import json
import re
import sqlite3
from urllib.parse import urlencode

import scenario_chart
import scenarios
import scenarios_store
from projections import available_currencies, eligible_accounts, load_assumptions, starting_balances
from tx_money import SYMBOLS, fmt_whole
from tx_periods import suggest_monthly

PATH = "/scenarios"


def default_currency(currencies):
    """The tab is built around the household's dollars; another currency is one click away."""
    return "USD" if "USD" in currencies else currencies[0]
ERRORS = {"name": "Give the scenario a short name (up to 40 characters).",
          "dup": "There is already a scenario with that name.",
          "limit": f"At most {scenarios_store.LIMIT} saved scenarios here; delete one first.",
          "gone": "That scenario no longer exists."}
TIMING = ("wedm", "buym", "childm")
FORM_ID = "scn-save"


# ---------------------------------------------------------------- formatting
def num(value):
    """A form value: integers without a point, otherwise up to 6 decimals."""
    if float(value) == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def in_text(m):
    if m == 0:
        return "now"
    if m % 12 == 0:
        return f"in {m // 12} year" + ("" if m == 12 else "s")
    if m < 12:
        return f"in {m} month" + ("" if m == 1 else "s")
    return f"in {round(m / 12, 1):g} years"


def show(field, value, currency):
    k = field.kind
    if k == "money":
        return fmt_whole(Decimal(round(value)), currency)
    if k == "months":
        return in_text(int(value)) if field.id not in ("gap", "jobdur", "job2dur") else duration(int(value))
    if k == "count":
        return f"{int(value)} " + ("child" if value == 1 else "children")
    if k == "pct":
        return f"{value:.1f}%"
    if k == "pct0":
        return f"{value:.0f}%"
    if k == "pct3":
        return f"{value:.3f}%"
    if k == "plain1":
        return f"${value:.1f}"
    return "On" if value else "Off"


def duration(m):
    if m == 0:
        return "for good"
    return f"{m // 12} year" + ("" if m == 12 else "s") if m % 12 == 0 else f"{m} month" + ("" if m == 1 else "s")


# ---------------------------------------------------------------- real data
def start(db, view, currency, section_for, today):
    """The household's real starting point: liquid = cash + savings + investments, retirement & other = retirement +
    unclassified, existing debt = every debt-side balance. All floats (the page's model is float)."""
    seed = starting_balances(eligible_accounts(db, view), currency, section_for, today)
    b = seed.balances
    return dict(seed=seed, liquid=float(b.cash + b.hysa + b.investments), retire=float(b.retirement + b.unclassified),
                debt=float(b.debt))


def context_defaults(db, view, currency, places, today, suggestions):
    """(defaults, note): the page's defaults, with take-home and living expenses from the real data when it has them:
    the saved Projection assumptions first, else the transaction suggestion, else the page's own placeholders.
    Projection's spending includes rent, the model's `living` does not, so the rent default is taken off it."""
    defaults, rent = dict(scenarios.DEFAULTS), scenarios.DEFAULTS["rent"]
    saved = db.execute("SELECT 1 FROM projection_assumptions WHERE view=? AND currency=?", (view, currency)).fetchone()
    income = spending = None
    note = "Take-home and living expenses are the page’s placeholders: set them in Details."
    if saved:
        a = load_assumptions(db, view, currency, places(currency))
        if a.income > 0 or a.spending > 0:
            income, spending, note = a.income, a.spending, "Take-home and spending come from your saved Projection assumptions."
    if income is None and suggestions:
        s = suggest_monthly(db, view, currency, today)
        if s.income is not None and (s.income > 0 or s.spending > 0):
            income, spending, note = s.income, s.spending, f"Take-home and spending are your recent average ({s.basis})."
    if income is not None:
        defaults["take"] = float(round(income))
        defaults["live"] = float(max(0, round(spending) - rent))
    return defaults, note


def resolve(db, params, view, currency, base, scenario_id):
    """(inputs, scenario or None). A form submit (`f`) carries every input; otherwise the saved scenario (if one is
    selected) or the defaults, with any single keys in the URL laid on top."""
    saved = scenarios_store.load(db, scenario_id, view, currency) if scenario_id else None
    keys = {k: params[k] for k in scenarios.BY_ID if k in params}
    if "f" in params:
        return scenarios.normalize(keys, base), saved
    if saved:
        return scenarios.normalize({**saved[1], **keys}, base), saved
    return scenarios.normalize(keys, base), saved


def years_of(params):
    try:
        years = int(params.get("years", "10"))
    except ValueError:
        return 10
    return years if years in scenarios.HORIZONS else 10


def scenario_id_of(params):
    raw = params.get("scenario", "")
    return int(raw) if re.fullmatch(r"[1-9][0-9]{0,17}", raw) else None


def same(a, b):
    return all(abs(float(a[k]) - float(b[k])) < 1e-6 for k in scenarios.DEFAULTS if k not in scenarios_store.NEVER_STORED)


# ---------------------------------------------------------------- urls
def url(scope, *, years=None, scenario=None, inputs=None, error=None, fragment=False):
    query = {"chart": "scenarios"}
    if str(scope) != "Household":
        query["view"] = str(scope)
    if scope.currency:
        query["currency"] = scope.currency
    if years and years != 10:
        query["years"] = str(years)
    if scenario:
        query["scenario"] = str(scenario)
    if inputs is not None:
        query["f"] = "1"
        query.update({k: num(inputs[k]) for k in scenarios.DEFAULTS})
    if error:
        query["scn_error"] = error
    if fragment:
        query["fragment"] = "1"
    return "/?" + urlencode(query) + ("" if fragment else "#net-worth")


# ---------------------------------------------------------------- pieces
def _slider(field, value, currency, *, form_attr=""):
    """A range input with its live value beside it. The range always contains the current value, on the step grid."""
    lo = min(field.lo, value)
    if value >= field.lo and field.step:
        lo = value - int((value - field.lo) / field.step + 1e-9) * field.step
        lo = round(lo, 6)
    hi = max(field.hi, value)
    ph = ' <span class="scn-ph" title="the page’s placeholder, not a decision">🧪</span>' if field.id in TIMING else ""
    hint = f' title="{escape(field.hint)}"' if field.hint else ""
    return (f'<label class="scn-field" data-id="{field.id}" data-kind="{field.kind}"{hint}>'
            f'<span class="scn-name">{escape(field.label)}{ph}</span>'
            f'<output class="scn-val">{escape(show(field, value, currency))}</output>'
            f'<input type="range" name="{field.id}" min="{num(lo)}" max="{num(hi)}" step="{num(field.step)}" '
            f'value="{num(value)}"></label>')


def _group(title, ids, inputs, currency):
    return (f'<div class="scn-card"><h3>{title}</h3>'
            + "".join(_slider(scenarios.BY_ID[i], inputs[i], currency) for i in ids) + '</div>')


def _pills(scope, saved_list, selected, years, token, currency):
    """Defaults plus one pill per saved scenario; each saved pill has its own small ✕ (a one-button POST form: no
    default-button surprise when Enter is pressed in the name box)."""
    def link(label, sid):
        return (f'<a href="{escape(url(scope, years=years, scenario=sid))}"'
                + (' aria-current="page"' if sid == selected else "") + f'>{label}</a>')

    def cross(item):
        fields = (("token", token), ("view", str(scope)), ("currency", currency), ("years", years), ("action", "delete"),
                  ("scenario", item["id"]), ("keep", selected or ""))
        hidden = "".join(f'<input type="hidden" name="{k}" value="{escape(str(v))}">' for k, v in fields)
        name = escape(item["name"], quote=True)
        return (f'<form method="post" action="{PATH}" class="scn-x-form">{hidden}'
                f'<button class="scn-x" title="Delete “{name}”" aria-label="Delete {name}">✕</button></form>')

    out = [link("⭐ Defaults", None)]
    out += [f'<span class="scn-pill{" scn-pill-on" if s["id"] == selected else ""}">{link(escape(s["name"]), s["id"])}{cross(s)}</span>'
            for s in saved_list]
    return f'<nav class="owner-tabs scn-pills" aria-label="Saved scenarios">{"".join(out)}</nav>'


def _hidden_copies(token, scope, currency, years, selected, inputs):
    out = [f'<input type="hidden" name="token" value="{escape(token)}">',
           f'<input type="hidden" name="view" value="{escape(str(scope))}">',
           f'<input type="hidden" name="currency" value="{escape(currency)}">',
           f'<input type="hidden" name="years" value="{years}">',
           f'<input type="hidden" name="scenario" value="{selected or ""}">']
    out += [f'<input type="hidden" name="{k}" value="{num(inputs[k])}" data-copy="{k}">' for k in scenarios.DEFAULTS]
    return "".join(out)


def _save_controls():
    """Save as new: the only way to save. Associated with #scn-save by the `form` attribute."""
    f = f'form="{FORM_ID}"'
    return (f'<div class="scn-savebar"><input {f} type="text" name="name" maxlength="{scenarios_store.NAME_MAX}" '
            f'placeholder="Name this plan…" aria-label="Name for a new saved scenario" autocomplete="off">'
            f'<button {f} name="action" value="save_as" class="scn-save">💾 Save as new</button></div>')


def _manage(selected, selected_name):
    if not selected:
        return '<p class="scn-note">Select a saved scenario above to rename it. Remove one with the ✕ on its pill.</p>'
    f = f'form="{FORM_ID}"'
    return (f'<div class="scn-manage"><input {f} type="text" name="new_name" maxlength="{scenarios_store.NAME_MAX}" '
            f'value="{escape(selected_name)}" aria-label="New name for this scenario" autocomplete="off">'
            f'<button {f} name="action" value="rename" class="secondary">✏️ Rename</button></div>')


def _presets(scope, inputs, years, selected):
    """One-click what-ifs for the income change: links to the same page with those inputs filled in (no JavaScript)."""
    take = inputs["take"]
    part = lambda share: float(round(take * share / 500) * 500)
    options = (("💼 Job loss, 2 years", dict(jobon=1, joblost=part(.4), jobm=30, jobdur=24)),
               ("🏡 Stay-at-home parent", dict(jobon=1, joblost=part(.5), jobm=int(inputs["childm"]), jobdur=0)),
               ("🏡 Stay-home 3 years, then back", dict(jobon=1, joblost=part(.5), jobm=int(inputs["childm"]), jobdur=36, job2on=0)),
               ("🔄 New job, lower pay", dict(jobon=1, joblost=part(.15), jobm=12, jobdur=0)),
               ("🔄 New job, higher pay", dict(jobon=1, joblost=-part(.15), jobm=12, jobdur=0)),
               ("✖️ No income change", dict(jobon=0, job2on=0)))
    links = "".join(f'<a href="{escape(url(scope, years=years, scenario=selected, inputs={**inputs, **changes}))}">{label}</a>'
                    for label, changes in options)
    return (f'<nav class="owner-tabs scn-presets" aria-label="Income change presets">{links}</nav>'
            '<p class="scn-note">Presets fill in the sliders below; adjust them to match. A negative amount is a raise.</p>')


def _details(scope, years, inputs, currency, income_note, selected, selected_name):
    sliders = lambda ids: "".join(_slider(scenarios.BY_ID[i], inputs[i], currency) for i in ids)
    job_on = "checked" if inputs["jobon"] else ""
    job2_on = "checked" if inputs["job2on"] else ""
    return (
        '<details class="stack-fold scn-details"><summary>⚙️ Details</summary><div class="scn-grid">'
        f'<div class="scn-card"><h3>💵 Income &amp; spending</h3>{sliders(("take", "live", "rent"))}'
        f'<p class="scn-note">{escape(income_note)} Living expenses leave out rent and the mortgage. 🧪 marks timing '
        'the page made up.</p></div>'
        f'<div class="scn-card"><h3>🏦 Mortgage &amp; home</h3>{sliders(("rate", "close", "tax", "ins", "maint", "util", "appr", "furn"))}</div>'
        f'<div class="scn-card"><h3>📈 Returns</h3>{sliders(("ret", "retr"))}</div>'
        f'<div class="scn-card"><h3>👶 Child costs</h3>{sliders(("birth", "childc", "childc3", "childc2", "childc4"))}</div>'
        f'<div class="scn-card"><h3>💼 What if: income changes</h3>{_presets(scope, inputs, years, selected)}'
        f'<label class="scn-check"><input type="checkbox" name="jobon" value="1" {job_on}> Income change is on</label>'
        f'{sliders(("joblost", "jobm", "jobdur"))}'
        f'<label class="scn-check"><input type="checkbox" name="job2on" value="1" {job2_on}> Second income change is on</label>'
        f'{sliders(("job2lost", "job2m", "job2dur"))}</div>'
        f'<div class="scn-card"><h3>🗂️ Saved scenarios</h3>{_manage(selected, selected_name)}</div>'
        '</div></details>')


def _tiles(v, model, verdict, net_end, net_now, years, currency):
    usd = lambda x: fmt_whole(Decimal(round(x)), currency)
    change = net_end - net_now
    when = verdict["when"]
    buy_note = (f"{usd(model.cash)} cash to buy" if v["buym"] <= years * 12
                else f"{usd(model.cash)} cash to buy, after this horizon")
    return ('<div class="stack-tiles">'
            f'<div class="stack-tile"><small>Net worth in {years} years</small><strong>{usd(net_end)}</strong>'
            f'<span class="stack-sub">{"+" if change >= 0 else "−"}{usd(abs(change))} from today</span></div>'
            f'<div class="stack-tile"><small>{verdict["icon"]} Lowest cash</small><strong>{usd(model.low_after)}</strong>'
            f'<span class="stack-sub">{escape(when)} · {escape(verdict["where"])}</span></div>'
            f'<div class="stack-tile"><small>🏠 Housing a month</small><strong>{usd(model.housing_at_buy)}</strong>'
            f'<span class="stack-sub">{buy_note}</span></div></div>')


def _events(v, model, currency):
    usd = lambda x: fmt_whole(Decimal(round(abs(x))), currency)
    out = []
    for month, kind, label, cash in scenarios.events(v, model):
        if kind == "wedding":
            text = f"−{usd(cash)}"
        elif kind == "house":
            text = f"−{usd(cash)} cash (down payment + closing + furnishing)"
        elif kind == "job":
            key = "job2" if label.endswith("2") else "job"
            sign = "−" if v[key + "lost"] >= 0 else "+"
            span = "from then on" if v[key + "dur"] == 0 else f"for {duration(int(v[key + 'dur']))}"
            text = f"{sign}{usd(v[key + 'lost'])}/mo {span}"
        else:
            text = f"−{usd(cash)} one-time, then {usd(v['childc'])}/mo for early years"
        out.append((month, kind, label, text))
    return out


def _table(model, debt, years, events, currency):
    usd = lambda x: fmt_whole(Decimal(round(x)), currency)
    by_year = {}
    for month, kind, label, _ in events:
        by_year.setdefault(month // 12, []).append(f"{scenario_chart.EVENT_ICON[kind]} {label}")
    rows = "".join(
        f'<tr><th scope="row">{"Today" if y == 0 else y}</th><td class="num">{usd(model.total[12 * y] - debt)}</td>'
        f'<td class="num">{usd(model.liquid[12 * y])}</td><td class="num">{usd(model.retire[12 * y])}</td>'
        f'<td class="num">{usd(model.equity[12 * y])}</td><td class="num">{usd(-debt)}</td>'
        f'<td>{escape(", ".join(by_year.get(y, [])))}</td></tr>' for y in range(years + 1))
    return ('<div class="table-wrap" tabindex="0" role="region" aria-label="Scrollable year-by-year table">'
            '<table class="acct-table"><caption>Balances at each year start · events in the year they happen.</caption>'
            '<thead><tr><th scope="col">Year</th><th scope="col" class="num">Net worth</th>'
            '<th scope="col" class="num">Cash &amp; savings</th><th scope="col" class="num">Retirement &amp; other</th>'
            '<th scope="col" class="num">Home equity</th><th scope="col" class="num">Existing debt</th>'
            f'<th scope="col">Events</th></tr></thead><tbody>{rows}</tbody></table></div>')


def results(v, begin, years, currency, *, error=None):
    """The part that changes with the sliders: verdict, tiles, chart, table. Returns the HTML."""
    usd = lambda x: fmt_whole(Decimal(round(x)), currency)
    model = scenarios.compute({**v, "liquid": begin["liquid"], "retire": begin["retire"]}, years * 12)
    verdict = scenarios.verdict({**v, "liquid": begin["liquid"], "retire": begin["retire"]}, model, usd)
    net_now = begin["liquid"] + begin["retire"] - begin["debt"]
    net_end = model.total[years * 12] - begin["debt"]
    events = _events(v, model, currency)
    horizon = "".join(
        f'<label class="scn-hz"><input type="radio" name="years" form="scn-form" value="{y}"' + (" checked" if y == years else "")
        + f'><span>{y}y</span></label>' for y in scenarios.HORIZONS)
    chart = scenario_chart.render(
        dict(liquid=model.liquid, retire=model.retire, equity=model.equity, total=model.total, debt=begin["debt"]),
        years, events, (model.low_month, model.low_after), currency,
        legend_extra=f'<span class="scn-hzs" role="radiogroup" aria-label="Horizon">{horizon}</span>')
    seed = begin["seed"]
    if seed.count:
        asof = f'📅 Balances as of <time>{seed.newest}</time>'
        if seed.oldest != seed.newest:
            asof += f' (oldest <time>{seed.oldest}</time>)'
        asof += (f' · today {usd(begin["liquid"])} cash &amp; savings + {usd(begin["retire"])} retirement &amp; other'
                 f' − {usd(begin["debt"])} existing debt')
    else:
        asof = 'No saved balances in this view: this scenario starts from zero.'
    note = f'<p class="notice" role="alert">{escape(ERRORS[error])}</p>' if error in ERRORS else ""
    return (note
            + f'<p class="scn-verdict scn-v{verdict["level"]}" role="status"><span aria-hidden="true">{verdict["icon"]}</span> '
              f'<strong>{verdict["word"]}</strong> · {escape(verdict["reason"])}</p>'
            + _tiles(v, model, verdict, net_end, net_now, years, currency)
            + f'<div class="net-chart">{chart}</div><p class="stack-caption">{asof} · illustrative, not a forecast</p>'
            + '<details class="stack-fold"><summary>🔢 The numbers, year by year</summary>'
            + _table(model, begin["debt"], years, events, currency) + '</details>')


def info():
    return ('<details class="nw-info"><summary>ℹ️ How to read this</summary><ul>'
            '<li>Same model as the public house-plan page: monthly steps, saving = take-home minus living, housing and '
            'child costs. Illustrative only, not advice or a forecast.</li>'
            '<li>Starts from your real balances: cash &amp; savings include brokerage investments; retirement &amp; '
            'other include unclassified assets. Existing debts are held flat below zero and count in net worth.</li>'
            '<li>The wedding, house and children are undecided, so they are sliders. 🧪 marks timing the page made up.</li>'
            '<li>The model has no taxes or inflation, and retirement gets no new deposits.</li></ul></details>')


# ---------------------------------------------------------------- the panel
def build(db, scope, currency, params, *, token, section_for, places, today, suggestions):
    """(html of the panel) for one (view, currency). `params` = the request's query (first values)."""
    view = str(scope)
    years = years_of(params)
    begin = start(db, view, currency, section_for, today)
    base, income_note = context_defaults(db, view, currency, places, today, suggestions)
    selected_id = scenario_id_of(params)
    inputs, saved = resolve(db, params, view, currency, base, selected_id)
    selected = selected_id if saved else None
    selected_name = saved[0] if saved else ""
    listing = scenarios_store.list_all(db, view, currency)
    error = params.get("scn_error")
    out = results(inputs, begin, years, currency, error=error)
    hidden_form = "".join(f'<input type="hidden" name="{k}" value="{escape(v)}">' for k, v in
                          (("view", view), ("chart", "scenarios"), ("f", "1"), ("scenario", str(selected or "")))
                          + ((("currency", scope.currency),) if scope.currency else ()))
    front = ('<div class="scn-grid scn-front">'
             + _group("💍 Wedding", ("wed", "wedm"), inputs, currency)
             + _group("🏠 House", ("price", "buym", "down"), inputs, currency)
             + _group("👶 Children", ("kids", "childm", "gap"), inputs, currency) + '</div>')
    return (
        f'<section class="history nw-proj scn" id="scn" data-symbol="{escape(SYMBOLS.get(currency, currency + " "))}" '
        'aria-labelledby="scn-heading">'
        '<h2 id="scn-heading" class="sr">Scenarios: wedding, house and children</h2>'
        '<div class="scn-top">' + _pills(scope, listing, selected, years, token, currency) + _save_controls() + '</div>'
        + f'<form method="get" action="/" class="scn-form" id="scn-form">{hidden_form}'
          f'<div id="scn-out" aria-live="polite">{out}</div>'
          f'<details class="stack-fold scn-events-fold" open><summary>🎛️ Wedding, house and children</summary>{front}</details>'
          '<button class="secondary scn-update">↻ Update</button>'
          f'{info()}{_details(scope, years, inputs, currency, income_note, selected, selected_name)}</form>'
        + f'<form method="post" action="{PATH}" id="{FORM_ID}">{_hidden_copies(token, scope, currency, years, selected, inputs)}</form>'
        '</section>')


def fragment(db, scope, currency, params, *, section_for, places, today, suggestions):
    """Only the result area, for the slider fetch."""
    view = str(scope)
    years = years_of(params)
    begin = start(db, view, currency, section_for, today)
    base, _ = context_defaults(db, view, currency, places, today, suggestions)
    inputs, _saved = resolve(db, params, view, currency, base, scenario_id_of(params))
    return results(inputs, begin, years, currency)


# ---------------------------------------------------------------- saving
def post(db_path, data, people):
    """After the server's POST guards. Returns (status, body, location): 303 back to the tab, or 422 for bad scope."""
    view, currency = data.get("view", ""), data.get("currency", "")
    if view not in ("Household", *people):
        return 422, "Unknown view.", None
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        currencies = available_currencies(eligible_accounts(db, view))
        if currency not in currencies:
            return 422, "Currency is unavailable in this view.", None
        from net_worth_ui import Scope
        scope = Scope(view, "scenarios", currency if currency != default_currency(currencies) else None)
        years = years_of(data)
        selected = scenario_id_of(data)
        action = data.get("action", "")
        inputs = scenarios.normalize({k: data[k] for k in scenarios.BY_ID if k in data})
        try:
            if action == "save_as":
                new = scenarios_store.create(db, view, currency, data.get("name", ""), inputs)
                return 303, "", url(scope, years=years, scenario=new)
            if action == "rename" and selected:
                scenarios_store.rename(db, selected, view, currency, data.get("new_name", ""))
                return 303, "", url(scope, years=years, scenario=selected, inputs=inputs)
            if action == "delete" and selected:
                scenarios_store.delete(db, selected, view, currency)
                keep = scenario_id_of({"scenario": data.get("keep", "")})
                keep = keep if keep and keep != selected else None
                return 303, "", url(scope, years=years, scenario=keep)
        except scenarios_store.Refused as exc:
            return 303, "", url(scope, years=years, scenario=selected, inputs=inputs, error=exc.code)
    return 422, "Unknown action.", None
