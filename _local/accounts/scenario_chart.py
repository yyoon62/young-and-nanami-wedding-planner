"""Scenarios chart (L33): projected net worth over time with the life events on the time axis.

Same visual language and the same crosshair/tooltip script as the Projection chart (stack_chart.py): server-rendered
SVG, validated fixed colours in `.stack-c-*`, 2px surface gaps, hairline grid, legend plus direct end labels, and a
`data-chart` payload that dashboard.js turns into a tooltip. Above zero: cash & savings, retirement & other, home
equity. Below zero: existing debt (held flat) and, when cash runs out, the shortfall (never clamped away). A 2px net
worth line rides over the stack. Event emoji sit on the time axis; the lowest-cash point is a labelled dot.

Palette (dataviz validator, stacking order debt, cash, retirement, equity): all checks pass, CVD >= 20, normal >= 24;
green is under 3:1 on white, so the relief rule applies (end labels, legend, tooltip and the annual table).
"""
from html import escape
import json
import math

from stack_chart import LEGEND_HINT, MIN_LABEL_PX, PLOT_PX, _nice_step, _x_ticks, compact
from tx_money import SYMBOLS, fmt_whole

MAX_SAMPLES = 120
EVENT_ICON = {"wedding": "💍", "house": "🏠", "child": "👶", "job": "💼"}


def _step(months):
    return max(1, -(-months // MAX_SAMPLES))


def _when(m):
    return "Today" if m == 0 else f"Year {m / 12:g} · month {m}"


def render(series, horizon_years, events, low, currency, *, unit_label="Today’s dollars", legend_extra=""):
    """`series`: dict of per-month lists (index = month from today, length >= months+1): liquid, retire, equity, total
    (the model's, before debt) and `debt` (a positive number, held flat). `events`: [(month, kind, label, text)].
    `low`: (month, cash). Returns the chart HTML."""
    months = horizon_years * 12
    debt = series["debt"]
    step = _step(months)
    idx = list(range(0, months + 1, step))
    if idx[-1] != months:
        idx.append(months)
    cash = [max(series["liquid"][m], 0.0) for m in idx]
    short = [-min(series["liquid"][m], 0.0) for m in idx]
    other = [series["retire"][m] for m in idx]
    home = [max(series["equity"][m], 0.0) for m in idx]
    top_value = max((c + o + h for c, o, h in zip(cash, other, home)), default=0.0)
    low_value = -(debt + max(short, default=0.0))
    if top_value == 0 and low_value == 0:
        return ('<p class="stack-empty" role="note">Nothing to plot yet: add an account with a balance, '
                'or set the sliders.</p>')
    span_raw = top_value - low_value
    step_y = _nice_step(span_raw or 1.0)
    pad = span_raw * 0.04
    axis_top = top_value + pad
    axis_bottom = low_value - pad if low_value < 0 else 0.0
    span = (axis_top - axis_bottom) or 1.0

    def y_of(v):
        return (axis_top - v) / span * 1000

    def px(v):
        return (axis_top - v) / span * PLOT_PX

    def x_of(i):
        return 1000.0 * idx[i] / months

    n = len(idx)
    pts = lambda tops: " ".join(f"{x_of(i):.1f},{y_of(v):.1f}" for i, v in enumerate(tops))

    def band(key, lower, upper):
        top = pts(upper)
        bottom = " ".join(f"{x_of(i):.1f},{y_of(v):.1f}" for i, v in reversed(list(enumerate(lower))))
        return f'<polygon class="stack-band stack-c-{key}" data-series="{key}" points="{top} {bottom}"/>', (lower[-1], upper[-1])

    zero = [0.0] * n
    stacks, running = [], zero
    for key, label, values in (("cash", "Cash & savings", cash), ("retirement", "Retirement & other", other),
                               ("home", "Home equity", home)):
        upper = [r + v for r, v in zip(running, values)]
        if any(values):
            stacks.append((key, label, running, upper))
        running = upper
    below = []
    if debt:
        below.append(("debt", "Existing debt", zero, [-debt] * n))
    if any(short):
        base = [-debt] * n
        below.append(("short", "Cash shortfall", base, [b - s for b, s in zip(base, short)]))
    parts, ends = [], []
    for key, label, lower, upper in below + stacks:
        poly, (lo_end, hi_end) = band(key, lower, upper)
        parts.append(poly)
        lo, hi = sorted((lo_end, hi_end))
        if (hi - lo) / span * PLOT_PX >= MIN_LABEL_PX:
            mid = px((lo + hi) / 2)
            ends.append(f'<g class="stack-end" data-series="{key}"><circle class="stack-c-{key}" cx="6" cy="{mid:.1f}" r="4"/>'
                        f'<text x="16" y="{mid + 4:.1f}">{escape(label)}</text></g>')
    net_values = [series["total"][m] - debt for m in idx]
    net = pts(net_values)
    ticks, value = [], math.ceil(axis_bottom / step_y - 1e-9) * step_y
    while value <= axis_top + 1e-9:
        ticks.append(value)
        value += step_y
    grid = "".join(f'<path class="stack-grid{" stack-zero" if abs(t) < 1e-9 else ""}" '
                   f'vector-effect="non-scaling-stroke" d="M0 {y_of(t):.1f}H1000"/>' for t in ticks)
    ylabels = "".join(f'<text x="100%" dx="-4" y="{min(px(t) + 4, PLOT_PX - 3):.1f}" text-anchor="end">{escape(compact(t, currency))}</text>'
                      for t in ticks)
    xs = _x_ticks(horizon_years)
    xlabels = "".join(
        f'<text class="{"scn-xmid" if 0 < i < len(xs) - 1 and i % 2 else ""}" x="{100 * y / horizon_years:.2f}%" y="14" '
        f'text-anchor="{"start" if i == 0 else "end" if i == len(xs) - 1 else "middle"}">'
        f'{escape(label)}</text>' for i, (y, label) in enumerate(xs))

    # life events on the time axis (an own row under the year labels); a second event close by is nudged sideways
    marks, last_pct, nudge = [], -100.0, 0
    for month, kind, label, text in events:
        if month > months:
            continue
        pct = 100 * month / months
        nudge = nudge + 1 if pct - last_pct < 4 else 0
        last_pct = pct
        anchor = "start" if pct < 2 else "end" if pct > 98 else "middle"
        marks.append(f'<text class="scn-event" x="{pct:.2f}%" dx="{nudge * 20}" y="18" text-anchor="{anchor}">'
                     f'{EVENT_ICON[kind]}<title>{escape(f"{label}, {_when(month)}: {text}")}</title></text>')

    lines = "".join(f'<path class="scn-evline" vector-effect="non-scaling-stroke" d="M{1000 * month / months:.1f} 0V1000"/>'
                    for month, *_ in events if month <= months)
    # the lowest-cash point (what the verdict rests on) as a labelled dot, pixel-placed over the plot
    over = ""
    low_month, low_cash = low
    if low_month <= months:
        lm = min(low_month, months)
        level = (-debt + low_cash) if low_cash < 0 else low_cash
        pct = 100 * lm / months
        flip = pct > 55
        over = (f'<svg class="scn-over" width="100%" height="{PLOT_PX}" aria-hidden="true">'
                f'<circle class="scn-low" cx="{pct:.2f}%" cy="{px(level):.1f}" r="5"/>'
                f'<text class="scn-low-text" x="{pct:.2f}%" dx="{-9 if flip else 9}" y="{max(14, px(level) - 9):.1f}" '
                f'text-anchor="{"end" if flip else "start"}">Lowest cash {escape(fmt_whole(round(low_cash), currency))}'
                f'</text></svg>')

    # tooltip rows: every sample, preformatted (the script only ever uses textContent)
    by_sample = {}
    for month, kind, label, text in events:
        for k, m in enumerate(idx):
            if m <= month < (idx[k + 1] if k + 1 < n else months + 1):
                by_sample.setdefault(k, []).append([f"{EVENT_ICON[kind]} {label}", text, "event"])
    table = []
    for k, m in enumerate(idx):
        rows = [[label, fmt_whole(round(v), currency), key] for label, v, key in (
            ("Home equity", home[k], "home"), ("Retirement & other", other[k], "retirement"),
            ("Cash & savings", cash[k], "cash")) if round(v)]
        if debt:
            rows.append(["Existing debt", fmt_whole(round(-debt), currency), "debt"])
        if short[k]:
            rows.append(["Cash shortfall", fmt_whole(round(-short[k]), currency), "short"])
        table.append({"when": _when(m), "net": fmt_whole(round(net_values[k]), currency), "parts": rows + by_sample.get(k, [])})
    # what the legend filter redraws from (dashboard.js): every sample's value per series, so the axis can refit
    plot = {"x": [round(x_of(i), 1) for i in range(n)], "h": PLOT_PX, "sym": SYMBOLS.get(currency, currency + " "),
            "series": [{"k": k, "l": l, "d": "up", "v": [round(u - lo, 2) for lo, u in zip(lw, up)]} for k, l, lw, up in stacks]
                      + [{"k": k, "l": l, "d": "down", "v": [round(lo - u, 2) for lo, u in zip(lw, dn)]} for k, l, lw, dn in below],
            "net": [round(v, 2) for v in net_values],
            "low": {"level": round(level, 2)} if low_month <= months else None}
    payload = escape(json.dumps({"rows": table, "years": n - 1, "plot": plot}, separators=(",", ":")), quote=True)

    used = [(key, label) for key, label, *_ in reversed(stacks)] + [(key, label) for key, label, *_ in below]
    # each series is a toggle: click its legend item to hide or show it (dashboard.js); without JavaScript it is a plain key
    legend = "".join(f'<li><button type="button" class="stack-lkey" data-series="{k}" aria-pressed="true" '
                     f'title="{LEGEND_HINT}"><span class="stack-key stack-c-{k}" aria-hidden="true"></span>{escape(l)}</button></li>'
                     for k, l in used)
    legend += ('<li><button type="button" class="stack-lkey" data-series="net" aria-pressed="true" title="' + LEGEND_HINT + '">'
               '<span class="stack-line-key" aria-hidden="true"></span>Net worth</button></li>')
    summary = (f"Stacked areas of projected net worth, today to year {horizon_years}: cash and savings, retirement and "
               f"other, home equity above zero; existing debt and any cash shortfall below. Net worth goes from "
               f"{fmt_whole(round(net_values[0]), currency)} to {fmt_whole(round(net_values[-1]), currency)}. "
               "The year-by-year table below lists every value.")
    return (
        f'<div class="stack-chart scn-chart" data-chart="{payload}">'
        f'<div class="scn-legendrow"><ul class="stack-legend" aria-label="Chart key">{legend}</ul>{legend_extra}</div>'
        '<div class="stack-body">'
        f'<svg class="stack-yaxis" width="100%" height="{PLOT_PX}" aria-hidden="true">{ylabels}</svg>'
        '<div class="stack-plotcol">'
        '<svg class="stack-plot" viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" tabindex="0" '
        f'aria-labelledby="stack-title stack-desc"><title id="stack-title">Projected net worth, {escape(unit_label)}</title>'
        f'<desc id="stack-desc">{escape(summary)}</desc>{grid}{"".join(parts)}{lines}'
        f'<polyline class="stack-net" data-series="net" vector-effect="non-scaling-stroke" points="{net}"/>'
        '<path class="stack-cross" vector-effect="non-scaling-stroke" d="" hidden/></svg>'
        f'{over}'
        f'<svg class="stack-xaxis" width="100%" height="22" aria-hidden="true">{xlabels}</svg>'
        f'<svg class="scn-events" width="100%" height="26" role="img" aria-label="Life events">{"".join(marks)}</svg>'
        '<div class="stack-tip" role="status" hidden></div></div>'
        f'<svg class="stack-ends" width="100%" height="{PLOT_PX}" aria-hidden="true">{"".join(ends)}</svg>'
        '</div>'
        '<p class="sr stack-live" aria-live="polite"></p>'
        '</div>'
    )
