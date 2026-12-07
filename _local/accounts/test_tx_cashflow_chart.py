"""Cash flows on the Transactions page: same rules as the summary card, shared filters, linked months, honest labels."""
from datetime import date
from decimal import Decimal
import re
import unittest

from transactions import period_snapshot
from transactions_ui import render_transactions
from tx_cashflow_chart import TOP, H, BOTTOM, average_net, caption, chart, compact, flows, month_keys, section, window_average
from transactions_ui import CHART_MAX_MONTHS
from tx_fixture import Fixture, TOKEN, VIEWS, cover, put_row, source_of

D = Decimal
TODAY = date(2026, 12, 15)


def block(html):
    return html.split("<h2>Cash flows</h2>")[1].split("</section>")[0]


def fake_month(key, money_in, money_out):
    m = dict(money_in=D(money_in), money_out=D(money_out), top_in=(D(money_in), "pay"), top_out=(D(money_out), "shop"), rows=2)
    m["net"] = m["money_in"] - m["money_out"]
    return key, m


class Pure(unittest.TestCase):
    def test_compact_labels(self):
        self.assertEqual([compact(D(v), "USD") for v in ("23227.4", "-8664", "850.4", "-999.6", "12000", "0")],
                         ["$23.2k", "-$8.7k", "$850", "-$1k", "$12k", "$0"])

    def test_month_keys_cross_a_year(self):
        self.assertEqual(month_keys(date(2025, 11, 20), date(2026, 2, 3)), ["2025-11", "2025-12", "2026-01", "2026-02"])

    def test_in_up_out_down_net_dot_and_links(self):
        months = [fake_month("2026-09", 3000, 2000), fake_month("2026-10", 3000, 3500), fake_month("2026-11", 100, 0)]
        svg = chart(months, "USD", href=lambda k: f"/transactions?month={k}", selected={"2026-10"})
        marks = re.sub(r'<g class="sv-tip .*?</g>', "", svg)                              # the hover cards carry their own swatches
        self.assertEqual((marks.count('class="sv-up'), marks.count('class="sv-down'), marks.count('class="sv-net"')), (3, 2, 3))
        self.assertEqual(svg.count('class="sv-zero"'), 1)
        self.assertEqual(svg.count('class="sv-sel"'), 1)                                  # the open period is highlighted
        self.assertEqual(re.findall(r'<a class="sv-col sv-c\d+" href="([^"]+)"', svg), [f"/transactions?month=2026-{m:02d}" for m in (9, 10, 11)])
        base = float(re.search(r'class="sv-zero" x1="[\d.]+" x2="[\d.]+" y1="([\d.]+)"', svg).group(1))
        up = float(re.search(r'class="sv-up" d="M[\d.]+,([\d.]+)V', svg).group(1))
        self.assertEqual(up, base)                                                        # columns grow from the baseline

    def test_only_the_biggest_in_and_out_get_a_figure(self):
        months = [fake_month(f"2026-{m:02d}", i * 100 + 500, i * 50 + 300) for m, i in zip(range(1, 9), range(8))]
        svg = chart(months, "USD", href=lambda k: "#")
        self.assertEqual(len(re.findall(r'class="sv-val"', svg)), 2)
        self.assertGreater(svg.index('class="sv-val"'), svg.rindex('class="sv-hit"'))                   # figures sit above every column's band
        self.assertEqual(len(re.findall(r'class="sv-axis"', svg)), 8)

    def test_partial_and_current_months_are_lighter_and_the_tooltip_says_so(self):
        svg = chart([fake_month("2026-10", 100, 50), fake_month("2026-11", 100, 50), fake_month("2026-12", 40, 10)], "USD",
                    href=lambda k: "#", partial={"2026-10"}, so_far="2026-12")
        self.assertEqual(svg.count("sv-part"), 4)          # Oct (in+out) and the current month (in+out)
        self.assertIn("so far", svg)
        self.assertIn("no synced data for the whole month", svg)
        self.assertIn(">Now<", svg)

    def test_each_column_has_a_hover_card_with_its_cash_in_cash_out_and_net(self):
        months = [fake_month("2026-09", 3000, 2000), fake_month("2026-10", 1234, 3500), fake_month("2026-11", 100, 0)]
        svg = chart(months, "USD", href=lambda k: "#")
        cards = re.findall(r'<g class="sv-tip sv-t(\d+)" aria-hidden="true">(.*?)</g>', svg)
        self.assertEqual([i for i, _ in cards], ["0", "1", "2"])                       # paired with .sv-c0 .sv-c1 .sv-c2
        text = re.sub(r"<[^>]+>", " ", cards[1][1])
        for expected in ("Oct 2026", "Cash in", "$1,234", "Cash out", "$3,500", "Net", "-$2,266"):
            self.assertIn(expected, text)
        self.assertLess(svg.index("sv-c2"), svg.index("sv-tip sv-t0"))                  # every card is drawn after every column
        self.assertNotIn("<title", svg)                                                 # no second, native tooltip
        partial = chart(months, "USD", href=lambda k: "#", partial={"2026-10"})
        self.assertIn("Partial data", partial)                                          # short enough to fit the 150-unit card
        self.assertIn('aria-label="Oct 2026: in $1,234.00', svg)                        # the same facts for screen readers

    def test_the_card_sits_on_the_side_away_from_its_column(self):
        months = [fake_month(f"2026-{m:02d}", 100, 50) for m in range(1, 9)]
        svg = chart(months, "USD", href=lambda k: "#")
        x = lambda i: float(re.search(rf'sv-t{i}" aria-hidden="true"><rect class="sv-tipbox" x="([\d.]+)"', svg).group(1))
        self.assertGreater(x(0), 200)                                                   # first column: card on the right
        self.assertLess(x(7), 200)                                                      # last column: card on the left

    def test_the_stylesheet_pairs_every_possible_column_with_its_card(self):
        css = open("style.css").read()
        for i in range(CHART_MAX_MONTHS):
            self.assertIn(f".sv-c{i}:hover ~ .sv-t{i}", css)
            self.assertIn(f".sv-c{i}:focus ~ .sv-t{i}", css)

    def test_the_tiles_show_the_average_per_month_with_exact_figures_on_hover(self):
        months = [fake_month(f"2026-{m:02d}", 100 * m, 50 * m) for m in range(1, 9)]          # Jan..Aug, Aug is the month so far
        html = section(months, "USD", href=lambda k: "#", so_far="2026-08")                   # no period given: last six full months
        tiles = {k: (title, text) for k, title, text in re.findall(r'data-avg="(\w+)" title="([^"]*)">([^<]*)<', html)}
        self.assertEqual(tiles, {"in": ("$450.00", "$450"), "out": ("$225.00", "$225"), "net": ("$225.00", "$225")})   # Feb..Jul
        self.assertIn("The last 6 full months", html)
        self.assertEqual(re.findall(r'<span class="sv-tile-l">(?:<i[^>]*></i> )?([^<]+)</span>', html), ["Money in", "Money out", "Net"])
        self.assertNotIn("sv-head", html)
        self.assertIn("Average per month", html)

    def test_a_given_period_average_replaces_the_default_and_moves_the_line(self):
        months = [fake_month(f"2026-0{m}", 1000, 500) for m in range(1, 5)]
        avg = dict(money_in=D(900), money_out=D(1400), net=D(-500), months=D(3), whole=True, days=90)
        html = section(months, "USD", href=lambda k: "#", average=avg, average_text="Sep 2026 to Nov 2026 · 3 months")
        self.assertIn(">$900<", html)
        self.assertIn(">$1.4k<", html)
        self.assertIn(">-$500<", html)
        self.assertIn("Sep 2026 to Nov 2026 · 3 months", html)
        svg = html[html.index("<svg"):html.index("</svg>")]
        base = float(re.search(r'class="sv-zero" x1="[\d.]+" x2="[\d.]+" y1="([\d.]+)"', svg).group(1))
        self.assertGreater(self.avg_y(svg), base)                                             # a negative average sits below the baseline
        self.assertIn(">-$500<", svg)                                                         # the line's label is the same figure
        far = dict(avg, net=D(-5000))                                                         # beyond every column: the plot makes room
        svg = section(months, "USD", href=lambda k: "#", average=far)
        self.assertLessEqual(self.avg_y(svg[svg.index("<svg"):]), H - BOTTOM)

    def test_the_chart_carries_what_the_drag_script_needs(self):
        months = [fake_month("2026-09", 3000, 2000), fake_month("2026-10", 3000, 3500), fake_month("2026-11", 100, 40)]
        svg = chart(months, "USD", href=lambda k: "#", so_far="2026-11", range_href="/transactions?from=FROMMONTH&to=TOMONTH")
        for attr in ("data-n=\"3\"", "data-left=", "data-slot=", "data-y0=", "data-scale=", "data-symbol=\"$\"", "data-currency=\"USD\""):
            self.assertIn(attr, svg)
        self.assertIn("FROMMONTH", svg)
        cols = re.findall(r'<a class="sv-col sv-c\d+"[^>]*data-month="([^"]+)" data-in="([^"]+)" data-out="([^"]+)"( data-partial="1")?', svg)
        self.assertEqual([(m, i, o, bool(p)) for m, i, o, p in cols],
                         [("2026-09", "3000", "2000", False), ("2026-10", "3000", "3500", False), ("2026-11", "100", "40", True)])
        self.assertEqual(svg.count('class="sv-pick"'), 3)                                     # a hidden band per column, shown by script

    def test_window_average_whole_months_rolling_windows_and_the_month_so_far(self):
        def r(day, amount, **kw):
            row = dict(posted_date=day, amount=amount, pending=False, effective_transfer=False, flow="Cash flow", refund=False, clean_key="x", description="x")
            return {**row, **kw}
        rows = [r("2026-09-05", "3000.00"), r("2026-09-10", "-1000.00"), r("2026-10-05", "3000.00"), r("2026-10-10", "-2000.00"),
                r("2026-11-05", "3000.00"), r("2026-11-10", "-3000.00"), r("2026-10-12", "400.00", refund=True),
                r("2026-10-15", "-5000.00", effective_transfer=True), r("2026-10-16", "9.00", flow="Review card credit"),
                dict(r("2026-10-17", "-77.00"), pending=True)]
        today = date(2026, 12, 15)
        three = window_average(rows, date(2026, 9, 1), date(2026, 12, 1), today)
        self.assertEqual((three["money_in"], three["money_out"], three["net"], three["months"], three["whole"]),
                         (D(3000), D(5600) / 3, D(3400) / 3, D(3), True))                     # Sep..Nov; the refund lowers out; transfers, pending, to-confirm are left out
        one = window_average(rows, date(2026, 10, 1), date(2026, 11, 1), today)
        self.assertEqual((one["money_in"], one["money_out"]), (D(3000), D(1600)))             # exactly that month's column
        self.assertEqual(flows(rows, ["2026-10"])["2026-10"]["money_out"], one["money_out"])
        rolling = window_average(rows, date(2026, 11, 1), date(2026, 12, 1), date(2026, 11, 15))   # a month still in progress: end clipped to today
        self.assertFalse(rolling["whole"])
        self.assertEqual(rolling["days"], 15)
        self.assertEqual(rolling["money_in"], D(3000) / (D(15) / D("30.4375")))               # scaled to a month by days / 30.4375
        self.assertEqual(window_average([], date(2026, 9, 1), date(2026, 9, 1), today)["months"], 0)   # an empty window cannot divide by zero

    def test_captions_name_what_is_averaged(self):
        whole3 = dict(whole=True, months=D(3))
        self.assertEqual(caption("Sep 2026 to Nov 2026", whole3), "Sep 2026 to Nov 2026 · 3 months")
        self.assertEqual(caption("November 2026", dict(whole=True, months=D(1))), "November 2026")
        self.assertEqual(caption("the last 30 days", dict(whole=False, months=D("0.98"))), "The last 30 days")

    def avg_y(self, svg):
        return float(re.search(r'class="sv-avg" x1="[\d.]+" x2="[\d.]+" y1="([\d.]+)"', svg).group(1))

    def test_a_dotted_line_marks_the_average_net_on_the_same_axis(self):
        up = [fake_month(f"2026-0{m}", 1000, 0) for m in range(1, 5)]
        down = [fake_month(f"2026-0{m}", 0, 1000) for m in range(1, 5)]
        self.assertEqual(self.avg_y(chart(up, "USD", href=lambda k: "#")), TOP)             # average net = the tallest column's top
        self.assertEqual(self.avg_y(chart(down, "USD", href=lambda k: "#")), H - BOTTOM)    # average net = the lowest column's end
        mixed = chart([fake_month("2026-01", 1000, 0), fake_month("2026-02", 0, 1000)], "USD", href=lambda k: "#")
        base = float(re.search(r'class="sv-zero" x1="[\d.]+" x2="[\d.]+" y1="([\d.]+)"', mixed).group(1))
        self.assertEqual(self.avg_y(mixed), base)                                           # net +1000 and -1000 average to zero
        self.assertIn(">$0<", mixed)

    def test_the_line_uses_the_last_six_full_months_and_ignores_the_month_so_far(self):
        months = [fake_month(f"2026-{m:02d}", 100 * m, 50 * m) for m in range(1, 9)]       # Jan..Aug, Aug in progress
        self.assertEqual(average_net(months, "2026-08"), D(225))                            # Feb..Jul: 50 * (2+..+7) / 6
        bigger_now = months[:-1] + [fake_month("2026-08", 99999, 0)]
        self.assertEqual(average_net(bigger_now, "2026-08"), D(225))                        # the partial month never moves it
        self.assertEqual(average_net([fake_month("2026-01", 0, 0)[0:1] + (dict(fake_month("2026-01", 0, 0)[1], rows=0),)], None), None)

    def test_the_line_is_labelled_listed_in_the_legend_and_beneath_the_hover_cards(self):
        months = [fake_month(f"2026-{m:02d}", 1000 + m, 500) for m in range(1, 7)]
        svg = chart(months, "USD", href=lambda k: "#")
        self.assertIn(">$504<", svg)                                                    # 503.5, shown rounded; exact below
        self.assertLess(svg.index('class="sv-avg"'), svg.index("sv-tip sv-t0"))             # a hover card paints over the line
        self.assertIn("average net per month $503.50", svg)                                 # and it is in the accessible name
        self.assertIn("Average net per month", section(months, "USD", href=lambda k: "#"))
        self.assertNotIn("style=", section(months, "USD", href=lambda k: "#"))

    def test_all_zero_months_do_not_divide_by_zero(self):
        self.assertIn("<svg", chart([fake_month("2026-10", 0, 0), fake_month("2026-11", 0, 0)], "USD", href=lambda k: "#"))

    def test_too_little_history_shows_nothing(self):
        self.assertEqual(section([fake_month("2026-11", 1, 1)], "USD", href=lambda k: "#"), "")

    def test_no_inline_styles_scripts_and_escaped_text(self):
        m = fake_month("2026-10", 100, 50)
        m[1]["top_out"] = (D(50), "<b>x</b>")
        html = section([m, fake_month("2026-11", 100, 50)], "USD", href=lambda k: "#", filters_note='search “<i>”')
        self.assertNotIn("style=", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<b>x</b>", html)
        self.assertIn("<details", html)                    # a table view: the figures are not colour alone


class OnThePage(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.acct = self.account("Checking")
        self.src = source_of(self.db, self.acct)
        for m, pay, spend in (("2026-09", "3000.00", "-2000.00"), ("2026-10", "3000.00", "-3500.00"), ("2026-11", "3000.00", "-1000.00")):
            self.put(f"{m}-01", pay, f"EMPLOYER {m}", "Income")
            self.put(f"{m}-10", spend, f"SHOP {m}", "Shopping")
        self.put("2026-09-12", "400.00", "SHOP REFUND", "Shopping")          # a refund: lowers spending
        self.put("2026-09-20", "900.00", "TAX REFUND")                       # a one-off credit: counted (money in)
        self.put("2026-10-05", "-250.00", "FLIGHT", "Travel")
        self.put("2026-10-09", "-5000.00", "BIG ONE OFF PAYMENT")            # a one-off debit: counted (money out)
        cover(self.db, "2026-09-01", "2026-12-01")

    def put(self, day, amount, description, category=None):
        put_row(self.db, self.acct, self.src, "USD", day, amount, description)
        if category:
            with self.db:
                self.db.execute("UPDATE account_transactions SET category=?, category_manual=1 WHERE description=? AND posted_date=?",
                                (category, description, day))

    def html(self, query="month=2026-11"):
        return render_transactions(self.db, query, token=TOKEN, allowed_views=VIEWS, today=TODAY)

    def test_every_month_equals_the_summary_card_and_one_offs_are_counted(self):
        for key in ("2026-09", "2026-10", "2026-11"):
            card = period_snapshot(self.db, date.fromisoformat(key + "-01"), date(2026, int(key[5:]) + 1, 1), "Household").totals["USD"]
            rows = period_snapshot(self.db, date(2026, 9, 1), date(2026, 12, 1), "Household").rows
            m = flows(rows, [key])[key]
            self.assertEqual((m["money_in"], m["money_out"], m["net"]), (card.credits, card.spending, card.net), key)
        sep = flows(period_snapshot(self.db, date(2026, 9, 1), date(2026, 10, 1), "Household").rows, ["2026-09"])["2026-09"]
        self.assertEqual((sep["money_in"], sep["money_out"]), (D(3900), D(1600)))     # 3000 pay + 900 tax refund; 2000 - 400 refund
        octo = flows(period_snapshot(self.db, date(2026, 10, 1), date(2026, 11, 1), "Household").rows, ["2026-10"])["2026-10"]
        self.assertEqual(octo["money_out"], D(8750))                                  # the 5,000 one-off is included
        self.assertEqual(octo["top_out"][0], D(5000))                                 # and shown as the month's largest item

    def test_the_section_is_titled_cash_flows_and_follows_the_open_period(self):
        html = self.html("month=2026-10")
        self.assertIn("<h2>Cash flows</h2>", html)
        self.assertNotIn("Saved each month", html)
        self.assertEqual(block(html).count('class="sv-sel"'), 1)                      # October is highlighted
        self.assertNotIn("style=", block(html))

    def test_months_link_to_themselves_and_keep_the_other_filters(self):
        links = re.findall(r'<a class="sv-col sv-c\d+" href="([^"]+)"', block(self.html("month=2026-11&q=shop&cat=Shopping")))
        self.assertTrue(links)
        self.assertTrue(all("q=shop" in l and "cat=Shopping" in l for l in links), links)
        self.assertEqual({re.search(r"month=(\d{4}-\d{2})", l).group(1) for l in links} >= {"2026-09", "2026-10", "2026-11"}, True)

    def test_list_filters_change_the_chart_and_are_named(self):
        everything = block(self.html("month=2026-10"))
        only_shop = block(self.html("month=2026-10&q=shop"))
        self.assertNotIn("Filtered:", everything)
        self.assertIn('Filtered: search “shop”', only_shop)
        self.assertNotEqual(re.findall(r'aria-label="[^"]+"', everything), re.findall(r'aria-label="[^"]+"', only_shop))
        big = block(self.html("month=2026-10&min=1000"))
        self.assertIn("larger than 1000", big)
        self.assertIn("Net", big)

    def tiles(self, query):
        html = block(self.html(query))
        return {k: v for k, v in re.findall(r'data-avg="(\w+)" title="[^"]*">([^<]*)<', html)}, \
            re.search(r"data-avg-caption>([^<]*)<", html).group(1)

    def test_the_average_follows_the_open_period(self):
        sep_nov, caption_ = self.tiles("from=2026-09&to=2026-11")
        self.assertEqual(caption_, "Sep 2026 to Nov 2026 · 3 months")
        rows = period_snapshot(self.db, date(2026, 9, 1), date(2026, 12, 1), "Household").rows
        expected = window_average(rows, date(2026, 9, 1), date(2026, 12, 1), TODAY)
        self.assertEqual(sep_nov, {"in": compact(expected["money_in"], "USD"), "out": compact(expected["money_out"], "USD"),
                                   "net": compact(expected["net"], "USD")})
        october, caption_ = self.tiles("month=2026-10")
        self.assertEqual(caption_, "Oct 2026")
        self.assertEqual(october["out"], "$8.8k")                                             # October out: 3500 + 250 + 5000 = 8750
        self.assertNotEqual(october, sep_nov)
        quiet, caption_ = self.tiles("period=30d")                                            # Nov 17 to Dec 15: no transactions at all
        self.assertEqual(caption_, "The last 30 days")
        self.assertEqual(quiet, {"in": "$0", "out": "$0", "net": "$0"})                       # the history chart is still there

    def test_the_average_follows_the_list_filters_too(self):
        everything, _ = self.tiles("from=2026-09&to=2026-11")
        shops, _ = self.tiles("from=2026-09&to=2026-11&q=shop")
        self.assertNotEqual(everything, shops)
        self.assertEqual(shops["in"], "$0")                                                   # the search leaves only SHOP rows, all money out or refund

    def test_the_range_link_template_keeps_the_other_filters(self):
        href = re.search(r'data-range-href="([^"]+)"', block(self.html("month=2026-11&q=shop&cat=Shopping"))).group(1)
        self.assertIn("from=FROMMONTH", href)
        self.assertIn("to=TOMONTH", href)
        self.assertIn("q=shop", href)
        self.assertNotIn("month=2026", href)

    def test_a_longer_period_extends_the_chart_and_one_month_of_history_shows_nothing(self):
        self.assertIn("Cash flows", self.html("period=all"))
        with self.db:
            self.db.execute("DELETE FROM account_transactions WHERE posted_date < '2026-11-01'")
        self.assertNotIn("Cash flows", self.html("month=2026-11"))


if __name__ == "__main__":
    unittest.main()
