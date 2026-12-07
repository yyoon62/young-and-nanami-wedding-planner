"""Cash flows: money in (up), money out (down) and net (a dot) for each month. Pure functions.

Every row is counted by the SAME rules as the summary card (transactions.period_snapshot totals): pending rows, card
payments to confirm and transfers between your own accounts are left out, a credit with a spending category you chose
(a refund) lowers spending, any other credit is money in, any debit is money out. Nothing else is excluded, one-offs
included, so each month's net equals the card's Net for that month when no list filter is active.

The rows arrive already scoped to the open view and filtered by the page's list filters (search, category, minimum,
flow), so the chart and the list below it always describe the same transactions. The page's CSP forbids inline styles:
presentation attributes and CSS classes only (style.css).
"""
from datetime import timedelta
from decimal import Decimal
from html import escape
from math import ceil

from tx_money import SYMBOLS, fmt, fmt_whole

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
W, H = 420, 220
LEFT, RIGHT, TOP, BOTTOM = 6, 54, 26, 42     # RIGHT leaves a margin for the average line's label
MAX_COL = 24                    # thin marks: never wider than 24 units
RADIUS = 4
DOT = 3.5
MIN_MONTHS = 2
ZERO = Decimal(0)
TIP_W, TIP_LINE = 150, 17           # the hover card: width in chart units, height of one line
AVERAGE_MONTHS = 6
MONTH_DAYS = Decimal("30.4375")     # a rolling window (30 days, YTD ...) is scaled to a month by days / 30.4375


def recent(months, so_far=None):
    """The last AVERAGE_MONTHS full months that hold transactions (the current month so far is never averaged)."""
    return [(k, m) for k, m in months if k != so_far and m["rows"]][-AVERAGE_MONTHS:]


def average_net(months, so_far=None):
    last = recent(months, so_far)
    return sum((m["net"] for _, m in last), ZERO) / len(last) if last else None


def month_name(key):
    return f"{MONTHS[int(key[5:7]) - 1]} {key[:4]}"


def compact(value, currency):
    """$23.2k / -$850: short enough for a label on a phone; the exact figure is always in the tooltip."""
    symbol = SYMBOLS.get(currency, currency + " ")
    size = abs(value).quantize(Decimal(1))
    body = f"{(size / 1000).quantize(Decimal('0.1'))}k".replace(".0k", "k") if size >= 1000 else f"{size}"
    return ("-" if value < 0 else "") + symbol + body


def month_keys(first, last):
    """'YYYY-MM' keys from the month of `first` through the month of `last`, inclusive."""
    out, y, m = [], first.year, first.month
    while (y, m) <= (last.year, last.month):
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def counted(r):
    """The summary card's rule: pending rows, card payments to confirm and transfers between your own accounts do not count."""
    return not (r["pending"] or r["effective_transfer"] or r["flow"] == "Review card credit")


def window_average(rows, start, end, today):
    """Average per month over [start, end) (end clipped to today): in, out and net.

    A window of whole calendar months is averaged over that many months (Sep to Nov is three); anything else (30 days,
    year to date, a window that includes the month so far) is scaled to a month by days / 30.4375. Same row rules as
    the columns and the summary card, so a one-month window equals that month's column exactly."""
    end = min(end, today + timedelta(days=1))
    start = min(start, end)
    days = (end - start).days
    total_in = total_out = ZERO
    for r in rows:
        day = r["posted_date"] or ""
        if not counted(r) or not (str(start) <= day < str(end)):
            continue
        amount = Decimal(r["amount"])
        if r["refund"]:
            total_out -= amount
        elif amount > 0:
            total_in += amount
        elif amount < 0:
            total_out += -amount
    whole = days > 0 and start.day == 1 and end.day == 1
    months = Decimal((end.year - start.year) * 12 + end.month - start.month) if whole else Decimal(days) / MONTH_DAYS
    if months <= 0:
        return dict(money_in=ZERO, money_out=ZERO, net=ZERO, months=ZERO, whole=False, days=days)
    return dict(money_in=total_in / months, money_out=total_out / months, net=(total_in - total_out) / months,
                months=months, whole=whole, days=days)


def caption(label, avg):
    """'The last 30 days', 'Sep 2026 to Nov 2026 · 3 months': what the average above is an average of."""
    text = label[:1].upper() + label[1:]
    return f"{text} · {int(avg['months'])} months" if avg["whole"] and avg["months"] > 1 else text


def flows(rows, keys):
    """{month: dict(money_in, money_out, net, top_in, top_out, rows)} over the already-filtered rows, by the card's rules."""
    out = {k: dict(money_in=ZERO, money_out=ZERO, top_in=None, top_out=None, rows=0) for k in keys}
    for r in rows:
        month = (r["posted_date"] or "")[:7]
        if not counted(r) or month not in out:
            continue
        m, amount = out[month], Decimal(r["amount"])
        m["rows"] += 1
        label = (r["clean_key"] or r["description"] or "")[:30]
        if r["refund"]:
            m["money_out"] -= amount                      # a refund lowers spending, exactly as on the summary card
        elif amount > 0:
            m["money_in"] += amount
            if m["top_in"] is None or amount > m["top_in"][0]:
                m["top_in"] = (amount, label)
        elif amount < 0:
            m["money_out"] += -amount
            if m["top_out"] is None or -amount > m["top_out"][0]:
                m["top_out"] = (-amount, label)
    for m in out.values():
        m["net"] = m["money_in"] - m["money_out"]
    return out


def _col(x, width, y0, height, up):
    """A column that grows from the baseline: square at the baseline, a 4-unit rounded data end."""
    r = min(RADIUS, width / 2, height / 2)
    end = y0 - height if up else y0 + height
    s = r if up else -r
    return (f"M{x:.1f},{y0:.1f}V{end + s:.1f}Q{x:.1f},{end:.1f} {x + r:.1f},{end:.1f}H{x + width - r:.1f}"
            f"Q{x + width:.1f},{end:.1f} {x + width:.1f},{end + s:.1f}V{y0:.1f}Z")


def _item(top, currency):
    return "none" if top is None else f"{fmt(top[0], currency)} ({top[1]})"


def _describe(key, m, currency, partial, so_far):
    parts = [f"{month_name(key)}{' so far' if so_far else ''}: in {fmt(m['money_in'], currency)} · out {fmt(m['money_out'], currency)}"
             f" · net {fmt(m['net'], currency)}",
             f"largest in {_item(m['top_in'], currency)} · largest out {_item(m['top_out'], currency)}"]
    if partial:
        parts.append("a cash or card account in this view has no synced data for the whole month")
    parts.append("Click to open this month")
    return " · ".join(parts)


def _card(i, cx, key, m, currency, partial, so_far):
    """The hover card for column i: that month's cash in, cash out and net. Drawn after every column so it paints on
    top; shown by CSS only (`.sv-c{i}:hover ~ .sv-t{i}`), so no script and no inline style; it sits on the side away from
    the column so the column stays visible."""
    lines = 4 + bool(partial or key == so_far)
    x = 2 if cx > W / 2 else W - TIP_W - 2
    top = 2
    parts = [f'<rect class="sv-tipbox" x="{x}" y="{top}" width="{TIP_W}" height="{12 + TIP_LINE * lines}" rx="6"/>',
             f'<text class="sv-tipt" x="{x + 10}" y="{top + 20}">{escape(month_name(key))}{" so far" if key == so_far else ""}</text>']
    for j, (label, value, mark) in enumerate((("Cash in", m["money_in"], "sv-up"), ("Cash out", m["money_out"], "sv-down"),
                                               ("Net", m["net"], None)), 1):
        y = top + 20 + TIP_LINE * j
        parts.append(f'<rect class="{mark}" x="{x + 10}" y="{y - 9}" width="8" height="8" rx="2"/>' if mark
                     else f'<circle class="sv-net" cx="{x + 14}" cy="{y - 5}" r="{DOT}"/>')
        parts.append(f'<text class="sv-tipl" x="{x + 24}" y="{y}">{label}</text>'
                     f'<text class="sv-tipv" x="{x + TIP_W - 10}" y="{y}" text-anchor="end">{escape(fmt_whole(value, currency))}</text>')
    if lines == 5:
        parts.append(f'<text class="sv-tipl" x="{x + 10}" y="{top + 20 + TIP_LINE * 4}">'
                     f'{"Month not finished" if key == so_far else "Partial data"}</text>')
    return f'<g class="sv-tip sv-t{i}" aria-hidden="true">{"".join(parts)}</g>'


def chart(months, currency, *, href, selected=frozenset(), partial=frozenset(), so_far=None, avg_net=None, range_href=""):
    """The SVG. `months` is [(key, flows)]; `href(key)` gives each column's link; `selected` keys get a background band."""
    n = len(months)
    mean = avg_net if avg_net is not None else average_net(months, so_far)
    top_value = max([m["money_in"] for _, m in months] + [mean or ZERO, ZERO])          # the average line stays inside the plot
    bottom_value = max([m["money_out"] for _, m in months] + [-(mean or ZERO), ZERO])
    span = top_value + bottom_value or Decimal(1)
    plot = H - TOP - BOTTOM
    y0 = TOP + plot * float(top_value / span)
    scale = plot / float(span)
    slot = (W - LEFT - RIGHT) / n
    width = min(MAX_COL, slot * 0.6)
    step = ceil(n / 13)                                        # name every k-th month when there are many columns
    best_in = max(range(n), key=lambda i: months[i][1]["money_in"])
    best_out = max(range(n), key=lambda i: months[i][1]["money_out"])
    out, cards, labels = [], [], []
    for i, (key, m) in enumerate(months):
        cx = LEFT + slot * (i + 0.5)
        x = cx - width / 2
        fade = " sv-part" if key in partial or key == so_far else ""
        body = ""
        band = f'x="{cx - slot / 2:.1f}" y="{TOP - 12}" width="{slot:.1f}" height="{H - TOP + 4}"'
        if key in selected:
            body += f'<rect class="sv-sel" {band}/>'
        body += f'<rect class="sv-pick" {band}/>'
        if m["money_in"]:
            h = max(float(m["money_in"]) * scale, 1.5)
            body += f'<path class="sv-up{fade}" d="{_col(x, width, y0, h, True)}"/>'
        if m["money_out"] > 0:
            h = max(float(m["money_out"]) * scale, 1.5)
            body += f'<path class="sv-down{fade}" d="{_col(x, width, y0, h, False)}"/>'
        if m["rows"]:
            body += f'<circle class="sv-net" cx="{cx:.1f}" cy="{y0 - float(m["net"]) * scale:.1f}" r="{DOT}"/>'
        if i == best_in and m["money_in"]:
            labels.append(f'<text class="sv-val" x="{cx:.1f}" y="{y0 - float(m["money_in"]) * scale - 5:.1f}" '
                          f'text-anchor="middle">{escape(compact(m["money_in"], currency))}</text>')
        if i == best_out and m["money_out"] > 0:
            labels.append(f'<text class="sv-val" x="{cx:.1f}" y="{y0 + float(m["money_out"]) * scale + 12:.1f}" '
                          f'text-anchor="middle">{escape(compact(-m["money_out"], currency))}</text>')
        if i % step == 0 or i == n - 1:
            name = MONTHS[int(key[5:7]) - 1] if key != so_far else "Now"
            body += f'<text class="sv-axis" x="{cx:.1f}" y="{H - 10}" text-anchor="middle">{name}</text>'
        # The hit area spans the whole slot, a bigger target than the thin marks, for mouse and touch.
        hit = f'<rect class="sv-hit" x="{cx - slot / 2:.1f}" y="{TOP - 12}" width="{slot:.1f}" height="{H - TOP + 4}"/>'
        data = (f'data-month="{key}" data-in="{m["money_in"]}" data-out="{m["money_out"]}"'
                + (' data-partial="1"' if key == so_far else ""))
        out.append(f'<a class="sv-col sv-c{i}" href="{escape(href(key))}" {data} '
                   f'aria-label="{escape(_describe(key, m, currency, key in partial, key == so_far))}">{hit}{body}</a>')
        cards.append(_card(i, cx, key, m, currency, key in partial, key == so_far))
    baseline = f'<line class="sv-zero" x1="{LEFT}" x2="{W - RIGHT}" y1="{y0:.1f}" y2="{y0:.1f}"/>'
    if mean is not None:
        # The typical month on the same axis: a dotted line at the average net, labelled at the right end.
        ya = y0 - float(mean) * scale
        guide = (f'<line class="sv-avg" x1="{LEFT}" x2="{W - RIGHT + 4}" y1="{ya:.1f}" y2="{ya:.1f}"/>'
                 f'<text class="sv-avgl" x="{W - RIGHT + 7}" y="{ya + 4:.1f}">{escape(compact(mean, currency))}</text>')
    else:
        guide = ""
    net = sum((m["net"] for _, m in months), ZERO)
    label = (f"Cash flows, {escape(currency)}: {month_name(months[0][0])} to {month_name(months[-1][0])}, net "
             f"{escape(fmt(net, currency))}" + (f", average net per month {escape(fmt(mean, currency))}" if mean is not None else ""))
    symbol = SYMBOLS.get(currency, currency + "\u00a0")
    geometry = (f'data-n="{n}" data-left="{LEFT}" data-slot="{slot:.4f}" data-y0="{y0:.3f}" data-scale="{scale:.6f}" '
                f'data-symbol="{escape(symbol)}" data-currency="{escape(currency)}" data-range-href="{escape(range_href)}"')
    return f'<svg class="sv-plot" viewBox="0 0 {W} {H}" {geometry} role="img" aria-label="{label}">{baseline}{"".join(out)}{"".join(labels)}{guide}{"".join(cards)}</svg>'


def table(months, currency, partial, so_far):
    head = ("<tr><th>Month</th><th>Money in</th><th>Money out</th><th>Net</th><th>Largest in</th><th>Largest out</th>"
            "<th>Data</th></tr>")
    rows = "".join(
        f'<tr><th scope="row">{escape(month_name(k))}{" (so far)" if k == so_far else ""}</th><td>{fmt(m["money_in"], currency)}</td>'
        f'<td>{fmt(m["money_out"], currency)}</td><td>{fmt(m["net"], currency)}</td>'
        f'<td>{escape(_item(m["top_in"], currency))}</td><td>{escape(_item(m["top_out"], currency))}</td>'
        f'<td>{"partial" if k in partial or k == so_far else "complete"}</td></tr>'
        for k, m in months)
    return (f'<details class="sv-table"><summary>Table view</summary><div class="sv-scroll"><table><caption>Cash flows '
            f'({escape(currency)}). Net = money in − money out.</caption>{head}{rows}</table></div></details>')


def tiles(avg, currency, text):
    """Average per month as three stat tiles (label, value), plus what it averages and the drag-select controls."""
    def tile(role, label, mark, value):
        return (f'<div class="sv-tile"><span class="sv-tile-l">{mark}{label}</span>'
                f'<strong class="sv-tile-v" data-avg="{role}" title="{escape(fmt(value, currency))}">'
                f'{escape(compact(value, currency))}</strong></div>')
    return ('<div class="sv-avg-block"><p class="sv-avg-title">Average per month</p>'
            '<div class="sv-tiles" role="group" aria-label="Average per month">'
            + tile("in", "Money in", '<i class="sv-key sv-up"></i> ', avg["money_in"])
            + tile("out", "Money out", '<i class="sv-key sv-down"></i> ', avg["money_out"])
            + tile("net", "Net", '<i class="sv-key sv-dotkey"></i> ', avg["net"]) + '</div>'
            f'<p class="sv-avg-cap"><span data-avg-caption>{escape(text)}</span>'
            ' <button type="button" class="sv-avg-reset" data-avg-reset hidden>Reset</button>'
            ' <a class="sv-avg-open" data-avg-open hidden href="#">Open these months</a></p></div>')


def section(months, currency, *, href, selected=frozenset(), partial=frozenset(), so_far=None, gaps=(), filters_note="",
            average=None, average_text="", range_href=""):
    """The whole block, or '' when there is not enough history to say anything. `average` (from window_average) is the
    open period's average per month; without it the last six full months are averaged."""
    if sum(1 for _, m in months if m["rows"]) < MIN_MONTHS:      # two months that actually hold transactions
        return ""
    if average is None:
        last = recent(months, so_far)
        k = len(last) or 1
        average = {name: sum((m[name] for _, m in last), ZERO) / k for name in ("money_in", "money_out", "net")}
        average_text = average_text or f"The last {len(last)} full month{'s' if len(last) != 1 else ''}"
    legend = ('<p class="sv-legend"><span><i class="sv-key sv-up"></i> Money in</span> '
              '<span><i class="sv-key sv-down"></i> Money out</span> '
              '<span><i class="sv-key sv-dotkey"></i> Net</span> '
              '<span><i class="sv-key sv-avgkey"></i> Average net per month</span></p>')
    why = "; ".join(f'{g["name"]} {"has no synced data" if g["since"] is None else "only has data from " + month_name(str(g["since"])[:7])}'
                    for g in list(gaps)[:3])
    note = ("Everything is counted, one-off items included. Left out: transfers between your own accounts (card payments, "
            "moves between banks). A refund in a category lowers spending. The averages follow the period you have open "
            "(a rolling period is scaled to a month by days \u00f7 30.4); drag across the months to average just those. "
            "The largest single item each month is in the table; hover a month for its cash in and out, click it to open it."
            + (f" Lighter columns are partial: {why}." if partial and why else " Lighter columns are partial." if partial else ""))
    filt = f'<p class="acct-sub sv-filt">Filtered: {escape(filters_note)}</p>' if filters_note else ""
    return (f'<section class="tx-saved cards"><article class="card"><h2>Cash flows</h2>{tiles(average, currency, average_text)}{filt}'
            f'{legend}{chart(months, currency, href=href, selected=selected, partial=partial, so_far=so_far, avg_net=average["net"], range_href=range_href)}'
            f'<p class="acct-sub">{escape(note)}</p>{table(months, currency, partial, so_far)}</article></section>')
