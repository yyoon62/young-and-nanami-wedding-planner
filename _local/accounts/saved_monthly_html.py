"""One self-contained HTML page for the "Saved per month (actuals)" report. Local file only (0600, private data dir):
it holds real figures, so it is never committed. All text is escaped; the tooltip script uses textContent only."""
from decimal import Decimal
from html import escape
import json

from stack_chart import _nice_step, compact
from tx_money import SYMBOLS, fmt_whole

W, H, LEFT, RIGHT, TOP, BOTTOM = 920, 300, 62, 12, 14, 30
DEFINITION = ("Saved = regular pay − real spending, over posted, non-pending rows of non-excluded accounts, using the "
              "dashboard's own categories and transfer matching. Post-tax liquid saving only: 401(k)/HSA payroll deferrals "
              "never appear as deposits. Not related to the house-plan page or the Scenarios tab.")
CSS = """
:root{--bg:#fff;--ink:#2b2320;--ink2:#5d544e;--mute:#8b8178;--grid:#e8e1d9;--bar:#2a78d6;--one:#2a78d6;--grey:#d9d3cc;--bad:#c0392b}
@media(prefers-color-scheme:dark){:root{--bg:#1c1917;--ink:#f1ece6;--ink2:#cfc7bf;--mute:#9a9188;--grid:#38322d;--bar:#6aa6ee;--one:#6aa6ee;--grey:#4a433d;--bad:#ef7b6e}}
body{font:15px/1.5 -apple-system,system-ui,sans-serif;background:var(--bg);color:var(--ink);max-width:62rem;margin:1.5rem auto;padding:0 1rem}
h1{font-size:1.4rem;margin:.2rem 0}h2{font-size:1.05rem;margin:1.6rem 0 .4rem}.sub,.note{color:var(--ink2);font-size:.88rem}
.legend{display:flex;flex-wrap:wrap;gap:.3rem 1.1rem;list-style:none;padding:0;margin:.6rem 0;font-size:.86rem;color:var(--ink2)}
.legend li{display:inline-flex;align-items:center;gap:.4rem}.sw{width:12px;height:12px;border-radius:3px;display:inline-block}
.chart{position:relative}svg text{fill:var(--mute);font-size:11px}.grid{stroke:var(--grid);stroke-width:1}.zero{stroke:var(--mute)}
.bar{fill:var(--bar)}.bar.neg{fill:var(--bar)}.one{fill:var(--one);fill-opacity:.28;stroke:var(--one);stroke-dasharray:3 2;stroke-width:1}
.off{fill:var(--grey);fill-opacity:.55}.m3{fill:none;stroke:var(--ink);stroke-width:2}.m12{fill:none;stroke:var(--ink2);stroke-width:2;stroke-dasharray:6 4}
.dot{fill:var(--ink)}.flag{fill:var(--ink)}.hit{fill:transparent}.hit:hover{fill:var(--grid);fill-opacity:.5}
#tip{position:absolute;pointer-events:none;background:var(--bg);color:var(--ink);border:1px solid var(--mute);border-radius:8px;padding:.5rem .7rem;font-size:.82rem;min-width:15rem;display:none}
#tip div{display:flex;justify-content:space-between;gap:1rem}#tip b{font-variant-numeric:tabular-nums}
table{border-collapse:collapse;width:100%;font-size:.82rem;font-variant-numeric:tabular-nums}th,td{padding:.25rem .5rem;border-bottom:1px solid var(--grid);text-align:right}th:first-child,td:first-child{text-align:left;white-space:nowrap}
tr.uncovered td{color:var(--mute)}.warn{color:var(--bad);font-weight:600}
"""


def _fmt(value, currency):
    return fmt_whole(Decimal(value).quantize(Decimal(1)), currency)


def _chart(result, currency):
    months = result["months"]
    n = len(months)
    plus = [max(m["saved"], Decimal(0)) + (m["one_offs"] if m["covered"] else 0) for m in months if m["covered"]]
    minus = [min(m["saved"], Decimal(0)) for m in months if m["covered"]]
    top, low = float(max(plus, default=Decimal(1)) or 1), float(min(minus, default=Decimal(0)))
    step = _nice_step((top - low) or 1.0)
    axis_top = top + (top - low) * 0.05
    axis_low = low - (top - low) * 0.05 if low < 0 else 0.0
    span = (axis_top - axis_low) or 1.0
    y = lambda v: TOP + (axis_top - float(v)) / span * (H - TOP - BOTTOM)
    band = (W - LEFT - RIGHT) / max(n, 1)
    bw = min(band * 0.62, 34)
    parts, tips = [], []
    t = int(axis_low // step) * step
    while t <= axis_top + 1e-9:
        cls = "grid zero" if abs(t) < 1e-9 else "grid"
        parts.append(f'<line class="{cls}" x1="{LEFT}" x2="{W - RIGHT}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                     f'<text x="{LEFT - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{escape(compact(t, currency))}</text>')
        t += step
    line3, line12 = [], []
    for i, m in enumerate(months):
        cx = LEFT + band * (i + 0.5)
        x0 = cx - bw / 2
        label = m["month"][5:] if m["month"][5:] != "01" and i else m["month"]
        parts.append(f'<text x="{cx:.1f}" y="{H - 10}" text-anchor="middle">{escape(label)}</text>')
        if m["covered"]:
            v = float(m["saved"])
            ya, yb = y(0), y(v)
            parts.append(f'<rect class="bar" x="{x0:.1f}" y="{min(ya, yb):.1f}" width="{bw:.1f}" height="{max(abs(ya - yb), 1):.1f}" rx="4"/>')
            if m["one_offs"]:
                yo = y(max(v, 0) + float(m["one_offs"]))
                base = y(max(v, 0))
                parts.append(f'<rect class="one" x="{x0:.1f}" y="{yo:.1f}" width="{bw:.1f}" height="{max(base - yo, 1):.1f}" rx="2"/>')
            if m["big_credit"]:
                parts.append(f'<text class="flag" x="{cx:.1f}" y="{min(y(v), y(max(v, 0) + float(m["one_offs"]))) - 4:.1f}" text-anchor="middle">◆</text>')
            if m["median3"] is not None:
                line3.append(f"{cx:.1f},{y(m['median3']):.1f}")
            if m["median12"] is not None:
                line12.append(f"{cx:.1f},{y(m['median12']):.1f}")
        else:
            parts.append(f'<rect class="off" x="{x0:.1f}" y="{TOP}" width="{bw:.1f}" height="{H - TOP - BOTTOM}" rx="4"/>')
        rows = [("Saved (headline)", _fmt(m["saved"], currency)) if m["covered"] else ("Not fully covered", "no bar"),
                ("Regular pay", _fmt(m["pay"], currency)), ("Real spending", "−" + _fmt(m["spending"], currency)),
                ("One-offs (not in headline)", _fmt(m["one_offs"], currency)), ("Interest/dividends (not in headline)", _fmt(m["interest"], currency)),
                ("Moved to investing (inside saved)", _fmt(m["to_investing"], currency)),
                ("Arrived at brokerage accounts (inside saved)", _fmt(m["into_brokerage"], currency)),
                ("Saved without unconfirmed AI rows", _fmt(m["saved_confirmed_only"], currency)),
                ("Trailing 3-mo median", _fmt(m["median3"], currency) if m["median3"] is not None else "—"),
                ("Trailing 12-mo median", _fmt(m["median12"], currency) if m["median12"] is not None else "—")]
        tips.append(dict(title=m["month"] + (" ◆ one large credit" if m["big_credit"] else ""), rows=rows))
        parts.append(f'<rect class="hit" data-i="{i}" x="{LEFT + band * i:.1f}" y="{TOP}" width="{band:.1f}" height="{H - TOP - BOTTOM}"/>')
    if len(line3) > 1:
        parts.append(f'<polyline class="m3" points="{" ".join(line3)}"/>')
    if len(line12) > 1:
        parts.append(f'<polyline class="m12" points="{" ".join(line12)}"/>')
    summary = f"Bars of money saved per fully covered month, {months[0]['month']} to {months[-1]['month']}. The table below lists every value."
    svg = (f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="{escape(summary)}">{"".join(parts)}</svg>')
    data = escape(json.dumps(tips), quote=True)
    return (f'<div class="chart" data-tips="{data}">{svg}<div id="tip" role="status"></div></div>')


SCRIPT = """
(()=>{const c=document.querySelector('.chart');if(!c)return;const tips=JSON.parse(c.dataset.tips),tip=document.getElementById('tip');
c.querySelectorAll('.hit').forEach(h=>{h.addEventListener('pointermove',e=>{const t=tips[+h.dataset.i];tip.replaceChildren();
const head=document.createElement('strong');head.textContent=t.title;tip.append(head);
t.rows.forEach(([k,v])=>{const d=document.createElement('div'),a=document.createElement('span'),b=document.createElement('b');a.textContent=k;b.textContent=v;d.append(a,b);tip.append(d)});
tip.style.display='block';const r=c.getBoundingClientRect();let x=e.clientX-r.left+14;if(x+tip.offsetWidth>r.width)x=e.clientX-r.left-tip.offsetWidth-14;tip.style.left=Math.max(0,x)+'px';tip.style.top='8px'});
h.addEventListener('pointerleave',()=>{tip.style.display='none'})})})();
"""


def render(result, data_age=""):
    cur = result["currency"]
    if result.get("empty") or not result["months"]:
        return "<!doctype html><title>Saved per month</title><p>No fully covered month yet.</p>"
    months = result["months"]
    covered = [m for m in months if m["covered"]]
    rows = "".join(
        f'<tr class="{"" if m["covered"] else "uncovered"}"><td>{escape(m["month"])}{" ◆" if m["big_credit"] else ""}'
        f'{"" if m["covered"] else " (not fully covered)"}</td>'
        + "".join(f"<td>{_fmt(m[k], cur)}</td>" for k in ("pay", "spending", "saved", "one_offs", "interest", "to_investing", "into_brokerage",
                                                          "saved_confirmed_only", "to_confirm"))
        + f'<td>{_fmt(m["median3"], cur) if m["median3"] is not None else "—"}</td>'
        f'<td>{_fmt(m["median12"], cur) if m["median12"] is not None else "—"}</td>'
        f'<td>{m["suggested_rows"]}/{m["rows"]}</td></tr>' for m in months)
    people = "".join(
        f'<li>{escape(p["payee"])}: {p["months"]} months at about {_fmt(p["typical"], cur)}; filed as '
        + ", ".join(f'{escape(c["category"])}{" (excluded from spending)" if c["excluded"] else ""} ×{c["rows"]}' for c in p["categories"])
        + (' <span class="warn">⚠ lands in a transfer-like category in some or all months</span>' if p["misfiled"] else "") + "</li>"
        for p in result["recurring_people"]) or "<li>None found.</li>"
    sources = ", ".join(f"{escape(k)} {v}" for k, v in sorted(result["rows_by_source"].items()))
    typical = f"{_fmt(result['typical'], cur)} per month (median)" if result["typical"] is not None else "n/a"
    gaps = ", ".join(escape(f'{a["institution"]} / {a["kind"]}') for a in result["no_coverage_accounts"]) or "none"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Saved per month (actuals)</title><style>{CSS}</style><body>
<h1>Saved per month (actuals)</h1>
<p class="sub">{escape(result["view"])} · {escape(cur)} · {escape(months[0]["month"])} to {escape(months[-1]["month"])} · data {escape(data_age or "age unknown")} · typical (median): <strong>{typical}</strong></p>
<p class="note">{escape(DEFINITION)}</p>
<ul class="legend"><li><span class="sw" style="background:var(--bar)"></span>Saved (headline)</li>
<li><span class="sw" style="background:var(--one);opacity:.3;border:1px dashed var(--one)"></span>One-offs (outside the headline)</li>
<li><svg width="22" height="8"><line x1="0" x2="22" y1="4" y2="4" stroke="var(--ink)" stroke-width="2"/></svg>Trailing 3-month median</li>
<li><svg width="22" height="8"><line x1="0" x2="22" y1="4" y2="4" stroke="var(--ink2)" stroke-width="2" stroke-dasharray="6 4"/></svg>Trailing 12-month median</li>
<li><span class="sw" style="background:var(--grey)"></span>Not fully covered (no bar)</li><li>◆ one large credit that month</li></ul>
{_chart(result, cur)}
<h2>Month by month</h2>
<table><thead><tr><th>Month</th><th>Regular pay</th><th>Real spending</th><th>Saved</th><th>One-offs</th><th>Interest/div.</th><th>Moved to investing</th><th>Arrived at brokerage</th><th>Saved w/o AI-guessed rows</th><th>Card credits to confirm</th><th>3-mo median</th><th>12-mo median</th><th>AI-guess rows</th></tr></thead><tbody>{rows}</tbody></table>
<h2>How much rests on guesses</h2>
<p class="note">Rows in the period by how their category was decided: {sources}. "Saved w/o AI-guessed rows" drops the spending that rests only on an unconfirmed AI suggestion (an upper bound on saving). Spending also leaves out rows an unconfirmed suggestion put in a transfer-like category; those are not in either number.</p>
<h2>Recurring payments to people (check these are not hidden as transfers)</h2><ul class="note">{people}</ul>
<h2>What this does not see</h2>
<ul class="note"><li>Accounts with no transactions (unlinked or excluded): {gaps}. Payroll-deferred saving (401k, HSA) and employer stock never appear.</li>
<li>Debt paydown is under-counted where a loan is not linked.</li><li>Card timing: spending counts when the card charge posts, so cash balances lag; not reconciled to balances yet.</li>
<li>Months with a gap in any linked account's transaction coverage are greyed and have no bar. The current month is never plotted.</li></ul>
<script>{SCRIPT}</script></body></html>"""
