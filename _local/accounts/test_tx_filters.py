"""L26 part 11: filters are click targets (owner tabs, currency tabs, pending toggle, search), never dropdowns."""
from datetime import date
import re
import unittest
from urllib.parse import parse_qs, urlsplit

from transactions_ui import render_transactions
from tx_fixture import Fixture, TOKEN, VIEWS, tx
from tx_filters import view_after_click


def query(href):
    return {k: v[0] for k, v in parse_qs(urlsplit(href.replace("&amp;", "&")).query, keep_blank_values=True).items()}


class Tabs(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.account("Young bank", owner="Young")
        self.account("Nanami bank", owner="Nanami")
        self.account("Joint card", "Credit card", owner="Joint")
        self.account("Euro bank", owner="Young", currency="EUR")
        self.add("Young bank", tx("a", "2026-11-03", "-10.00", "Young Shop"))
        self.add("Nanami bank", tx("b", "2026-11-04", "-20.00", "Nanami Shop"))
        self.add("Joint card", tx("c", "2026-11-05", "-30.00", "Joint Shop"))
        self.add("Euro bank", tx("d", "2026-11-06", "-40.00", "Euro Shop", ))
        self.sync()

    def html(self, q="month=2026-11", **kw):
        return render_transactions(self.db, q, token=TOKEN, allowed_views=kw.pop("allowed", VIEWS),
                                   today=date(2026, 11, 28), **kw)

    def tabs(self, html, label):
        nav = re.search(rf'<nav class="owner-tabs tx-tabs[^"]*" aria-label="{label}">(.*?)</nav>', html, re.S)
        return nav.group(1) if nav else ""

    def test_view_click_rule_is_the_accounts_one_both_or_neither_is_household(self):
        for view, person, expected in (("Household", "Young", "Young"), ("Household", "Nanami", "Nanami"),
                                       ("Young", "Young", "Household"), ("Young", "Nanami", "Household"),
                                       ("Nanami", "Young", "Household"), ("Nanami", "Nanami", "Household")):
            self.assertEqual(view_after_click(view, person), expected, (view, person))

    def test_no_dropdown_and_no_month_input_anywhere_in_the_filters(self):
        html = self.html()
        top = html[:html.index("<section><h2>Transactions")]
        for gone in ("<select", 'type="month"', "<option", "All categories", "All currencies", "Hide</option>"):
            self.assertNotIn(gone, top)

    def test_owner_tabs_filter_on_the_effective_owner_and_toggle_back(self):
        html = self.html()
        views = self.tabs(html, "Whose transactions")
        self.assertNotIn("aria-current", views)                                     # Household: neither pill is lit
        young = query(re.search(r'<a href="([^"]+)"[^>]*>Young</a>', views).group(1))
        nanami = query(re.search(r'<a href="([^"]+)"[^>]*>Nanami</a>', views).group(1))
        self.assertEqual((young["view"], nanami["view"]), ("Young", "Nanami"))
        shown = self.html(f"month=2026-11&view={young['view']}")
        self.assertIn("Young Shop", shown)
        self.assertIn("Joint Shop", shown)                                          # joint accounts belong to both
        self.assertNotIn("Nanami Shop", shown)
        lit = self.tabs(shown, "Whose transactions")
        self.assertRegex(lit, r'aria-current="page"[^>]*>Young</a>')
        back = query(re.search(r'<a href="([^"]+)"[^>]*>Young</a>', lit).group(1))
        self.assertEqual(back["view"], "Household")                                 # clicking the lit pill clears it
        both = query(re.search(r'<a href="([^"]+)"[^>]*>Nanami</a>', lit).group(1))
        self.assertEqual(both["view"], "Household")                                 # Young + Nanami = Household
        # An override on one row moves it between the views (effective owner, part 1).
        row = self.row("Joint Shop")["row_id"]
        self.post(row, action="owner", owner="Young")                              # Joint -> Nanami only
        self.assertNotIn("Joint Shop", self.html("month=2026-11&view=Young"))
        self.assertIn("Joint Shop", self.html("month=2026-11&view=Nanami"))

    def test_currency_tabs_only_with_more_than_one_currency_and_never_a_select(self):
        html = self.html()
        cur = self.tabs(html, "Currency")
        self.assertEqual(re.findall(r">([A-Za-z]+)</a>", cur), ["All", "EUR", "USD"])
        eur = query(re.search(r'<a href="([^"]+)"[^>]*>EUR</a>', cur).group(1))
        self.assertEqual(eur["currency"], "EUR")
        only = self.html("month=2026-11&currency=EUR")
        self.assertIn("Euro Shop", only)
        self.assertNotIn("Young Shop", only)
        self.assertRegex(self.tabs(only, "Currency"), r'aria-current="page"[^>]*>EUR</a>')
        self.assertEqual(html.count('class="card tx-card"'), 2)                     # a card per currency regardless
        # one currency in the data: no chip row at all
        with self.db:
            self.db.execute("DELETE FROM account_transactions WHERE currency='EUR'")
            self.db.execute("UPDATE accounts SET excluded=1 WHERE currency='EUR'")
        self.assertEqual(self.tabs(self.html(), "Currency"), "")

    def test_pending_is_a_toggle_link_and_every_state_is_in_the_query_string(self):
        html = self.html("month=2026-11&pending=0")           # pending items are shown unless switched off
        pending = self.tabs(html, "Pending")
        link = re.search(r'<a href="([^"]+)"[^>]*>⏳ Pending</a>', pending).group(1)
        self.assertEqual(query(link)["pending"], "1")
        on = self.tabs(self.html("month=2026-11"), "Pending")
        self.assertRegex(on, r'aria-current="page"[^>]*>⏳ Pending</a>')
        self.assertEqual(query(re.search(r'<a href="([^"]+)"', on).group(1))["pending"], "0")
        # Links keep every other filter, so a shared URL reproduces the page.
        shown = self.html("month=2026-10&view=Young&currency=USD&q=shop&pending=1")
        for href in re.findall(r'<a href="(/transactions\?[^"]+)"', self.tabs(shown, "Pending")):
            q = query(href)
            self.assertEqual((q["month"], q["view"], q["currency"], q["q"]), ("2026-10", "Young", "USD", "shop"))

    def test_search_is_a_compact_get_form_carrying_the_other_filters(self):
        html = self.html("month=2026-11&view=Young&currency=USD&q=shop")
        form = re.search(r'<form method="get" action="/transactions" class="tx-find" data-autofilter[^>]*>(.*?)</form>',
                         html, re.S).group(1)
        self.assertEqual(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', form),
                         [("period", "30d"), ("month", "2026-11"), ("from", ""), ("to", ""), ("view", "Young"),
                          ("currency", "USD"), ("pending", "1"), ("cat", ""), ("review", ""), ("min", ""), ("flow", ""), ("rec", "")])
        self.assertIn('<input type="search" name="q" value="shop"', form)

    def test_old_query_strings_still_work(self):
        html = self.html("month=2026-11&view=Nanami&currency=USD&cat=Uncategorized&q=&pending=0&review=")
        self.assertIn("Nanami Shop", html)
        self.assertNotIn("Young Shop", html)
        off_legend = self.html("month=2026-11&cat=Income")                        # a category that has no legend chip
        self.assertIn("Category: Income", off_legend)
        self.assertIn("✕ Clear", off_legend)


if __name__ == "__main__":
    unittest.main()


class SummaryFigures(Fixture, unittest.TestCase):
    """Income / Spending / Net in the summary card are toggles that list the rows each figure counts."""
    def setUp(self):
        super().setUp()
        self.account("Young bank", owner="Young")
        self.add("Young bank", tx("pay", "2026-11-03", "3000.00", "Payroll Inc"))
        self.add("Young bank", tx("shop", "2026-11-04", "-20.00", "Corner Shop"))
        self.add("Young bank", tx("big", "2026-11-05", "-700.00", "Furniture Co"))
        self.sync()

    def html(self, q):
        return render_transactions(self.db, q, token=TOKEN, allowed_views=VIEWS, today=date(2026, 11, 28))

    def links(self, html):
        return dict((label, href) for href, label in
                    re.findall(r'<a class="tx-sum-item[^"]*" href="([^"]+)"[^>]*>(💰 Income|💸 Spending|🟢 Net saved)', html))

    def test_each_figure_links_to_its_flow_and_lists_only_those_rows(self):
        links = self.links(self.html("month=2026-11"))
        self.assertEqual({k: query(v)["flow"] for k, v in links.items()},
                         {"💰 Income": "in", "💸 Spending": "out", "🟢 Net saved": "net"})
        income = self.html("month=2026-11&flow=in&currency=USD")
        self.assertIn("Payroll Inc", income)
        self.assertNotIn("Corner Shop", income)
        self.assertIn("Showing income (money in) only", income)
        spending = self.html("month=2026-11&flow=out&currency=USD&min=500")
        self.assertIn("Furniture Co", spending)
        self.assertNotIn("Corner Shop", spending)
        self.assertNotIn("Payroll Inc", spending)

    def test_active_figure_is_highlighted_and_a_second_click_clears(self):
        html = self.html("month=2026-11&flow=out&currency=USD")
        self.assertIn('class="tx-sum-item is-active"', html)
        self.assertNotIn("flow", query(self.links(html)["💸 Spending"]))
        self.assertEqual(query(self.links(html)["💰 Income"])["flow"], "in")

    def test_unknown_flow_is_rejected(self):
        from transactions_ui import RouteProblem
        with self.assertRaises(RouteProblem):
            self.html("month=2026-11&flow=sideways")


class CategoryMultiSelect(Fixture, unittest.TestCase):
    """Legend chips: a click adds or removes a category; data-solo (Option-click / double-click) = only that one."""
    def setUp(self):
        super().setUp()
        self.account("Young bank", owner="Young")
        self.add("Young bank", tx("a", "2026-11-03", "-10.00", "Corner Shop"))
        self.add("Young bank", tx("b", "2026-11-04", "-20.00", "Gas Station"))
        self.add("Young bank", tx("c", "2026-11-05", "-30.00", "Cafe Place"))
        self.sync()
        self.cat("Groceries", "Transport", "Dining")
        for name, cat in (("Corner Shop", "Groceries"), ("Gas Station", "Transport"), ("Cafe Place", "Dining")):
            self.post(self.row(name)["row_id"], action="category", category=cat)

    def html(self, q):
        return render_transactions(self.db, q, token=TOKEN, allowed_views=VIEWS, today=date(2026, 11, 28))

    def chips(self, html):
        return {m[3]: (query(m[1]), query(m[2]), "is-active" in m[0]) for m in re.findall(
            r'<a class="tx-leg ([^"]*)" href="([^"]+)" data-solo="([^"]+)"[^>]*>.*?</i>\S+ ([^<]+?) <span', html)}

    def test_click_adds_and_removes_categories(self):
        chips = self.chips(self.html("month=2026-11"))
        self.assertEqual(chips["Groceries"][0]["cat"], "Groceries")
        two = self.html("month=2026-11&currency=USD&cat=Groceries%0ATransport")
        self.assertIn("Corner Shop", two)
        self.assertIn("Gas Station", two)
        self.assertNotIn("Cafe Place", two)
        chips = self.chips(two)
        self.assertTrue(chips["Groceries"][2] and chips["Transport"][2] and not chips["Dining"][2])
        self.assertEqual(chips["Groceries"][0]["cat"], "Transport")                       # deselect one
        self.assertEqual(chips["Dining"][0]["cat"].splitlines(), ["Groceries", "Transport", "Dining"])

    def excepts(self, html):
        return {name: query(h.replace("&amp;", "&")) for name, h in
                ((n, v) for v, n in re.findall(r'data-except="([^"]+)"[^>]*>.*?</i>\S+ ([^<]+?) <span', html))}

    def test_option_click_link_is_every_category_but_that_one_and_again_clears(self):
        ex = self.excepts(self.html("month=2026-11"))
        self.assertEqual(sorted(ex), ["Dining", "Groceries", "Transport"])
        self.assertEqual(sorted(ex["Groceries"]["cat"].splitlines()), ["Dining", "Transport"])      # all but Groceries
        self.assertEqual(ex["Groceries"]["currency"], "USD")
        # Already showing exactly the other categories: the same chip's link clears the filter.
        again = self.excepts(self.html("month=2026-11&currency=USD&cat=Dining%0ATransport"))
        self.assertEqual(again["Groceries"]["cat"], "")
        self.assertEqual(sorted(again["Dining"]["cat"].splitlines()), ["Groceries", "Transport"])   # a different chip: switch to its complement
        # The page really lists everything except that category.
        html = self.html("month=2026-11&currency=USD&cat=Dining%0ATransport")
        self.assertIn("Cafe Place", html)
        self.assertIn("Gas Station", html)
        self.assertNotIn("Corner Shop", html)

    def test_the_tooltip_names_all_three_gestures(self):
        html = self.html("month=2026-11")
        self.assertIn("Click to add or remove · Double-click for only this one · Option-click for all but this one", html)
        self.assertNotIn("Option-click or double-click", html)

    def test_solo_link_is_only_that_category_and_again_clears(self):
        chips = self.chips(self.html("month=2026-11&currency=USD&cat=Groceries%0ATransport"))
        self.assertEqual(chips["Transport"][1]["cat"], "Transport")
        chips = self.chips(self.html("month=2026-11&currency=USD&cat=Transport"))
        self.assertEqual(chips["Transport"][1]["cat"], "")                                 # only one -> back to all
        self.assertEqual(chips["Transport"][0]["cat"], "")

    def test_hidden_inputs_carry_the_selection(self):
        html = self.html("month=2026-11&currency=USD&cat=Groceries%0ATransport")
        self.assertIn('name="cat" value="Groceries&#10;Transport"', html)
        crlf = self.html("month=2026-11&currency=USD&cat=Groceries%0D%0ATransport")    # what a form post sends
        self.assertNotIn("Cafe Place", crlf)
        self.assertIn("Gas Station", crlf)


class RecentMonths(Fixture, unittest.TestCase):
    """This month · last month · the one before as one-click tabs; a second click returns to the rolling periods."""
    def setUp(self):
        super().setUp()
        self.account("Young bank", owner="Young")
        self.add("Young bank", tx("a", "2026-11-03", "-10.00", "Corner Shop"))
        self.sync()

    def tabs(self, q):
        html = render_transactions(self.db, q, token=TOKEN, allowed_views=VIEWS, today=date(2026, 12, 4))
        nav = re.search(r'<nav class="owner-tabs tx-tabs tx-recent" aria-label="Recent months">(.*?)</nav>', html, re.S)
        return re.findall(r'<a href="([^"]+)"( aria-current="page")?[^>]*>([^<]+)</a>', nav.group(1))

    def test_three_latest_months_newest_first(self):
        tabs = self.tabs("")
        self.assertEqual([t[2] for t in tabs], ["Dec", "Nov", "Oct"])
        self.assertEqual([(query(t[0])["from"], query(t[0])["to"]) for t in tabs],
                         [("2026-12", "2026-12"), ("2026-11", "2026-11"), ("2026-10", "2026-10")])
        self.assertFalse(any(t[1] for t in tabs))

    def test_active_month_is_lit_and_clicks_back_to_the_period(self):
        tabs = self.tabs("from=2026-11&to=2026-11")
        self.assertEqual([bool(t[1]) for t in tabs], [False, True, False])
        self.assertNotIn("from", query(tabs[1][0]))
