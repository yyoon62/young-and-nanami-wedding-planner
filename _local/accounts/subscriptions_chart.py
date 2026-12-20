"""Subscriptions chart: what the subscriptions cost a month, as bars stacked by category, with what is still to come.

Two readings of the same months (the *Cost / Charged* tabs):
- **Cost a month** (default): each month, what you pay a month across the subscriptions that were active then, a
  yearly one counted as a twelfth. It is the number to cut: a subscription you cancel drops out of every month from then
  on, so the savings show as a step down. A month's cost is its subscriptions' current price; the past is not repriced.
- **Charged**: what was actually billed in the month (a yearly one makes its month tall), plus what is still expected.

Server-rendered SVG, no JavaScript, in the look of the other charts: hairline grid, a legend of categories (the seven
biggest keep their own colour, ranked over the whole list so a filter never repaints them), a native tooltip per month
(by category), and a table fold. Bars up to this month are solid; later months, projected from the subscriptions you
still pay (never a cancelled or stopped one), are lighter.
"""
from datetime import date, timedelta
from html import escape

from stack_chart import _nice_step, compact
from tx_money import fmt
from tx_range import add_months
from tx_recurring import GROUP_EMOJI

RANGES = (("6m", "6M", 6), ("1y", "1Y", 12))
AHEAD = (("off", "Off", 0), ("6m", "6M", 6), ("1y", "1Y", 12))
MODES = (("cost", "Cost a month"), ("paid", "Charged"))
DEFAULT_RANGE, DEFAULT_AHEAD, DEFAULT_MODE = "1y", "6m", "cost"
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
    """(first month's first day, last day of the last month shown)."""
    months = next(m for k, _l, m in RANGES if k == range_key)
    ahead = next(m for k, _l, m in AHEAD if k == ahead_key)
    last = _month_start(today, -ahead)
    return _month_start(today, months - 1), _month_start(last, -1) - timedelta(days=1)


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


def covered_until(item):
    """The last day a subscription still cost you: open-ended while you pay, else the day you cancelled it, or the end of
    the period its last charge paid for."""
    if item.active:
        return None
    if item.cancelled_on:
        return item.cancelled_on
    return item.series.last_date + timedelta(days=round(item.series.period))


def month_values(item, first, last, today, mode):
    """(actual, projected) amounts of one subscription in the month [first, last]."""
    s = item.series
    if mode == "cost":
        if s.rows[0][0] > last:
            return 0, 0
        if first > today:                                    # a month to come: only what you still pay
            return (0, s.monthly_cost) if item.active else (0, 0)
        end = covered_until(item)
        return (s.monthly_cost, 0) if end is None or end >= first else (0, 0)
    actual = sum(a for d, a, _r in s.rows if first <= d <= min(last, today))
    projected = sum(a for d, a in future_charges(item, today, last) if first <= d <= last)
    return actual, projected


def render(everything, shown, today, range_key, ahead_key, mode, links, *, other_on):
    """`everything`: the Items the chart could ever draw (colour ranking); `shown`: those in the current filter.
    `links(**changes)` -> href that keeps the page's filters and changes the chart's own."""
    start, end = window(today, range_key, ahead_key)
    cur = lambda on: " aria-current=" + chr(34) + "page" + chr(34) if on else ""
    controls = (
        '<div class="sub-chart-ctl">'
        '<nav class="owner-tabs tx-tabs" aria-label="What to chart">' + "".join(
            f'<a href="{escape(links(mode=k))}"{cur(k == mode)}>{label}</a>' for k, label in MODES) + '</nav>'
        '<nav class="owner-tabs tx-tabs" aria-label="Back">' + "".join(
            f'<a href="{escape(links(range=k))}"{cur(k == range_key)}>{label}</a>' for k, label, _m in RANGES) + '</nav>'
        '<span class="acct-sub">back</span>'
        '<nav class="owner-tabs tx-tabs" aria-label="Forecast">' + "".join(
            f'<a href="{escape(links(ahead=k))}"{cur(k == ahead_key)}>{label}</a>' for k, label, _m in AHEAD) + '</nav>'
        '<span class="acct-sub">ahead</span>'
        '<nav class="owner-tabs tx-tabs" aria-label="Which charges">'
        f'<a href="{escape(links(other=""))}"{cur(not other_on)}>Subscriptions</a>'
        f'<a href="{escape(links(other="1"))}"{cur(other_on)} title="Also rent, a gym, insurance, a phone bill…">'
        '+ Other recurring</a></nav></div>')
    heading = '<div class="sub-chart-head"><h3 id="sub-chart-h">📈 What subscriptions cost</h3></div>'

    # months shown, first to last
    months, cursor = [], start
    while cursor <= end:
        nxt = _month_start(cursor, -1)
        months.append((cursor, nxt - timedelta(days=1)))
        cursor = nxt

    def by_group(items):
        """{month index: {group: [actual, projected]}} and the currencies seen."""
        out, money = [dict() for _ in months], {}
        for item in items:
            c = item.row["currency"]
            for n, (first, last) in enumerate(months):
                actual, projected = month_values(item, first, last, today, mode)
                if actual or projected:
                    cell = out[n].setdefault((c, item.group), [0, 0])
                    cell[0] += actual
                    cell[1] += projected
                    money[c] = money.get(c, 0) + actual + projected
        return out, money

    ranking = {}
    all_cells, _m = by_group(everything)
    for cells in all_cells:
        for (_c, group), (a, p) in cells.items():
            ranking[group] = ranking.get(group, 0) + a + p
    order = sorted(ranking, key=lambda g: (-ranking[g], g))
    colour = {g: SLOTS[n] if n < len(SLOTS) else "acctx" for n, g in enumerate(order)}
    cells, money = by_group(shown)
    if not money:
        return (f'<section class="sub-chart" aria-labelledby="sub-chart-h">{heading}{controls}'
                '<p class="bkt-note">Nothing to chart for this selection yet.</p></section>')
    currency = max(money, key=money.get)
    other_currencies = len(money) - 1
    per_month = [{g: v for (c, g), v in cell.items() if c == currency} for cell in cells]
    band_of = lambda g: g if colour[g] != "acctx" else MORE
    groups = [g for g in order if any(g in m for m in per_month)]
    bands = []
    for g in groups:
        if band_of(g) not in bands:
            bands.append(band_of(g))
    colour_of = {b: colour[next(g for g in groups if band_of(g) == b)] for b in bands}
    totals = [sum(a + p for a, p in m.values()) for m in per_month]
    top = float(max(totals) or 1)
    step = _nice_step(top)
    axis_top = (int(top / step) + 1) * step

    def y_of(v):
        return PLOT_PX - float(v) / axis_top * PLOT_PX

    n = len(months)
    width = 1000.0 / n
    bar = width * 0.66
    segments, hits = [], []
    for i, (first, last) in enumerate(months):
        x = i * width + (width - bar) / 2
        base = 0.0
        merged = {}
        for g in groups:
            a, p = per_month[i].get(g, (0, 0))
            slot = merged.setdefault(band_of(g), [0, 0])
            slot[0] += a
            slot[1] += p
        for b in bands:
            a, p = merged.get(b, (0, 0))
            for value, future in ((a, False), (p, True)):
                if value:
                    y_top, y_bottom = y_of(base + float(value)), y_of(base)
                    segments.append(
                        f'<rect class="stack-band stack-c-{colour_of[b]}{" sub-future" if future else ""}" x="{x:.1f}" '
                        f'y="{y_top:.1f}" width="{bar:.1f}" height="{max(y_bottom - y_top, 0.5):.1f}"/>')
                    base += float(value)
        lines = [f"{MONTHS[first.month - 1]} {first.year}" + (" (projected)" if first > today else "")
                 + f": {fmt(totals[i], currency)}" + (" a month" if mode == "cost" else " charged")]
        for g, (a, p) in sorted(per_month[i].items(), key=lambda kv: -(kv[1][0] + kv[1][1])):
            lines.append(f"  {GROUP_EMOJI.get(g, '🔁')} {g}: {fmt(a + p, currency)}")
        hits.append(f'<g class="sub-pt"><title>{escape(chr(10).join(lines))}</title><rect class="sub-hit" x="{i * width:.1f}" '
                    f'y="0" width="{width:.1f}" height="{PLOT_PX}"/></g>')
    grid, ylabels, t = [], [], 0.0
    while t <= axis_top + 1e-9:
        y = y_of(t)
        grid.append(f'<path class="stack-grid{" stack-zero" if t == 0 else ""}" vector-effect="non-scaling-stroke" d="M0 {y:.1f}H1000"/>')
        ylabels.append(f'<text x="100%" dx="-4" y="{min(y + 4, PLOT_PX - 3):.1f}" text-anchor="end">{escape(compact(t, currency))}</text>')
        t += step
    now_i = next(i for i, (first, last) in enumerate(months) if first <= today <= last) if start <= today <= end else n - 1
    future_on = now_i < n - 1
    marker = ""
    if future_on:
        mx = (now_i + 1) * width
        marker = (f'<path class="sub-today" vector-effect="non-scaling-stroke" d="M{mx:.1f} 0V{PLOT_PX}"/>')
    pct = lambda i: 100.0 * (i + 0.5) / n
    labels = [f'<text class="sub-endtext" x="{pct(now_i):.2f}%" y="{max(y_of(totals[now_i]) - 6, 12):.1f}" '
              f'text-anchor="middle">{escape(fmt(totals[now_i], currency))}</text>']
    if future_on:
        labels.append(f'<text class="sub-endtext sub-endfuture" x="{pct(n - 1):.2f}%" y="{max(y_of(totals[-1]) - 6, 12):.1f}" '
                      f'text-anchor="end">≈ {escape(fmt(totals[-1], currency))}</text>'
                      f'<text class="sub-today-text" x="{100.0 * (now_i + 1) / n:.2f}%" dx="6" y="30">Projected</text>')
    every = 1 if n <= 14 else 2
    xlabels = []
    for i, (first, _l) in enumerate(months):
        if i % every:
            continue
        label = MONTHS[first.month - 1] + (f" ’{first.year % 100:02d}" if i == 0 or first.month == 1 else "")
        xlabels.append(f'<text class="{"sub-xmid" if i // every % 2 else ""}" x="{pct(i):.2f}%" y="14" text-anchor="middle">{label}</text>')
    legend = ""
    if len(bands) > 1:
        legend = ('<ul class="stack-legend" aria-label="Categories">' + "".join(
            f'<li><span class="stack-key stack-c-{colour_of[b]}" aria-hidden="true"></span>{GROUP_EMOJI.get(b, "🔁")} {escape(b)}</li>'
            for b in reversed(bands)) + '</ul>')
    head = "".join(f'<th class="num">{escape(b)}</th>' for b in bands)
    table = []
    for i, (first, _l) in enumerate(months):
        merged = {}
        for g, (a, p) in per_month[i].items():
            merged[band_of(g)] = merged.get(band_of(g), 0) + a + p
        cells_html = "".join(f'<td class="num">{escape(fmt(merged[b], currency)) if merged.get(b) else "–"}</td>' for b in bands)
        tag = ' <span class="acct-sub">projected</span>' if first > today else ""
        table.append(f'<tr{" class=" + chr(34) + "tx-recur-off" + chr(34) if first > today else ""}><th scope="row">'
                     f'{MONTHS[first.month - 1]} {first.year}{tag}</th>{cells_html}<td class="num">{escape(fmt(totals[i], currency))}</td></tr>')
    now_total, last_total = totals[now_i], totals[-1]
    noun = "a month" if mode == "cost" else "charged"
    if mode == "cost":
        now_cost = sum(i.series.monthly_cost for i in shown if i.active and i.row["currency"] == currency)
        caption = f'<strong>{escape(fmt(now_cost, currency))} a month</strong> now'
        dropped = [i for i in shown if not i.active and i.row["currency"] == currency
                   and (covered_until(i) or today) >= start]
        cut = sum(i.series.monthly_cost for i in dropped)
        if cut:
            caption += (f' · cancelled or stopped since {MONTHS[start.month - 1]} {start.year}: ≈ <strong>{escape(fmt(cut, currency))}'
                        f'</strong> a month less (≈ {escape(fmt(cut * 12, currency))} a year)')
    else:
        caption = f'<strong>{escape(fmt(now_total, currency))}</strong> charged or due this month'
        if future_on:
            caption += f' · <strong>≈ {escape(fmt(last_total, currency))}</strong> expected in {MONTHS[months[-1][0].month - 1]} {months[-1][0].year}'
    caption += '' if other_on else ' · subscriptions only'
    summary = (f"Bar chart by category of what the subscriptions in view cost {noun}, {MONTHS[start.month - 1]} {start.year} to "
               f"{MONTHS[end.month - 1]} {end.year}: {fmt(now_total, currency)} this month"
               + (f", about {fmt(last_total, currency)} by the end" if future_on else "") + ". The table under it lists each month.")
    note = (f'<p class="acct-sub">{other_currencies} other currenc{"y" if other_currencies == 1 else "ies"} not charted.</p>'
            if other_currencies else "")
    return (
        f'<section class="sub-chart" aria-labelledby="sub-chart-h">{heading}{controls}<p class="bkt-note">{caption}</p>{legend}'
        '<div class="sub-chart-body">'
        f'<svg class="stack-yaxis" width="100%" height="{PLOT_PX}" aria-hidden="true">{"".join(ylabels)}</svg>'
        '<div class="stack-plotcol">'
        f'<svg class="stack-plot sub-plot" viewBox="0 0 1000 {PLOT_PX}" preserveAspectRatio="none" role="img" '
        f'aria-label="{escape(summary)}">{"".join(grid)}{"".join(segments)}{marker}{"".join(hits)}</svg>'
        f'<svg class="sub-over" width="100%" height="{PLOT_PX}" aria-hidden="true">{"".join(labels)}</svg>'
        f'<svg class="stack-xaxis" width="100%" height="22" aria-hidden="true">{"".join(xlabels)}</svg></div></div>'
        f'{note}<details class="nw-info"><summary>Table</summary><div class="table-wrap">'
        f'<table class="acct-table tx-table tx-compact"><thead><tr><th>Month</th>{head}<th class="num">Total</th></tr></thead>'
        f'<tbody>{"".join(table)}</tbody></table></div></details></section>')
