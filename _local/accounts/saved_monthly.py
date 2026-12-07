"""Saved per month (actuals): what the household really set aside each fully covered month, from real transactions only.

A standalone, read-only report. It reads no plan, scenario or house-plan input and writes nothing to any database.

Definition (printed on the report page too):
    saved = regular income deposits - real spending
over posted, non-pending rows of non-excluded accounts, using the dashboard's own code (`period_snapshot`, which applies
`tx_categories.resolve` and transfer matching) so the numbers agree with the Transactions page. Parts, never one opaque
number:
    1. regular pay      credits filed under Income (payroll default, a rule or a manual pick)
    2. one-offs         every other real credit (tax refunds, uncategorized deposits, transfers in from outside);
                        shown beside the bar and EXCLUDED from the headline. A credit filed as Income is always pay, even
                        a bonus: only you can say it is not (retag it), the code does not guess
    3. interest/dividends  filed under "Savings & investing" (a transfer-like category), so the dashboard does not count
                        them as income; shown, not in the headline
    4. real spending    negative rows that are not transfers, card payments, loan payments or moves to investing,
                        LESS refunds: a credit carrying a spending category you chose offsets that spending, as on the
                        Transactions page (so net on that page = saved + one-offs, exactly)
    5. moved to investing  debits from a cash account into "Savings & investing": saving, not spending; it is part of
                        `saved` already (nothing is subtracted), shown so you can see how much of it left the cash accounts

One multi-month `period_snapshot` is taken and its rows are grouped by posted month: calling it once per month loses
credits whose transfer partner sits across the month edge. Post-tax liquid saving only: 401k/HSA payroll deferrals never
appear as deposits, and accounts with no transactions (unlinked, excluded) are listed, not guessed.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, localcontext
from statistics import median
import re

from transactions import _midnight, period_snapshot, utc_date
from tx_categories import INCOME, is_transfer_category
from tx_periods import CASHLIKE

SAVINGS = "Savings & investing"
INTEREST = re.compile(r"interest|dividend|\bdiv\b|\bint\b", re.I)
PERSON_PAY = re.compile(r"zelle|venmo|cash ?app|paypal|apple cash|\bp2p\b", re.I)
BROKERAGE_KINDS = {"brokerage", "investments", "investment"}       # taxable accounts: money arriving there came from cash
INVESTING_KINDS = {"brokerage", "investments", "investment", "retirement", "ira", "roth ira", "401k", "401(k)", "pension",
                   "digital assets", "health savings", "hsa"}
BIG_SHARE = Decimal("0.5")       # a month with ONE non-pay credit above half the usual monthly pay is flagged (◆)
ZERO = Decimal(0)


def month_key(day):
    return str(day)[:7]


def _months(first, end):
    """'YYYY-MM' strings from the month of `first` up to (not including) the month of `end` (a first-of-month date)."""
    out, cursor = [], first.replace(day=1)
    while cursor < end:
        out.append(month_key(cursor))
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return out


def _bounds(month):
    start = date.fromisoformat(month + "-01")
    return start, (start + timedelta(days=32)).replace(day=1)


def _med(values):
    return Decimal(median(values)) if values else None


def analyse(db, view, currency, today, *, months_back=None):
    """The report data for one view and currency. `today` ends the data: the current partial month is never a bar."""
    last_full_end = today.replace(day=1)
    first_row = db.execute("""SELECT min(coalesce(t.posted_date, t.pending_date)) FROM account_transactions t
        JOIN accounts a ON a.id=t.account_id WHERE a.excluded=0 AND t.currency=? AND t.pending=0""", (currency,)).fetchone()[0]
    if not first_row or date.fromisoformat(first_row) >= last_full_end:
        return dict(view=view, currency=currency, months=[], rows_by_source={}, empty=True)
    first = date.fromisoformat(first_row)
    if months_back:
        first = max(first, (last_full_end - timedelta(days=31 * months_back)).replace(day=1))
    keys = _months(first, last_full_end)
    start, end = _bounds(keys[0])[0], last_full_end
    snap = period_snapshot(db, start, end, view)          # ONE snapshot over the whole range, then group by month
    rows = [r for r in snap.rows if r["currency"] == currency and not r["pending"]]
    in_range = [r for r in rows if str(start) <= r["posted_date"] < str(end)]

    accounts = [c for c in snap.coverage if c["currency"] == currency]
    linked = [c for c in accounts if c["linked"]]

    def covered(month, only=None):
        lo, hi = (_midnight(d) for d in _bounds(month))
        pool = [c for c in linked if only is None or (c["kind"] or "").casefold() in only]
        return bool(pool) and all(c["start_at"] is not None and c["start_at"] <= lo and c["end_at"] >= hi for c in pool)

    # Cash and card accounts whose synced history starts after the first month shown (or never did): the reason a month is partial.
    cash_gaps = [dict(name=c["nickname"], since=None if c["start_at"] is None else utc_date(c["start_at"]))
                 for c in linked if (c["kind"] or "").casefold() in CASHLIKE
                 and (c["start_at"] is None or c["start_at"] > _midnight(start))]
    by_month = {k: dict(month=k, covered=covered(k), cash_covered=covered(k, CASHLIKE), pay=ZERO, refunds=ZERO, one_offs=ZERO, interest=ZERO, spending=ZERO, to_investing=ZERO, into_brokerage=ZERO,
                        to_confirm=ZERO, biggest_credit=ZERO, rows=0, suggested_rows=0, suggested_spending=ZERO,
                        suggested_transfer_out=ZERO, one_off_rows=0) for k in keys}
    sources = defaultdict(int)
    for r in in_range:
        m = by_month[month_key(r["posted_date"])]
        amount = Decimal(r["amount"])
        m["rows"] += 1
        sources[r["category_source"]] += 1
        suggested = r["category_source"] == "suggested"
        m["suggested_rows"] += suggested
        if r["flow"] == "Review card credit":
            m["to_confirm"] += amount
        elif r["effective_transfer"]:
            if r["category"] == SAVINGS and amount > 0 and INTEREST.search(r["description"] or ""):
                m["interest"] += amount
            elif r["category"] == SAVINGS and amount < 0 and (r["kind"] or "").casefold() not in INVESTING_KINDS:
                m["to_investing"] += -amount
            elif amount > 0 and (r["kind"] or "").casefold() in BROKERAGE_KINDS:
                m["into_brokerage"] += amount        # the other leg of a move into a taxable account, whatever the bank leg was filed as
            elif suggested and amount < 0 and is_transfer_category(r["category"]):
                m["suggested_transfer_out"] += -amount      # left out of spending only because of an unconfirmed guess
        elif amount > 0:
            if r["refund"]:
                # Same rule as the Transactions totals: a credit with a spending category you chose offsets that spending.
                m["spending"] -= amount
                m["refunds"] += amount
            elif r["category"] == INCOME:
                m["pay"] += amount
            else:
                m["one_offs"] += amount
                m["one_off_rows"] += 1
                m["biggest_credit"] = max(m["biggest_credit"], amount)
        elif amount < 0:
            m["spending"] += -amount
            if suggested:
                m["suggested_spending"] += -amount
    out = [by_month[k] for k in keys]
    for m in out:
        m["saved"] = m["pay"] - m["spending"]
        m["saved_confirmed_only"] = m["pay"] - (m["spending"] - m["suggested_spending"])   # upper bound: guesses dropped
        m["saved_if_suggested_transfers_spent"] = m["saved"] - m["suggested_transfer_out"]  # lower bound
    pay_by_month = [m["pay"] for m in out if m["covered"] and m["pay"] > 0]
    usual_pay = _med(pay_by_month)
    for i, m in enumerate(out):
        m["big_credit"] = bool(usual_pay and m["biggest_credit"] > BIG_SHARE * usual_pay and m["one_off_rows"])
        for name, size, need in (("median3", 3, 3), ("median12", 12, 6)):
            window = [x["saved"] for x in out[max(0, i - size + 1):i + 1] if x["covered"]]
            m[name] = _med(window) if m["covered"] and len(window) >= need else None
    covered_months = [m for m in out if m["covered"]]
    return dict(view=view, currency=currency, today=today, start=start, end=end, months=out, empty=False,
                cash_gaps=cash_gaps, rows_by_source=dict(sources), uncovered=[m["month"] for m in out if not m["covered"]],
                no_coverage_accounts=[dict(kind=c["nickname"], institution=c["institution"]) for c in accounts if not c["linked"]],
                partly_covered_accounts=sum(1 for c in linked if c["start_at"] is None),
                typical=(covered_months[-1]["median12"] or covered_months[-1]["median3"]) if covered_months else None,
                recurring_people=recurring_people_payments(in_range), usual_pay=usual_pay,
                snapshot_totals=snap.totals.get(currency))


def recurring_people_payments(rows):
    """Fixed payments to an individual (same payee, near-constant amount, 3+ months), with the category they ended up in.

    A recurring Zelle that landed in a transfer-like category is silently NOT counted as spending: flagged."""
    groups = defaultdict(list)
    for r in rows:
        amount = Decimal(r["amount"])
        if amount < 0 and r["pending"] == 0 and PERSON_PAY.search(" ".join((r["description"] or "", r["payee"] or ""))):
            groups[r["clean_key"]].append(r)
    found = []
    for key, items in groups.items():
        months = {month_key(r["posted_date"]) for r in items}
        amounts = [-Decimal(r["amount"]) for r in items]
        typical = _med(amounts)
        near = [a for a in amounts if typical and abs(a - typical) <= typical * Decimal("0.10")]
        if len(months) < 3 or len(near) < 3:
            continue
        cats = defaultdict(int)
        for r in items:
            cats[(r["category"] or "Uncategorized", bool(r["effective_transfer"]))] += 1
        found.append(dict(payee=key, months=len(months), typical=typical,
                          categories=[dict(category=c, excluded=t, rows=n) for (c, t), n in sorted(cats.items())],
                          misfiled=any(t for (_, t) in cats), mixed=len(cats) > 1,
                          source=sorted({r["category_source"] for r in items})))
    return sorted(found, key=lambda f: -f["typical"])


def totals_check(result):
    """Whole-period check: the monthly bars' credits and spending must equal one snapshot over the same range.

    Returns (monthly credits, snapshot credits, monthly spending, snapshot spending), or None when the snapshot has no
    totals (an account is not covered over the whole range). The rows are the same, so any difference is a bug."""
    totals = result.get("snapshot_totals")
    if totals is None:
        return None
    months = result["months"]
    return (sum((m["pay"] + m["one_offs"] for m in months), ZERO), totals.credits,
            sum((m["spending"] for m in months), ZERO), totals.spending)
