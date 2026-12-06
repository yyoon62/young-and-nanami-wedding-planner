"""Cash flows on the Transactions page: same rules as the summary card, shared filters, linked months, honest labels."""
from datetime import date
from decimal import Decimal
import re
import unittest

from transactions import period_snapshot
from transactions_ui import render_transactions
from tx_cashflow_chart import chart, compact, flows, month_keys, section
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
        self.assertEqual((svg.count('class="sv-up'), svg.count('class="sv-down'), svg.count('class="sv-net"')), (3, 2, 3))
        self.assertEqual(svg.count('class="sv-zero"'), 1)
        self.assertEqual(svg.count('class="sv-sel"'), 1)                                  # the open period is highlighted
        self.assertEqual(re.findall(r'<a class="sv-col" href="([^"]+)"', svg), [f"/transactions?month=2026-{m:02d}" for m in (9, 10, 11)])
        base = float(re.search(r'class="sv-zero" x1="[\d.]+" x2="[\d.]+" y1="([\d.]+)"', svg).group(1))
        up = float(re.search(r'class="sv-up" d="M[\d.]+,([\d.]+)V', svg).group(1))
        self.assertEqual(up, base)                                                        # columns grow from the baseline

    def test_only_the_biggest_in_and_out_get_a_figure(self):
        months = [fake_month(f"2026-{m:02d}", i * 100 + 500, i * 50 + 300) for m, i in zip(range(1, 9), range(8))]
        svg = chart(months, "USD", href=lambda k: "#")
        self.assertEqual(len(re.findall(r'class="sv-val"', svg)), 2)
        self.assertEqual(len(re.findall(r'class="sv-axis"', svg)), 8)

    def test_partial_and_current_months_are_lighter_and_the_tooltip_says_so(self):
        svg = chart([fake_month("2026-10", 100, 50), fake_month("2026-11", 100, 50), fake_month("2026-12", 40, 10)], "USD",
                    href=lambda k: "#", partial={"2026-10"}, so_far="2026-12")
        self.assertEqual(svg.count("sv-part"), 4)          # Oct (in+out) and the current month (in+out)
        self.assertIn("so far", svg)
        self.assertIn("no synced data for the whole month", svg)
        self.assertIn(">Now<", svg)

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
        links = re.findall(r'<a class="sv-col" href="([^"]+)"', block(self.html("month=2026-11&q=shop&cat=Shopping")))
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

    def test_a_longer_period_extends_the_chart_and_one_month_of_history_shows_nothing(self):
        self.assertIn("Cash flows", self.html("period=all"))
        with self.db:
            self.db.execute("DELETE FROM account_transactions WHERE posted_date < '2026-11-01'")
        self.assertNotIn("Cash flows", self.html("month=2026-11"))


if __name__ == "__main__":
    unittest.main()
