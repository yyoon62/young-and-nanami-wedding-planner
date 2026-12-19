"""Subscriptions chart: how much you have paid in all, as a cumulative line (a step up at every regular charge).

Server-rendered SVG and JavaScript-free, in the same look as the other charts (hairline grid, 2px line, compact axis
ticks): one series, so no legend box and the title names it; the end value is labelled directly, each month end is a
hover/tap marker with a native tooltip (this month, so far), and a table under the chart lists the same numbers. It counts
the regular charges of every subscription in the list, cancelled ones included (money already spent), and starts at zero
on the first day of its window (6 months or 1 year).
"""
from datetime import date, timedelta
from html import escape

from stack_chart import _nice_step, compact
from tx_money import fmt

RANGES = (("6m", "6M", 6), ("1y", "1Y", 12))
DEFAULT_RANGE = "1y"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
PLOT_PX = 200


def _month_start(d, back):
    index = d.year * 12 + d.month - 1 - back
    return date(index // 12, index % 12 + 1, 1)


def _next_month(d):
    return _month_start(d, -1)


def window(today, key):
    months = next(m for k, _l, m in RANGES if k == key)
    return _month_start(today, months - 1), today


def render(items, today, range_key, links):
    """`items`: the page's subscription Items (any state). `links(range_key)` -> href for a range tab."""
    start, end = window(today, range_key)
    by_currency = {}
    for i in items:
        c = i.row["currency"]
        for day, amount, _rid in i.series.rows:
            if start <= day <= end:
                by_currency.setdefault(c, []).append((day, amount))
    tabs = ('<nav class="owner-tabs tx-tabs" aria-label="Chart range">' + "".join(
        f'<a href="{escape(links(k))}"{" aria-current=" + chr(34) + "page" + chr(34) if k == range_key else ""}>{label}</a>'
        for k, label, _m in RANGES) + '</nav>')
    if not by_currency:
        return ""
    currency = max(by_currency, key=lambda c: sum(a for _d, a in by_currency[c]))
    charges = sorted(by_currency[currency])
    other = len(by_currency) - 1
    days = max((end - start).days, 1)
    total = sum(a for _d, a in charges)
    top = float(total)
    step = _nice_step(top or 1.0)
    axis_top = (int(top / step) + 1) * step if top else step

    def y_px(v):
        return PLOT_PX - float(v) / axis_top * PLOT_PX

    def x_pct(d):
        return 100.0 * (d - start).days / days

    # the step path (percent x via a 0..1000 viewBox, stretched), cumulative after each charge day
    path, running, last_x = [f"M0 {PLOT_PX}"], 0, 0.0
    for day, amount in charges:
        x = 1000.0 * (day - start).days / days
        path.append(f"H{x:.1f}")
        running += amount
        path.append(f"V{y_px(running):.1f}")
        last_x = x
    path.append("H1000")
    # month rows: what was paid in each month and so far, shown in the tooltips and the table
    rows, cursor, so_far = [], start, 0
    while cursor <= end:
        nxt = _next_month(cursor)
        month_total = sum(a for d, a in charges if cursor <= d < nxt)
        so_far += month_total
        edge = min(nxt - timedelta(days=1), end)
        rows.append((cursor, edge, month_total, so_far))
        cursor = nxt
    grid, ylabels, t = [], [], 0.0
    while t <= axis_top + 1e-9:
        y = y_px(t)
        grid.append(f'<path class="stack-grid{" stack-zero" if t == 0 else ""}" vector-effect="non-scaling-stroke" d="M0 {y:.1f}H1000"/>')
        ylabels.append(f'<text x="100%" dx="-4" y="{min(y + 4, PLOT_PX - 3):.1f}" text-anchor="end">{escape(compact(t, currency))}</text>')
        t += step
    xlabels = []
    for n, (first, _edge, _m, _s) in enumerate(rows):
        pct = x_pct(first)
        label = MONTHS[first.month - 1] + (f" ’{first.year % 100:02d}" if n == 0 or first.month == 1 else "")
        xlabels.append(f'<text x="{pct:.2f}%" y="14" text-anchor="{"start" if n == 0 else "middle"}">{label}</text>')
    marks = []
    for first, edge, month_total, so_far_here in rows:
        tip = (f"{MONTHS[first.month - 1]} {first.year}: {fmt(month_total, currency)} this month · "
               f"{fmt(so_far_here, currency)} so far")
        marks.append(f'<g class="sub-pt"><title>{escape(tip)}</title><circle class="sub-hit" cx="{x_pct(edge):.2f}%" '
                     f'cy="{y_px(so_far_here):.1f}" r="13"/><circle class="sub-dot" cx="{x_pct(edge):.2f}%" '
                     f'cy="{y_px(so_far_here):.1f}" r="4"/></g>')
    months_done = max(len(rows), 1)
    avg = total / months_done
    end_label = (f'<text class="sub-endtext" x="100%" dx="-6" y="{max(y_px(total) - 10, 12):.1f}" text-anchor="end">'
                 f'{escape(fmt(total, currency))}</text>')
    table = "".join(f'<tr><th scope="row">{MONTHS[f.month - 1]} {f.year}</th><td class="num">{escape(fmt(m, currency))}</td>'
                    f'<td class="num">{escape(fmt(s, currency))}</td></tr>' for f, _e, m, s in rows)
    summary = (f"Line chart of what the subscriptions in this list cost in all, from {MONTHS[start.month - 1]} {start.year} "
               f"to today: {fmt(total, currency)}, about {fmt(avg, currency)} a month. The table under it lists each month.")
    note = (f'<p class="acct-sub">{other} other currenc{"y" if other == 1 else "ies"} not charted.</p>' if other else "")
    return (
        '<section class="sub-chart" aria-labelledby="sub-chart-h"><div class="sub-chart-head">'
        f'<h3 id="sub-chart-h">📈 Spent on subscriptions</h3>{tabs}</div>'
        f'<p class="bkt-note"><strong>{escape(fmt(total, currency))}</strong> since {MONTHS[start.month - 1]} {start.day}, '
        f'{start.year} · about {escape(fmt(avg, currency))} a month · regular charges of every subscription found, '
        'cancelled ones included.</p>'
        '<div class="sub-chart-body">'
        f'<svg class="stack-yaxis" width="100%" height="{PLOT_PX}" aria-hidden="true">{"".join(ylabels)}</svg>'
        '<div class="stack-plotcol">'
        f'<svg class="stack-plot sub-plot" viewBox="0 0 1000 {PLOT_PX}" preserveAspectRatio="none" role="img" '
        f'aria-label="{escape(summary)}">{"".join(grid)}'
        f'<path class="sub-line" vector-effect="non-scaling-stroke" d="{"".join(path)}"/></svg>'
        f'<svg class="sub-over" width="100%" height="{PLOT_PX}">{end_label}{"".join(marks)}</svg>'
        f'<svg class="stack-xaxis" width="100%" height="22" aria-hidden="true">{"".join(xlabels)}</svg></div></div>'
        f'{note}<details class="nw-info"><summary>Table</summary><div class="table-wrap">'
        '<table class="acct-table tx-table tx-compact"><thead><tr><th>Month</th><th class="num">That month</th>'
        f'<th class="num">So far</th></tr></thead><tbody>{table}</tbody></table></div></details></section>')
