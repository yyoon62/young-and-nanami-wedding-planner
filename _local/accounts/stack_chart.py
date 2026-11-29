"""Projection chart (L32): where net worth comes from, as ONE stacked-area chart.

Assets stack above zero (cash & savings, investments, retirement, other assets), debt hangs below zero, and a thin
net-worth line rides over the stack. The colour of an entity never changes (the hues were run through the dataviz
validator in stacking order: debt, cash, investments, retirement; no CVD or normal-vision failure; aqua is below 3:1
on white, so the relief rule applies: visible end labels, a legend and the annual table). Everything is drawn from the
same per-year numbers the annual table prints, so the table is the chart's text twin.

The page's CSP blocks inline style attributes, so colours come from CSS classes (.stack-c-*) and every label is SVG text
placed by its own coordinates. A little script in dashboard.js adds the crosshair and tooltip; without it the chart,
legend, end labels and table all still read.
"""
from decimal import Decimal, localcontext
from html import escape
import json
import math

from tx_money import SYMBOLS, fmt_whole

PLOT_PX = 240            # CSS height of the plot; label positions are computed in these pixels
MAX_SAMPLES = 120
MIN_LABEL_PX = 16        # a band thinner than this gets no end label (the legend and tooltip carry it)

# key, legend/tooltip name, Balances field, side. Stack order bottom -> top above zero; debt is below zero.
BANDS = (("cash", "Cash & savings", "liquid"), ("investments", "Investments", "investments"),
         ("retirement", "Retirement", "retirement"), ("other", "Other assets", "unclassified"))
DEBT = ("debt", "Debt owed", "debt")
LEGEND_HINT = "Click to hide or show; Option-click to show only this"


def _nice_step(span, wanted=4):
    raw = span / wanted
    power = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 2.5, 5, 10):
        if raw <= factor * power:
            return factor * power
    return 10 * power


def compact(value, currency):
    """Axis ticks: full under 10,000, compact (K / M) past it."""
    symbol = SYMBOLS.get(currency, currency + " ")
    sign = "-" if value < 0 else ""
    a = abs(value)
    if a >= 1_000_000:
        text = f"{a / 1_000_000:g}M"
    elif a >= 10_000:
        text = f"{a / 1_000:g}K"
    else:
        text = f"{a:,.0f}"
    return f"{sign}{symbol}{text}"


def _x_ticks(years):
    """(year, label) ticks, evenly spaced from Today to the last year so a plain space-between layout is exact."""
    for count in (5, 4, 3, 2):
        if years % count == 0 and years // count >= 1:
            step = years // count
            if count <= 5:
                return [(i * step, "Today" if i == 0 else f"Year {i * step}") for i in range(count + 1)]
    return [(0, "Today"), (years, f"Year {years}")]


def _samples(points):
    step = max(1, -(-(len(points) - 1) // MAX_SAMPLES))
    idx = list(range(0, len(points), step))
    if idx[-1] != len(points) - 1:
        idx.append(len(points) - 1)
    return idx


def render(points, years, currency, money, *, unit_label=""):
    """The legend, plot, labels and the data the tooltip reads. `points` are projections.Point."""
    n = len(points) - 1
    with localcontext() as ctx:
        ctx.prec = 64
        values = lambda p: {key: max(Decimal(getattr(p.display, field)), Decimal(0)) for key, _, field in (*BANDS, DEBT)}
        idx = _samples(points)
        rows = [values(points[i]) for i in idx]
        top_value = max((sum(r[k] for k, _, _ in BANDS) for r in rows), default=Decimal(0))
        low_value = -max((r["debt"] for r in rows), default=Decimal(0))
        if top_value == 0 and low_value == 0:
            return ('<p class="stack-empty" role="note">Nothing to plot yet: add an account with a balance, '
                    'or set your income and spending below.</p>')
        step = _nice_step(float(top_value - low_value) or 1.0)
        # The frame hugs the data (a little air above and below); ticks sit on round numbers inside it. A small debt
        # therefore costs a sliver of height, not a quarter of the chart.
        pad = (top_value - low_value) * Decimal("0.04")
        axis_top = top_value + pad
        axis_bottom = low_value - pad if low_value < 0 else Decimal(0)
        span = (axis_top - axis_bottom) or Decimal(1)

        def y_of(v):                        # 0..1000 in the plot's own units
            return float((axis_top - v) / span * 1000)

        def x_of(i):
            return 1000.0 * points[i].month / n if n else 0.0

        stacks, running = [], [Decimal(0)] * len(idx)
        for key, label, _ in BANDS:         # bottom -> top
            lower = running
            running = [lo + r[key] for lo, r in zip(lower, rows)]
            stacks.append((key, label, lower, running))
        parts = []
        for key, label, lower, upper in stacks:
            if all(u == l for l, u in zip(lower, upper)):
                continue
            top = " ".join(f"{x_of(i):.1f},{y_of(u):.1f}" for i, u in zip(idx, upper))
            bottom = " ".join(f"{x_of(i):.1f},{y_of(l):.1f}" for i, l in reversed(list(zip(idx, lower))))
            parts.append(f'<polygon class="stack-band stack-c-{key}" data-series="{key}" points="{top} {bottom}"/>')
        if any(r["debt"] for r in rows):
            top = " ".join(f"{x_of(i):.1f},{y_of(Decimal(0)):.1f}" for i in idx)
            bottom = " ".join(f"{x_of(i):.1f},{y_of(-r['debt']):.1f}" for i, r in reversed(list(zip(idx, rows))))
            parts.insert(0, f'<polygon class="stack-band stack-c-debt" data-series="debt" points="{top} {bottom}"/>')
        net = " ".join(f"{x_of(i):.1f},{y_of(points[i].display.net_worth):.1f}" for i in idx)
        ticks = []
        value = math.ceil(float(axis_bottom) / step - 1e-9) * step
        while value <= float(axis_top) + 1e-9:
            ticks.append(value)
            value += step
        grid = "".join(f'<path class="stack-grid{" stack-zero" if abs(t) < 1e-9 else ""}" '
                       f'vector-effect="non-scaling-stroke" d="M0 {y_of(Decimal(str(t))):.1f}H1000"/>' for t in ticks)

        # labels: pixel-placed SVG text (exact, and not stretched with the plot)
        px = lambda v: float((axis_top - v) / span * PLOT_PX)
        ylabels = "".join(f'<text x="100%" dx="-4" y="{px(Decimal(str(t))) + 4:.1f}" text-anchor="end">'
                          f'{escape(compact(t, currency))}</text>' for t in ticks)
        ends = []
        for key, label, lower, upper in stacks + ([("debt", DEBT[1], [Decimal(0)] * len(idx),
                                                     [-r["debt"] for r in rows])] if any(r["debt"] for r in rows) else []):
            lo, hi = sorted((lower[-1], upper[-1]))
            if (hi - lo) / span * PLOT_PX >= MIN_LABEL_PX:
                mid = px((lo + hi) / 2)
                ends.append(f'<g class="stack-end" data-series="{key}"><circle class="stack-c-{key}" cx="6" cy="{mid:.1f}" r="4"/>'
                            f'<text x="16" y="{mid + 4:.1f}">{escape(label)}</text></g>')
        xs = _x_ticks(years)
        xlabels = "".join(f'<text x="{100 * y / years:.2f}%" y="14" text-anchor="{"start" if i == 0 else "end" if i == len(xs) - 1 else "middle"}">'
                          f'{escape(label)}</text>' for i, (y, label) in enumerate(xs))

        # the tooltip's data: yearly rows, preformatted (the script only ever uses textContent)
        table = []
        for y in range(years + 1):
            p = points[min(12 * y, n)]
            v = values(p)
            table.append({"when": "Today" if y == 0 else f"Year {y}",
                          "net": fmt_whole(p.display.net_worth, currency),
                          "parts": [[label, fmt_whole(v[key], currency), key]
                                    for key, label, _ in reversed(BANDS) if v[key]]
                                   + ([[DEBT[1], fmt_whole(-v["debt"], currency), "debt"]] if v["debt"] else [])})
        # what the legend filter redraws from (dashboard.js): every sample's value per series, so the axis can refit
        plot = {"x": [round(x_of(i), 1) for i in idx], "h": PLOT_PX, "sym": SYMBOLS.get(currency, currency + " "),
                "series": [{"k": k, "l": l, "d": "up", "v": [float(r[k]) for r in rows]}
                           for k, l, _ in BANDS if any(r[k] for r in rows)]
                          + ([{"k": DEBT[0], "l": DEBT[1], "d": "down", "v": [float(r["debt"]) for r in rows]}]
                             if any(r["debt"] for r in rows) else []),
                "net": [float(points[i].display.net_worth) for i in idx]}
        payload = escape(json.dumps({"rows": table, "years": years, "plot": plot}, separators=(",", ":")), quote=True)

        used = [(k, l) for k, l, _ in reversed(BANDS) if any(r[k] for r in rows)]
        if any(r["debt"] for r in rows):
            used.append((DEBT[0], DEBT[1]))
        legend = "".join(f'<li><button type="button" class="stack-lkey" data-series="{k}" aria-pressed="true" title="{LEGEND_HINT}">'
                         f'<span class="stack-key stack-c-{k}" aria-hidden="true"></span>{escape(l)}</button></li>' for k, l in used)
        legend += (f'<li><button type="button" class="stack-lkey" data-series="net" aria-pressed="true" title="{LEGEND_HINT}">'
                   '<span class="stack-line-key" aria-hidden="true"></span>Net worth</button></li>')
        start, end = points[0].display.net_worth, points[-1].display.net_worth
        summary = (f"Stacked areas of where net worth comes from, today to year {years}. Net worth goes from "
                   f"{money(start)} to {money(end)}. The annual table below lists every value.")
    return (
        f'<div class="stack-chart" data-chart="{payload}">'
        f'<ul class="stack-legend" aria-label="Chart key">{legend}</ul>'
        '<div class="stack-body">'
        f'<svg class="stack-yaxis" width="100%" height="{PLOT_PX}" aria-hidden="true">{ylabels}</svg>'
        '<div class="stack-plotcol">'
        '<svg class="stack-plot" viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" tabindex="0" '
        f'aria-labelledby="stack-title stack-desc"><title id="stack-title">Net worth by source, {escape(unit_label)}</title>'
        f'<desc id="stack-desc">{escape(summary)}</desc>{grid}{"".join(parts)}'
        f'<polyline class="stack-net" data-series="net" vector-effect="non-scaling-stroke" points="{net}"/>'
        '<path class="stack-cross" vector-effect="non-scaling-stroke" d="" hidden/></svg>'
        f'<svg class="stack-xaxis" width="100%" height="22" aria-hidden="true">{xlabels}</svg>'
        '<div class="stack-tip" role="status" hidden></div></div>'
        f'<svg class="stack-ends" width="100%" height="{PLOT_PX}" aria-hidden="true">{"".join(ends)}</svg>'
        '</div>'
        '<p class="sr stack-live" aria-live="polite"></p>'
        '</div>'
    )
