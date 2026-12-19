"""Subscriptions chart: what you have paid in all and what is still to come, stacked by category.

A cumulative stacked area (one step up at every charge) in the look of the other charts: server-rendered SVG, no
JavaScript, hairline grid, a legend of the categories (the seven biggest keep their own colour, the rest fold into "More
categories"; colours follow the category, ranked over the whole list, so filtering never repaints), month-end markers with a
native tooltip (that month by category, and so far), the totals labelled, and a table fold with the same numbers.

Left of the "Today" line is money already spent (every regular charge of the subscriptions in view, cancelled ones included).
Right of it, shown lighter, is what the ones you still pay should cost: each active subscription's next charge and every one
after it at its current price. A subscription you marked cancelled, or that seems to have stopped, is not projected. Forecast
off, 6 months or a year ahead; past 6 months or a year back; subscriptions only or with the other recurring charges (rent...).
"""
from datetime import date, timedelta
from html import escape

from stack_chart import _nice_step, compact
from tx_money import fmt
from tx_range import add_months
from tx_recurring import GROUP_EMOJI

RANGES = (("6m", "6M", 6), ("1y", "1Y", 12))
AHEAD = (("off", "Off", 0), ("6m", "6M", 6), ("1y", "1Y", 12))
DEFAULT_RANGE, DEFAULT_AHEAD = "1y", "6m"
SLOTS = ("acct1", "acct2", "acct3", "acct4", "acct5", "acct6", "acct7")     # the validated categorical colours
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
PLOT_PX = 220
MORE = "More categories"
STEP_DAYS = {"weekly": 7, "every 2 weeks": 14}
STEP_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


def _month_start(d, back):
    index = d.year * 12 + d.month - 1 - back
    return date(index // 12, index % 12 + 1, 1)


def window(today, range_key, ahead_key):
    months = next(m for k, _l, m in RANGES if k == range_key)
    ahead = next(m for k, _l, m in AHEAD if k == ahead_key)
    return _month_start(today, months - 1), (add_months(today, ahead) if ahead else today)


def future_charges(item, today, end):
    """[(date, amount)] still expected from an active subscription: its next charge and every one after, at today's price."""
    s = item.series
    if not item.active or item.cancelled_on:
        return []
    out, k = [], 0
    nxt = max(s.next_date, today + timedelta(days=1))        # an overdue one is imminent: tomorrow, once
    while nxt <= end:
        out.append((nxt, s.amount))
        k += 1
        if s.cadence in STEP_MONTHS:
            nxt = add_months(s.next_date, STEP_MONTHS[s.cadence] * k)
            nxt = max(nxt, today + timedelta(days=1)) if nxt <= today else nxt
        else:
            nxt = s.next_date + timedelta(days=STEP_DAYS[s.cadence] * k)
        if nxt <= out[-1][0]:
            nxt = out[-1][0] + timedelta(days=1)
    return out


def _step(xs, ys):
    """Points of a step line through (xs[i], ys[i]): flat, then up at the next x."""
    pts = [(xs[0], ys[0])]
    for i in range(1, len(xs)):
        pts += [(xs[i], ys[i - 1]), (xs[i], ys[i])]
    return pts


def render(everything, shown, today, range_key, ahead_key, links, *, other_on):
    """`everything`: the Items the chart could ever draw (colour ranking); `shown`: those in the current filter.
    `links(**changes)` -> href that keeps the page's filters and changes the chart's own."""
    start, end = window(today, range_key, ahead_key)
    controls = (
        '<div class="sub-chart-ctl">'
        '<nav class="owner-tabs tx-tabs" aria-label="Back">' + "".join(
            f'<a href="{escape(links(range=k))}"{" aria-current=" + chr(34) + "page" + chr(34) if k == range_key else ""}>{label}</a>'
            for k, label, _m in RANGES) + '</nav>'
        '<span class="acct-sub">back</span>'
        '<nav class="owner-tabs tx-tabs" aria-label="Forecast">' + "".join(
            f'<a href="{escape(links(ahead=k))}"{" aria-current=" + chr(34) + "page" + chr(34) if k == ahead_key else ""}>{label}</a>'
            for k, label, _m in AHEAD) + '</nav>'
        '<span class="acct-sub">ahead</span>'
        '<nav class="owner-tabs tx-tabs" aria-label="Which charges">'
        f'<a href="{escape(links(other=""))}"{"" if other_on else " aria-current=" + chr(34) + "page" + chr(34)}>Subscriptions</a>'
        f'<a href="{escape(links(other="1"))}"{" aria-current=" + chr(34) + "page" + chr(34) if other_on else ""} '
        'title="Also rent, a gym, insurance, a phone bill…">+ Other recurring</a></nav></div>')

    def charges_of(items):
        out = []
        for i in items:
            for day, amount, _rid in i.series.rows:
                if start <= day <= today:
                    out.append((day, i.group, i.row["currency"], amount, False))
            for day, amount in future_charges(i, today, end):
                out.append((day, i.group, i.row["currency"], amount, True))
        return out

    # colours: ranked by what each category costs over the whole list (so a filter keeps every colour where it was)
    ranking = {}
    for day, group, _c, amount, _p in charges_of(everything):
        ranking[group] = ranking.get(group, 0) + amount
    order = sorted(ranking, key=lambda g: (-ranking[g], g))
    colour = {g: SLOTS[n] if n < len(SLOTS) else "acctx" for n, g in enumerate(order)}
    events = charges_of(shown)
    by_currency = {}
    for e in events:
        by_currency[e[2]] = by_currency.get(e[2], 0) + e[3]
    if not by_currency:
        return f'<section class="sub-chart" aria-labelledby="sub-chart-h"><h3 id="sub-chart-h">📈 Spent on subscriptions</h3>{controls}' \
               '<p class="bkt-note">Nothing to chart for this selection yet.</p></section>'
    currency = max(by_currency, key=by_currency.get)
    events = sorted((e for e in events if e[2] == currency), key=lambda e: e[0])
    other_currencies = len(by_currency) - 1
    # stack order bottom -> top: the biggest category at the bottom (more categories fold into one band on top)
    groups = [g for g in order if any(e[1] == g for e in events)]
    band_of = lambda g: g if colour[g] != "acctx" else MORE
    bands = []
    for g in groups:
        b = band_of(g)
        if b not in bands:
            bands.append(b)
    days = max((end - start).days, 1)
    cuts = sorted({start, today, end, *(e[0] for e in events)})
    xs = [1000.0 * (d - start).days / days for d in cuts]
    cum = {b: [] for b in bands}
    running = {b: 0 for b in bands}
    j = 0
    for d in cuts:
        while j < len(events) and events[j][0] <= d:
            running[band_of(events[j][1])] += events[j][3]
            j += 1
        for b in bands:
            cum[b].append(running[b])
    totals = [sum(cum[b][i] for b in bands) for i in range(len(cuts))]
    top = float(max(totals) or 1)
    step = _nice_step(top)
    axis_top = (int(top / step) + 1) * step

    def y_of(v):
        return PLOT_PX - float(v) / axis_top * PLOT_PX

    tops, lower = [], [0] * len(cuts)
    for b in bands:
        upper = [lo + v for lo, v in zip(lower, cum[b])]
        tops.append((b, lower, upper))
        lower = upper
    today_x = 1000.0 * (today - start).days / days
    polys_past, polys_future = [], []
    for b, lo, up in tops:
        outline = _step(xs, up) + list(reversed(_step(xs, lo)))
        pts = " ".join(f"{x:.1f},{y_of(v):.1f}" for x, v in outline)
        cls = f'stack-band stack-c-{colour[next(g for g in groups if band_of(g) == b)]}'
        polys_past.append(f'<polygon class="{cls}" points="{pts}"/>')
        polys_future.append(f'<polygon class="{cls} sub-future" points="{pts}"/>')
    future_on = end > today
    plot = (f'<defs><clipPath id="sub-clip-past"><rect x="0" y="0" width="{today_x:.1f}" height="{PLOT_PX}"/></clipPath>'
            f'<clipPath id="sub-clip-future"><rect x="{today_x:.1f}" y="0" width="{1000 - today_x:.1f}" height="{PLOT_PX}"/></clipPath></defs>')
    grid, ylabels, t = [], [], 0.0
    while t <= axis_top + 1e-9:
        y = y_of(t)
        grid.append(f'<path class="stack-grid{" stack-zero" if t == 0 else ""}" vector-effect="non-scaling-stroke" d="M0 {y:.1f}H1000"/>')
        ylabels.append(f'<text x="100%" dx="-4" y="{min(y + 4, PLOT_PX - 3):.1f}" text-anchor="end">{escape(compact(t, currency))}</text>')
        t += step
    body = (plot + "".join(grid) + f'<g clip-path="url(#sub-clip-past)">{"".join(polys_past)}</g>'
            + (f'<g clip-path="url(#sub-clip-future)">{"".join(polys_future)}</g>'
               f'<path class="sub-today" vector-effect="non-scaling-stroke" d="M{today_x:.1f} 0V{PLOT_PX}"/>' if future_on else ""))
    # months: that month by category and so far, for the tooltips, the markers and the table
    rows, cursor = [], _month_start(start, 0)
    while cursor <= end:
        nxt = _month_start(cursor, -1)
        edge = min(nxt - timedelta(days=1), end)
        in_month = [e for e in events if cursor <= e[0] < nxt]
        by_group = {}
        for e in in_month:
            by_group[e[1]] = by_group.get(e[1], 0) + e[3]
        so_far = sum(e[3] for e in events if e[0] <= edge)
        rows.append((cursor, edge, sum(by_group.values()), so_far, by_group, any(e[4] for e in in_month)))
        cursor = nxt
    marks = []
    for first, edge, month_total, so_far, by_group, projected in rows:
        state = " (projected)" if first > today else " (partly projected)" if projected else ""
        lines = [f"{MONTHS[first.month - 1]} {first.year}{state}"
                 + f": {fmt(month_total, currency)} this month · {fmt(so_far, currency)} so far"]
        lines += [f"  {GROUP_EMOJI.get(g, '🔁')} {g}: {fmt(a, currency)}" for g, a in sorted(by_group.items(), key=lambda kv: -kv[1])]
        x = 100.0 * (edge - start).days / days
        marks.append(f'<g class="sub-pt"><title>{escape(chr(10).join(lines))}</title><circle class="sub-hit" cx="{x:.2f}%" '
                     f'cy="{y_of(so_far):.1f}" r="13"/><circle class="sub-dot{" sub-dot-future" if first > today else ""}" '
                     f'cx="{x:.2f}%" cy="{y_of(so_far):.1f}" r="4"/></g>')
    paid = sum(e[3] for e in events if e[0] <= today)
    planned = sum(e[3] for e in events if e[0] > today)
    labels = [f'<text class="sub-endtext" x="{100 * today_x / 1000:.2f}%" dx="{-6 if future_on else 0}" '
              f'y="{max(y_of(paid) - 10, 12):.1f}" text-anchor="end">{escape(fmt(paid, currency))}</text>']
    if future_on:
        labels.append(f'<text class="sub-endtext sub-endfuture" x="100%" dx="-6" y="{max(y_of(paid + planned) - 10, 12):.1f}" '
                      f'text-anchor="end">≈ {escape(fmt(paid + planned, currency))}</text>'
                      f'<text class="sub-today-text" x="{100 * today_x / 1000:.2f}%" dx="4" y="12">Today</text>')
    xlabels = []
    every = 1 if len(rows) <= 14 else 2
    for n, (first, *_rest) in enumerate(rows):
        if n % every:
            continue
        pct = 100.0 * (first - start).days / days
        label = MONTHS[first.month - 1] + (f" ’{first.year % 100:02d}" if n == 0 or first.month == 1 else "")
        xlabels.append(f'<text class="{"sub-xmid" if n // every % 2 else ""}" x="{max(pct, 0):.2f}%" y="14" '
                       f'text-anchor="{"start" if n == 0 else "middle"}">{label}</text>')
    legend = "".join(f'<li><span class="stack-key stack-c-{colour[next(g for g in groups if band_of(g) == b)]}" aria-hidden="true"></span>'
                     f'{GROUP_EMOJI.get(b, "🔁")} {escape(b)}</li>' for b in reversed(bands)) if len(bands) > 1 else ""
    if legend:
        legend = f'<ul class="stack-legend" aria-label="Categories">{legend}</ul>'
    table_head = "".join(f"<th class=\"num\">{escape(b)}</th>" for b in bands)
    table = []
    for first, edge, month_total, so_far, by_group, _p in rows:
        per_band = {}
        for g, a in by_group.items():
            per_band[band_of(g)] = per_band.get(band_of(g), 0) + a
        cells = "".join(f'<td class="num">{escape(fmt(per_band[b], currency)) if per_band.get(b) else "–"}</td>' for b in bands)
        tag = ' <span class="acct-sub">projected</span>' if first > today else ' <span class="acct-sub">partly projected</span>' if _p else ""
        table.append(f'<tr{" class=" + chr(34) + "tx-recur-off" + chr(34) if first > today else ""}><th scope="row">{MONTHS[first.month - 1]} {first.year}{tag}</th>'
                     f'{cells}<td class="num">{escape(fmt(month_total, currency))}</td><td class="num">{escape(fmt(so_far, currency))}</td></tr>')
    summary = (f"Stacked area chart by category of what the subscriptions in view cost in all: {fmt(paid, currency)} paid "
               f"since {MONTHS[start.month - 1]} {start.year}" + (f" and about {fmt(planned, currency)} more expected by "
               f"{MONTHS[end.month - 1]} {end.year}" if future_on else "") + ". The table under it lists each month.")
    note = (f'<p class="acct-sub">{other_currencies} other currenc{"y" if other_currencies == 1 else "ies"} not charted.</p>'
            if other_currencies else "")
    caption = (f'<p class="bkt-note"><strong>{escape(fmt(paid, currency))}</strong> paid since {MONTHS[start.month - 1]} 1, '
               f'{start.year}' + (f' · <strong>≈ {escape(fmt(planned, currency))}</strong> more by {MONTHS[end.month - 1]} {end.year} '
                                  'at today’s prices, counting only the ones you still pay' if future_on else "")
               + ('' if other_on else ' · subscriptions only') + '</p>')
    return (
        '<section class="sub-chart" aria-labelledby="sub-chart-h"><div class="sub-chart-head">'
        f'<h3 id="sub-chart-h">📈 Spent on subscriptions</h3></div>{controls}{caption}{legend}'
        '<div class="sub-chart-body">'
        f'<svg class="stack-yaxis" width="100%" height="{PLOT_PX}" aria-hidden="true">{"".join(ylabels)}</svg>'
        '<div class="stack-plotcol">'
        f'<svg class="stack-plot sub-plot" viewBox="0 0 1000 {PLOT_PX}" preserveAspectRatio="none" role="img" '
        f'aria-label="{escape(summary)}">{body}</svg>'
        f'<svg class="sub-over" width="100%" height="{PLOT_PX}">{"".join(labels)}{"".join(marks)}</svg>'
        f'<svg class="stack-xaxis" width="100%" height="22" aria-hidden="true">{"".join(xlabels)}</svg></div></div>'
        f'{note}<details class="nw-info"><summary>Table</summary><div class="table-wrap">'
        f'<table class="acct-table tx-table tx-compact"><thead><tr><th>Month</th>{table_head}<th class="num">That month</th>'
        f'<th class="num">So far</th></tr></thead><tbody>{"".join(table)}</tbody></table></div></details></section>')
