"""Saved each month: one diverging column per month (up = saved, down = overspent). Pure functions.

The numbers come from `saved_monthly.analyse` (the same definition as the standalone report): saved = pay (credits filed
under Income) minus real spending, for each fully elapsed month. One axis, one baseline, so there is nothing to
misread: a column above the line is money kept, below it is money spent beyond pay. Pay, spending and the credits that
are NOT counted (tax refunds, one-off deposits, interest) are in each column's tooltip and in the table view.

The page's CSP forbids inline styles, so the SVG uses presentation attributes and CSS classes only (style.css).
"""
from decimal import Decimal
from html import escape

from tx_money import SYMBOLS, fmt

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
W, H = 420, 200       # about the size it is shown at, so 13-unit text reads as ~13px on a phone
LEFT, RIGHT, TOP, BOTTOM = 6, 6, 24, 40       # BOTTOM leaves room for a value label under a down column + the month names
MAX_COL = 24                                   # thin marks: never wider than 24 units
RADIUS = 4
MIN_MONTHS = 2
ZERO = Decimal(0)


def _full(m):
    """Pay and spending live in cash and card accounts, so those decide whether a month is complete."""
    return m.get("cash_covered", m["covered"])


def month_name(key):
    return f"{MONTHS[int(key[5:7]) - 1]} {key[:4]}"


def compact(value, currency):
    """$23.2k / -$850: short enough for a label on a phone; the exact figure is always in the tooltip."""
    symbol = SYMBOLS.get(currency, currency + "\u00a0")
    size = abs(value).quantize(Decimal(1))
    body = f"{(size / 1000).quantize(Decimal('0.1'))}k".replace(".0k", "k") if size >= 1000 else f"{size}"
    return ("-" if value < 0 else "") + symbol + body


def _column(x, width, y0, height, up):
    """A column that grows from the baseline: square at the baseline, a 4-unit rounded data end."""
    r = min(RADIUS, width / 2, height / 2)
    if up:
        top = y0 - height
        return (f"M{x:.1f},{y0:.1f}V{top + r:.1f}Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f}H{x + width - r:.1f}"
                f"Q{x + width:.1f},{top:.1f} {x + width:.1f},{top + r:.1f}V{y0:.1f}Z")
    bottom = y0 + height
    return (f"M{x:.1f},{y0:.1f}V{bottom - r:.1f}Q{x:.1f},{bottom:.1f} {x + r:.1f},{bottom:.1f}H{x + width - r:.1f}"
            f"Q{x + width:.1f},{bottom:.1f} {x + width:.1f},{bottom - r:.1f}V{y0:.1f}Z")


def _tip(m, currency):
    parts = [f"{month_name(m['month'])}: saved {fmt(m['saved'], currency)}" if m["saved"] >= 0
             else f"{month_name(m['month'])}: overspent {fmt(-m['saved'], currency)}",
             f"pay {fmt(m['pay'], currency)} − spending {fmt(m['spending'], currency)}"]
    if m["one_offs"]:
        parts.append(f"other credits not counted {fmt(m['one_offs'], currency)}")
    if not _full(m):
        parts.append("a cash or card account in this view has no synced data for the whole month")
    return " · ".join(parts)


def chart(months, currency):
    """The SVG. `months` is the list from analyse(); every month is drawn, the label rule picks the few that get a figure."""
    n = len(months)
    top_value = max([m["saved"] for m in months] + [ZERO])
    bottom_value = max([-m["saved"] for m in months] + [ZERO])
    span = top_value + bottom_value or Decimal(1)
    plot = H - TOP - BOTTOM
    y0 = TOP + plot * float(top_value / span)
    scale = plot / float(span)
    slot = (W - LEFT - RIGHT) / n
    width = min(MAX_COL, slot * 0.6)
    labelled = {n - 1, max(range(n), key=lambda i: months[i]["saved"]), min(range(n), key=lambda i: months[i]["saved"])}
    out = []
    for i, m in enumerate(months):
        cx = LEFT + slot * (i + 0.5)
        x = cx - width / 2
        saved = m["saved"]
        height = max(abs(float(saved)) * scale, 1.5) if saved else 0
        classes = f'{"sv-up" if saved >= 0 else "sv-down"}{"" if _full(m) else " sv-part"}'
        body = f'<path class="{classes}" d="{_column(x, width, y0, height, saved >= 0)}"/>' if height else ""
        if i in labelled and saved:
            ly = y0 - height - 5 if saved > 0 else y0 + height + 12
            body += f'<text class="sv-val" x="{cx:.1f}" y="{ly:.1f}" text-anchor="middle">{escape(compact(saved, currency))}</text>'
        body += f'<text class="sv-axis" x="{cx:.1f}" y="{H - 10}" text-anchor="middle">{MONTHS[int(m["month"][5:7]) - 1]}</text>'
        # The hit rectangle spans the whole slot: a bigger target than the thin mark, for mouse and touch.
        hit = f'<rect class="sv-hit" x="{cx - slot / 2:.1f}" y="{TOP - 10}" width="{slot:.1f}" height="{H - TOP - 6}"/>'
        out.append(f'<g class="sv-col"><title>{escape(_tip(m, currency))}</title>{hit}{body}</g>')
    baseline = f'<line class="sv-zero" x1="{LEFT}" x2="{W - RIGHT}" y1="{y0:.1f}" y2="{y0:.1f}"/>'
    total = sum((m["saved"] for m in months), ZERO)
    label = (f"Saved each month, {escape(currency)}: {month_name(months[0]['month'])} to {month_name(months[-1]['month'])}, "
             f"{'saved' if total >= 0 else 'overspent'} {escape(fmt(abs(total), currency))} in total")
    return (f'<svg class="sv-plot" viewBox="0 0 {W} {H}" role="img" aria-label="{label}">{baseline}{"".join(out)}</svg>')


def table(months, currency):
    head = ("<tr><th>Month</th><th>Pay</th><th>Spending</th><th>Saved</th><th>Other credits (not counted)</th>"
            "<th>Net on the summary card</th><th>Moved to investing</th><th>Data</th></tr>")
    rows = "".join(
        f'<tr><th scope="row">{escape(month_name(m["month"]))}</th><td>{fmt(m["pay"], currency)}</td>'
        f'<td>{fmt(m["spending"], currency)}</td><td>{fmt(m["saved"], currency)}</td><td>{fmt(m["one_offs"], currency)}</td>'
        f'<td>{fmt(m["saved"] + m["one_offs"], currency)}</td>'
        f'<td>{fmt(m["to_investing"], currency)}</td><td>{"complete" if _full(m) else "partial"}</td></tr>'
        for m in months)
    return (f'<details class="sv-table"><summary>Table view</summary><div class="sv-scroll"><table><caption>Saved each month '
            f'({escape(currency)}). Net on the summary card = Saved + Other credits.</caption>{head}{rows}</table></div></details>')


def section(analysis, currency):
    """The whole block, or '' when there is not enough history to say anything."""
    months = analysis.get("months") or []
    if analysis.get("empty") or len(months) < MIN_MONTHS:
        return ""
    total = sum((m["saved"] for m in months), ZERO)
    typical = analysis.get("typical")
    headline = (f'{"Saved" if total >= 0 else "Overspent"} <span class="sv-num">{escape(compact(abs(total), currency))}</span> '
                f'over {len(months)} months')
    if typical is not None:
        headline += f' · a typical month <span class="sv-num">{escape(compact(typical, currency))}</span>'
    partial = any(not _full(m) for m in months)
    gaps = analysis.get("cash_gaps") or []
    why = "; ".join(f'{g["name"]} {"has no synced data" if g["since"] is None else "only has data from " + month_name(str(g["since"])[:7])}'
                    for g in gaps[:3]) + (f" and {len(gaps) - 3} more" if len(gaps) > 3 else "")
    note = ("Pay is money filed under Income; refunds in a category lower spending; tax refunds, interest and one-off deposits "
            "are in the table but not counted, so the Net on the summary card is higher by that amount. Moves to investing are not spending."
            + (f" Lighter columns are partial months: {why}." if partial and why else
               " Lighter columns: a cash or card account in this view has no synced data for that whole month." if partial else ""))
    legend = ('<p class="sv-legend"><span><i class="sv-key sv-up"></i> Saved (pay above spending)</span> '
              '<span><i class="sv-key sv-down"></i> Overspent (spending above pay)</span></p>')
    return (f'<section class="tx-saved cards"><article class="card"><h2>Saved each month</h2>'
            f'<p class="sv-head">{headline}</p>{legend}{chart(months, currency)}'
            f'<p class="acct-sub">{escape(note)}</p>{table(months, currency)}</article></section>')
