"""Scenarios (L33): the public house-plan page's model, ported as it is, plus the verdict and the input spec.

Source of truth for the numbers: `compute(v)` and `drawSummary(v)` in the page (`house-plan/index.html`). This port is
pinned to that JavaScript by `scenarios_golden.json` (made by `scenarios_golden.js`, checked in test_scenarios.py), so
the two cannot drift apart silently. Known weak spots of the page's model (real vs nominal mixing, no taxes, ...) are
deliberately NOT fixed here; see house_plan_model_REVIEW.md. Money is plain floats, exactly like the page: this is a
what-if, not a ledger, and the golden test holds the result to within $1.

Inputs use the page's ids. `liquid` and `retire` are the household's REAL balances (never part of a saved scenario);
everything else is a slider.
"""
from dataclasses import dataclass

MAXM = 360          # model length = longest horizon (30 years)
INMAX = 120         # latest month an event can be set
HORIZONS = (5, 10, 20, 30)
BUILDUP = 0.8       # PMI stops once the loan is back at 80% of the purchase price
RESERVE_MONTHS = 6


@dataclass(frozen=True)
class Field:
    id: str
    label: str
    emoji: str
    lo: float            # slider range
    hi: float
    step: float
    default: float
    kind: str            # money | months | count | pct | pct0 | pct3 | plain1 | toggle
    hard_lo: float = None   # accepted range (typed / URL values may go beyond the slider)
    hard_hi: float = None
    hint: str = ""

    def clamp(self, value):
        lo = self.lo if self.hard_lo is None else self.hard_lo
        hi = self.hi if self.hard_hi is None else self.hard_hi
        return min(hi, max(lo, value))


_MONEY = (0, 1e9)
# Page defaults. "placeholder" marks a number the page made up; the dashboard overrides take/live with real data.
FIELDS = (
    Field("wed", "Budget", "💍", 0, 400000, 5000, 80000, "money", *_MONEY),
    Field("wedm", "When", "💍", 0, INMAX, 1, 12, "months", 0, INMAX),
    Field("price", "Price", "🏠", 400000, 3000000, 25000, 1200000, "money", *_MONEY,
          hint="Today's dollars; it grows with appreciation until you buy."),
    Field("buym", "When", "🏠", 0, INMAX, 1, 24, "months", 0, INMAX),
    Field("down", "Down payment", "🏠", 3, 40, 1, 20, "pct0", 0, 100, hint="Share of the price paid up front."),
    Field("kids", "How many", "👶", 0, 2, 1, 2, "count", 0, 2),
    Field("childm", "First child", "👶", 0, INMAX, 1, 36, "months", 0, INMAX),
    # --- Details ---
    Field("take", "Take-home pay / month", "💵", 5000, 60000, 500, 20000, "money", *_MONEY,
          hint="After tax, what lands in your account."),
    Field("live", "Living expenses / month (not rent)", "🛒", 0, 60000, 500, 9000, "money", *_MONEY,
          hint="Everything except rent or the mortgage."),
    Field("rent", "Rent today / month", "🔑", 0, 8000, 100, 3000, "money", *_MONEY,
          hint="Stops when you buy; the new housing cost replaces it."),
    Field("rate", "Mortgage rate (30-yr)", "🏦", 4, 9, 0.125, 7.25, "pct3", 0, 30),
    Field("close", "Closing costs", "🏦", 1, 5, 0.5, 2.5, "pct", 0, 20, hint="Share of the price."),
    Field("tax", "Property tax per $1,000", "🏠", 8, 20, 0.1, 12, "plain1", 0, 100,
          hint="Yearly tax per $1,000 of home value (12 = 1.2% a year)."),
    Field("ins", "Insurance / month", "🏠", 100, 600, 25, 400, "money", *_MONEY),
    Field("maint", "Upkeep / yr (share of value)", "🏠", 0.5, 3, 0.25, 1, "pct", 0, 30),
    Field("util", "Extra utilities vs renting / month", "🏠", 0, 1500, 25, 350, "money", *_MONEY),
    Field("appr", "Home appreciation / yr", "📈", 0, 6, 0.5, 3, "pct", 0, 20),
    Field("ret", "Return on savings / yr", "📈", 0, 8, 0.5, 4, "pct", 0, 30,
          hint="One steady yearly rate for savings and retirement."),
    Field("job2on", "Second income change", "💼", 0, 1, 1, 0, "toggle", 0, 1),
    Field("job2lost", "Take-home lost / month (negative = a raise)", "💼", -30000, 30000, 500, -5000, "money", -1e9, 1e9),
    Field("job2m", "Starts in", "💼", 0, INMAX, 1, 60, "months", 0, INMAX),
    Field("job2dur", "Lasts (0 = for good)", "💼", 0, 120, 1, 0, "months", 0, 360),
    # L33 extension: retirement & other grows at its own rate (the page uses `ret` for both; the golden cases do too
    # because they carry no `retr`, see compute).
    Field("retr", "Return on retirement / yr", "📈", 0, 10, 0.5, 7, "pct", 0, 30,
          hint="Retirement & other: 401(k), IRA and similar. Matches the Projection tab's 7% default."),
    Field("furn", "Furnishing & early repairs", "🛋️", 0, 100000, 5000, 30000, "money", *_MONEY),
    Field("birth", "One-time cost per child", "👶", 0, 100000, 1000, 15000, "money", *_MONEY),
    Field("childc", "Child, ages 0 to 2 / month", "👶", 0, 6000, 100, 2800, "money", *_MONEY),
    Field("childc3", "Child, ages 3 to 4 / month", "👶", 0, 6000, 100, 2300, "money", *_MONEY),
    Field("childc2", "Child, ages 5 to 12 / month", "👶", 0, 5000, 100, 1500, "money", *_MONEY),
    Field("childc4", "Child, ages 13 to 18 / month", "👶", 0, 5000, 100, 1100, "money", *_MONEY),
    Field("gap", "Second child after", "👶", 6, 60, 1, 30, "months", 6, 60),
    # L33 extension of the page's "spouse loses a job": any income change (job loss, stay-at-home, a new job at another
    # pay). `joblost` may be negative (a raise); `jobdur` 0 = for good. The page's own cases (duration >= 1, loss >= 0)
    # compute exactly as before (golden test).
    Field("jobon", "Income change", "💼", 0, 1, 1, 0, "toggle", 0, 1),
    Field("joblost", "Take-home lost / month (negative = a raise)", "💼", -30000, 30000, 500, 8000, "money", -1e9, 1e9),
    Field("jobm", "Starts in", "💼", 0, INMAX, 1, 30, "months", 0, INMAX),
    Field("jobdur", "Lasts (0 = for good)", "💼", 0, 120, 1, 24, "months", 0, 360),
)
BY_ID = {f.id: f for f in FIELDS}
DEFAULTS = {f.id: f.default for f in FIELDS}
# Real balances come from the accounts; these are the page's placeholders for an empty database.
PLACEHOLDER_START = {"liquid": 250000.0, "retire": 300000.0}
FRONT = ("wed", "wedm", "price", "buym", "down", "kids", "childm")      # the high-level controls
# Defaults that are the page's own guesses, not Young's decisions (timing) or real data (income); labelled in the UI.
PLACEHOLDERS = ("wedm", "buym", "childm", "take", "live", "rent")


def normalize(raw, defaults=None):
    """Only known keys, clamped to their accepted range, as floats (ints for counts and months). Unparsable values fall
    back to `defaults` (the page's, or the household's real take-home / living expenses); a typed URL must never 500."""
    out = dict(DEFAULTS if defaults is None else defaults)
    for key, value in raw.items():
        field = BY_ID.get(key)
        if field is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number != number or number in (float("inf"), float("-inf")):
            continue
        number = field.clamp(number)
        out[key] = int(round(number)) if field.kind in ("months", "count", "toggle") else number
    return out


class Model:
    """The result of `compute`: monthly arrays 0..MAXM and the scalars the verdict needs."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def income_drop(v, prefix, m):
    """Take-home lost in month m by one income change (`job` is the page's job loss; `job2` is the second change)."""
    if not v.get(prefix + "on"):
        return 0
    start, length = v[prefix + "m"], v[prefix + "dur"]
    return v[prefix + "lost"] if start <= m and (length == 0 or m < start + length) else 0


def compute(v, horizon_months):
    """The page's `compute(v)`; `v` holds every page id incl. `liquid` and `retire`. `horizon_months` is the page's HZ."""
    r = v["ret"] / 100 / 12
    r_retire = v.get("retr", v["ret"]) / 100 / 12
    appr = (1 + v["appr"] / 100) ** (1 / 12)
    i = v["rate"] / 1200
    liquid, retire, value, loan, pmt, bought = v["liquid"], v["retire"], 0.0, 0.0, 0.0, False
    births = [v["childm"]] if v["kids"] >= 1 else []
    if v["kids"] >= 2:
        births.append(v["childm"] + v["gap"])

    def child_cost(m):
        total = 0.0
        for b in births:
            a = m - b
            total += (0 if a < 0 else v["childc"] if a < 36 else v["childc3"] if a < 60
                      else v["childc2"] if a < 156 else v["childc4"] if a < 216 else 0)
        return total

    def upkeep(val):
        return val * v["tax"] / 1000 / 12 + v["ins"] + val * v["maint"] / 1200 + v["util"]

    pmi = price_buy = 0.0
    cash = housing_at_buy = price_at_buy = loan_at_buy = 0.0
    low_after, low_month = float("inf"), -1
    out = {k: [] for k in ("liquid", "equity", "retire", "total", "take", "spend", "save", "value", "loan")}
    for m in range(MAXM + 1):
        if m == v["wedm"]:
            liquid -= v["wed"]
        if m in births:
            liquid -= v["birth"] * births.count(m)
        if m == v["buym"]:
            price_at_buy = v["price"] * (1 + v["appr"] / 100) ** (m / 12)
            down = price_at_buy * v["down"] / 100
            closing = price_at_buy * v["close"] / 100
            cash = down + closing + v["furn"]
            liquid -= cash
            value, loan, loan_at_buy, bought = price_at_buy, price_at_buy - down, price_at_buy - down, True
            pmt = loan / 360 if i == 0 else loan * i / (1 - (1 + i) ** -360)
            price_buy = price_at_buy
            pmi = loan * 0.005 / 12 if v["down"] < 20 else 0.0
            housing_at_buy = pmt + upkeep(value) + pmi
        if m <= horizon_months and liquid < low_after:
            low_after, low_month = liquid, m
        out["liquid"].append(liquid)
        out["retire"].append(retire)
        out["equity"].append(value - loan)
        out["value"].append(value)
        out["loan"].append(loan)
        out["total"].append(liquid + retire + value - loan)
        inc = v["take"] - income_drop(v, "job", m) - income_drop(v, "job2", m)
        exp = v["live"] + ((pmt + upkeep(value) + (pmi if loan > BUILDUP * price_buy else 0)) if bought else v["rent"]) \
            + child_cost(m)
        out["take"].append(inc)
        out["spend"].append(exp)
        out["save"].append(inc - exp)
        if m < MAXM:
            liquid = liquid * (1 + r) + (inc - exp)
            if bought and loan > 0:
                loan -= pmt - loan * i
                if loan < 0:
                    loan = 0
            if bought:
                value *= appr
            retire *= 1 + r_retire
    child_peak = max(child_cost(m) for m in range(horizon_months + 1))
    spend = v["live"] + housing_at_buy + child_peak
    return Model(**out, cash=cash, housing_at_buy=housing_at_buy, price_at_buy=price_at_buy, loan_at_buy=loan_at_buy,
                 low_after=low_after, low_month=low_month, reserve=RESERVE_MONTHS * spend, births=births,
                 horizon=horizon_months)


def year_text(m):
    """The page's `yrText`: 'now' or 'Yr 2.5'."""
    return "now" if m == 0 else "Yr " + format(round(m / 12, 1), "g")


def verdict(v, model, money):
    """The page's `drawSummary` verdict. Returns level (0 comfortable / 1 tight / 2 short), a one-sentence reason (the
    page's `verdict` string), the short status text, and the pieces the tiles reuse. `money` formats a number."""
    low, when = model.low_after, year_text(model.low_month)
    early = model.low_month < v["buym"]
    where = "before the purchase" if early else "after buying"
    pct = model.housing_at_buy / max(1, v["take"]) * 100
    incons, heavy = v["live"] + v["rent"] > v["take"], pct > 35
    level, parts, text = 0, [], None
    if low < 0:
        level, text = 2, "Short: cash runs out"
        parts.append(f"This does not work yet: cash runs out {where}, around {when}.")
    elif low < model.reserve:
        level, text = 1, "Below a 6-month reserve"
        parts.append(f"This is tight: cash dips below a 6-month reserve (about {money(model.reserve)}).")
    if incons:
        level = max(level, 1)
        text = text or "Check your inputs"
        parts.append(f"Your living expenses plus rent ({money(v['live'] + v['rent'])}) are more than your take-home "
                     f"({money(v['take'])}), so you would not be saving anything today. Check them.")
    if heavy:
        level = max(level, 1)
        text = text or "Housing is over 35% of take-home"
        parts.append(f"Housing would take {pct:.0f}% of take-home, above the usual 35% guide.")
    if not parts:
        text = "Above a 6-month reserve"
        parts.append("You can afford this: cash stays above a 6-month reserve.")
    reason = " ".join(parts)
    sentence = reason + f" Tightest month: {when} ({where}), {money(low)}."
    return dict(level=level, word=("Comfortable", "Tight", "Short")[level], icon=("🟢", "🟡", "🔴")[level],
                text=text, reason=reason, sentence=sentence, pct=pct, when=when, where=where, early=early)


def events(v, model):
    """(month, kind, label, cash effect) for every life event inside the model, in time order."""
    out = [(v["wedm"], "wedding", "Wedding", -v["wed"])]
    out.append((v["buym"], "house", "House", -model.cash))
    if v["jobon"]:
        out.append((v["jobm"], "job", "Income change", -v["joblost"] * v["jobdur"]))
    if v.get("job2on"):
        out.append((v["job2m"], "job", "Income change 2", -v["job2lost"] * v["job2dur"]))
    for k, b in enumerate(model.births):
        out.append((b, "child", "Child" if v["kids"] == 1 else f"Child {k + 1}", -v["birth"]))
    return sorted(out, key=lambda e: e[0])
