"""History chart (L19b): net worth over time as a stacked-area chart, in the same visual language as Projection and Scenarios.

Assets stack above zero, debts hang below it, a thin net-worth line rides over the stack, and the same crosshair, tooltip and
click-to-hide legend (dashboard.js) work on it. Two groupings: by type (cash & savings, investments, retirement, other, debt)
and by account (the biggest seven accounts keep their own colour, the rest fold into "Other accounts"). Time ranges
(3M, 6M, YTD, 1Y, All) are plain links, so the page needs no JavaScript to change them.

Values are exactly what the dated-totals table prints: every vertex is a saved date, each account's last saved balance is
carried forward to it (an account counts from its first saved date), and the lines between vertices are straight. Points
imported as estimates (source = 'estimate') are flagged in the tooltip and a note under the chart.
"""
from datetime import date, timedelta
from decimal import Decimal
from html import escape
import json
import math

from stack_chart import LEGEND_HINT, MIN_LABEL_PX, PLOT_PX, _nice_step, compact
from tx_money import SYMBOLS, fmt_whole

DEFAULT_RANGE = "30d"
RANGES = (("30d", "30D"), ("3m", "3M"), ("6m", "6M"), ("ytd", "YTD"), ("1y", "1Y"), ("3y", "3Y"), ("5y", "5Y"), ("all", "All"))
GROUPS = (("category", "By type"), ("account", "By account"))
CATEGORIES = (("cash", "Cash & savings"), ("investments", "Investments"), ("retirement", "Retirement"),
              ("other", "Other assets"))
SECTION_CATEGORY = {"Checking": "cash", "Savings": "cash", "Investments": "investments", "Retirement": "retirement"}
SLOTS = 7                       # accounts that keep their own colour; the rest are "Other accounts"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _day(text):
    return date.fromisoformat(text)


def _pretty(d):
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


def _start_for(range_key, last, first):
    if range_key == "ytd":
        start = date(last.year, 1, 1)
    elif range_key in ("30d", "3m", "6m", "1y", "3y", "5y"):
        start = last - timedelta(days={"30d": 30, "3m": 91, "6m": 182, "1y": 365, "3y": 1096, "5y": 1826}[range_key])
    else:
        start = first
    return max(start, first)


def _snapshots(points, currency):
    """[(date, {account_id: (amount, side, estimate)})] for this currency: one per saved date, last balance carried."""
    latest, out = {}, []
    ordered = sorted(points, key=lambda p: (p["asof"], p["account_id"]))
    dates = sorted({p["asof"] for p in ordered})
    by_date = {}
    for p in ordered:
        by_date.setdefault(p["asof"], []).append(p)
    touched = {p["account_id"] for p in ordered if p["currency"] == currency}
    for asof in dates:
        for p in by_date[asof]:
            if p["account_id"] in touched:
                latest[p["account_id"]] = (p["currency"], Decimal(p["balance"]), p["side"], _source(p) == "estimate")
        state = {a: (amt, side, est) for a, (cur, amt, side, est) in latest.items() if cur == currency}
        if state:
            out.append((_day(asof), state))
    return out


def _source(p):
    try:
        return p["source"]
    except (KeyError, IndexError):
        return None


def _month_ticks(first, last, span_days):
    """(date, label) ticks on month starts, evenly thinned to at most six, years shown on January and the first tick."""
    if span_days > 730:                          # several years: one tick per year (thinned), labelled with the year
        years = [date(y, 1, 1) for y in range(first.year, last.year + 1) if first <= date(y, 1, 1) <= last]
        if len(years) >= 2:
            step = -(-len(years) // 7)
            return [(d, str(d.year)) for d in years[::step]]
    months, y, m = [], first.year, first.month
    while date(y, m, 1) <= last:
        if date(y, m, 1) >= first:
            months.append(date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if span_days < 75 or len(months) < 2:        # short range: label a few evenly spaced dates instead
        count = 4 if span_days >= 20 else 2
        picks = [first + timedelta(days=round(span_days * i / count)) for i in range(count + 1)]
        return [(d, f"{MONTHS[d.month - 1]} {d.day}") for d in picks]
    step = -(-len(months) // 6)
    chosen = months[::step]
    return [(d, f"{MONTHS[d.month - 1]} {d.year}" if (i == 0 or d.month == 1) else MONTHS[d.month - 1])
            for i, d in enumerate(chosen)]


def render(points, info, currency, money, *, group="category", range_key="all", section_for=None, marks=(), marks_who=""):
    """The chart for one currency, or ("", None) when there is nothing to draw. `points`: history rows (account_id, asof,
    balance, currency, side[, source]); `info`: {account_id: (nickname, kind)}. Returns (html, data) where data has the table
    rows for the text twin: (dates, series [(key, label)], rows)."""
    snaps = _snapshots(points, currency)
    if len(snaps) < 2:
        return "", None
    full_snaps = snaps
    mark_value = {}
    if marks:
        # Rough net worth marks cover the time before account balances were saved. The account-level chart starts once
        # the accounts that began within 45 days of the first saved date are all present, so a half-covered first few
        # weeks does not drag the line down; marks stop where that chart starts.
        base = {a for a in snaps[0][1]} | {a for d, st in snaps if (d - snaps[0][0]).days <= 45 for a in st}
        begin = next(d for d, st in snaps if base <= set(st))
        snaps = [s for s in snaps if s[0] >= begin]
        mark_value = {d: v for d, v in marks if d < begin}
        snaps = [(d, {}) for d in sorted(mark_value)] + snaps       # a mark is a vertex with no account detail
    first_date, last_date = snaps[0][0], snaps[-1][0]
    start = _start_for(range_key, last_date, first_date)
    kept = [s for s in snaps if s[0] >= start]
    if kept and kept[0][0] != start and start > first_date:
        carried = [s for s in snaps if s[0] < start][-1]
        kept.insert(0, (start, carried[1]))      # the range's left edge shows what was held on that day
        if not carried[1]:
            mark_value[start] = mark_value[carried[0]]
    if len(kept) < 2:
        return "", None
    d0, d1 = kept[0][0], kept[-1][0]
    span = (d1 - d0).days or 1

    def category(account_id):
        kind = info.get(account_id, ("", ""))[1]
        sec = section_for(kind) if section_for else kind
        return SECTION_CATEGORY.get(sec, "other")

    # series: (key, label, direction). Colour follows the entity: account slots come from a fixed order, not the filter.
    if group == "account":
        final = full_snaps[-1][1]
        ranked = sorted(final, key=lambda a: (-final[a][0], a))
        slot_of = {a: f"acct{i + 1}" for i, a in enumerate(ranked[:SLOTS])}
        key_of = lambda a: slot_of.get(a, "acctx")
        names = {slot_of[a]: info.get(a, (f"Account {a}",))[0] for a in slot_of}
        names["acctx"] = "Other accounts"
        order = {k: i for i, k in enumerate([*slot_of.values(), "acctx"])}
        series = []
        for key in sorted({key_of(a) for _, st in kept for a in st}, key=order.get):
            for direction in ("up", "down"):
                has = any(key_of(a) == key and (side == "debt") == (direction == "down")
                          for _, st in kept for a, (amt, side, est) in st.items())
                if has:
                    label = ("Other debts" if key == "acctx" else names[key] + " (debt)") if direction == "down" else names[key]
                    series.append((key + ("d" if direction == "down" else ""), label, direction))
        def key_for(a, side):
            return key_of(a) + ("d" if side == "debt" else "")
    else:
        series = [(k, l, "up") for k, l in CATEGORIES if any(category(a) == k and side != "debt"
                                                              for _, st in kept for a, (_, side, _) in st.items())]
        if any(side == "debt" for _, st in kept for (_, side, _) in st.values()):
            series.append(("debt", "Debt", "down"))
        def key_for(a, side):
            return "debt" if side == "debt" else category(a)

    keys = [k for k, _, _ in series]
    rows, nets, flags = [], [], []
    for d, state in kept:
        vals = {k: Decimal(0) for k in keys}
        estimate = False
        for a, (amt, side, est) in state.items():
            vals[key_for(a, side)] += amt
            estimate = estimate or est
        up = sum((vals[k] for k, _, dr in series if dr == "up"), Decimal(0))
        down = sum((vals[k] for k, _, dr in series if dr == "down"), Decimal(0))
        rows.append((d, vals, up, down))
        rough = not state
        nets.append(mark_value[d] if rough else up - down)
        flags.append("rough" if rough else estimate)
    top_value = max((up for _, _, up, _ in rows), default=Decimal(0))
    low_value = -max((down for _, _, _, down in rows), default=Decimal(0))
    top_value = max(top_value, max(nets))
    low_value = min(low_value, min(nets))
    if top_value == 0 and low_value == 0:
        return "", None
    step_y = _nice_step(float(top_value - low_value) or 1.0)
    pad = (top_value - low_value) * Decimal("0.04")
    axis_top = top_value + pad
    axis_bottom = low_value - pad if low_value < 0 else Decimal(0)
    height = (axis_top - axis_bottom) or Decimal(1)

    y_of = lambda v: float((axis_top - v) / height * 1000)
    px = lambda v: float((axis_top - v) / height * PLOT_PX)
    xs = [1000.0 * (d - d0).days / span for d, *_ in rows]

    # vertices before `s0` are rough marks (net worth only): no account detail, so no bands there
    s0 = next((i for i, (d, st) in enumerate(kept) if st), len(kept))

    # bands: above zero in series order, below zero in series order
    bands, ends = [], []
    run_up = [Decimal(0)] * len(rows)
    run_down = [Decimal(0)] * len(rows)
    for key, label, direction in series:
        values = [r[1][key] for r in rows]
        if direction == "up":
            lower, upper = run_up, [lo + v for lo, v in zip(run_up, values)]
            run_up = upper
        else:
            lower, upper = run_down, [lo - v for lo, v in zip(run_down, values)]
            run_down = upper
        top = " ".join(f"{x:.1f},{y_of(u):.1f}" for x, u in list(zip(xs, upper))[s0:])
        bottom = " ".join(f"{x:.1f},{y_of(l):.1f}" for x, l in reversed(list(zip(xs, lower))[s0:]))
        bands.append(f'<polygon class="stack-band stack-c-{key}" data-series="{key}" points="{top} {bottom}"/>')
        lo, hi = sorted((lower[-1], upper[-1]))
        if (hi - lo) / height * PLOT_PX >= MIN_LABEL_PX:
            mid = px((lo + hi) / 2)
            ends.append(f'<g class="stack-end" data-series="{key}"><circle class="stack-c-{key}" cx="6" cy="{mid:.1f}" r="4"/>'
                        f'<text x="16" y="{mid + 4:.1f}">{escape(label if len(label) <= 24 else label[:23] + "…")}</text></g>')
    net_points = " ".join(f"{x:.1f},{y_of(n):.1f}" for x, n in list(zip(xs, nets))[max(s0 - 1, 0):])
    rough_line = ""
    if s0:       # dashed: rough marks up to (and joined to) the first account-level point
        rough_pts = " ".join(f"{x:.1f},{y_of(n):.1f}" for x, n in list(zip(xs, nets))[:s0 + 1])
        rough_line = (f'<polyline class="stack-net hist-rough" data-series="net" vector-effect="non-scaling-stroke" '
                      f'points="{rough_pts}"/>')
    ticks, value = [], math.ceil(float(axis_bottom) / step_y - 1e-9) * step_y
    while value <= float(axis_top) + 1e-9:
        ticks.append(value)
        value += step_y
    grid = "".join(f'<path class="stack-grid{" stack-zero" if abs(t) < 1e-9 else ""}" '
                   f'vector-effect="non-scaling-stroke" d="M0 {y_of(Decimal(str(t))):.1f}H1000"/>' for t in ticks)
    ylabels = "".join(f'<text x="100%" dx="-4" y="{min(px(Decimal(str(t))) + 4, PLOT_PX - 3):.1f}" text-anchor="end">'
                      f'{escape(compact(t, currency))}</text>' for t in ticks)
    tick_dates = _month_ticks(d0, d1, span)
    xlabels = "".join(
        f'<text x="{100 * (d - d0).days / span:.2f}%" y="14" text-anchor="'
        f'{"start" if i == 0 and (d - d0).days == 0 else "end" if i == len(tick_dates) - 1 and (d1 - d).days == 0 else "middle"}">'
        f'{escape(label)}</text>' for i, (d, label) in enumerate(tick_dates))

    # tooltip rows: preformatted text; the script only ever uses textContent
    table = []
    for (d, vals, up, down), net, est in zip(rows, nets, flags):
        parts = [[label, fmt_whole(vals[k], currency), k] for k, label, dr in reversed(series) if dr == "up" and vals[k]]
        parts += [[label, fmt_whole(-vals[k], currency), k] for k, label, dr in series if dr == "down" and vals[k]]
        note = f" · rough estimate{f' ({marks_who} only)' if marks_who else ''}" if est == "rough" else " · includes estimates" if est else ""
        table.append({"when": _pretty(d) + note, "net": fmt_whole(net, currency), "parts": parts})
    plot = {"x": [round(x, 1) for x in xs], "h": PLOT_PX, "sym": SYMBOLS.get(currency, currency + " "),
            "series": [{"k": k, "l": l, "d": dr, "v": [float(r[1][k]) for r in rows]} for k, l, dr in series],
            "net": [float(n) for n in nets], "start": s0}
    payload = escape(json.dumps({"rows": table, "years": len(rows) - 1, "plot": plot, "snap": True},
                                separators=(",", ":")), quote=True)
    shown = [s for s in reversed(series) if s[2] == "up"] + [s for s in series if s[2] == "down"]
    legend = "".join(f'<li><button type="button" class="stack-lkey" data-series="{k}" aria-pressed="true" title="{LEGEND_HINT}">'
                     f'<span class="stack-key stack-c-{k}" aria-hidden="true"></span>{escape(l)}</button></li>'
                     for k, l, dr in shown)
    legend += (f'<li><button type="button" class="stack-lkey" data-series="net" aria-pressed="true" title="{LEGEND_HINT}">'
               '<span class="stack-line-key" aria-hidden="true"></span>Net worth</button></li>')
    summary = (f"Stacked areas of net worth from {_pretty(d0)} to {_pretty(d1)}, "
               f"{'by account' if group == 'account' else 'by type'}. Net worth goes from "
               f"{fmt_whole(nets[0], currency)} to {fmt_whole(nets[-1], currency)}. The dated table below lists every value.")
    firsts = {}
    for d, state in snaps:
        for a in state:
            firsts.setdefault(a, d)
    late = max(firsts.values())
    early = sum(1 for f in firsts.values() if (late - f).days > 7)
    note = ""
    if early < len(firsts) and d1 >= late:
        note += (f'<p class="stack-caption hist-coverage">Only {early} of {len(firsts)} accounts have history before '
                 f'{_pretty(late)}. The others are counted from their first saved date, which makes the line step up.</p>')
    if s0:
        whose = (f"{escape(marks_who)}’s rough net worth, entered by hand. It is not the household total, and there is no "
                 "account detail") if marks_who else "rough net worth entered by hand (no account detail)"
        note += f'<p class="stack-caption hist-rough-note">The dashed line before the colored areas is {whose}.</p>'
    if any(f is True for f in flags):
        note += ('<p class="stack-caption hist-estimate">Includes estimated values (marked in the hover details): '
                 'points between real statements were drawn as a straight line.</p>')
    html = (
        f'<div class="stack-chart hist-chart" data-chart="{payload}">'
        f'<ul class="stack-legend" aria-label="Chart key">{legend}</ul>'
        '<div class="stack-body">'
        f'<svg class="stack-yaxis" width="100%" height="{PLOT_PX}" aria-hidden="true">{ylabels}</svg>'
        '<div class="stack-plotcol">'
        '<svg class="stack-plot" viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" tabindex="0" '
        f'aria-labelledby="hist-title-{escape(currency)} hist-desc-{escape(currency)}">'
        f'<title id="hist-title-{escape(currency)}">{escape(currency)} net worth history</title>'
        f'<desc id="hist-desc-{escape(currency)}">{escape(summary)}</desc>{grid}{"".join(bands)}'
        f'{rough_line}<polyline class="stack-net" data-series="net" vector-effect="non-scaling-stroke" points="{net_points}"/>'
        '<path class="stack-cross" vector-effect="non-scaling-stroke" d="" hidden/></svg>'
        f'<svg class="stack-xaxis" width="100%" height="22" aria-hidden="true">{xlabels}</svg>'
        '<div class="stack-tip" role="status" hidden></div></div>'
        f'<svg class="stack-ends" width="100%" height="{PLOT_PX}" aria-hidden="true">{"".join(ends)}</svg>'
        '</div>'
        '<p class="sr stack-live" aria-live="polite"></p>'
        f'{note}</div>'
    )
    twin = ([(k, l, dr) for k, l, dr in series],
            [(r[0], r[1], n, e) for r, n, e in zip(rows, nets, flags)])
    return html, twin
