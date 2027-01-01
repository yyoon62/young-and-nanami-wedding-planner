"""Subscriptions tab: names (known services, yours), notes, subscription vs other, likely cancelled, the POST. Fictional."""
from datetime import date, timedelta
import re
import unittest
from urllib.parse import urlsplit

import subscriptions_ui as ui
from tx_fixture import Fixture, put_row, source_of

TODAY = date(2026, 11, 28)
VIEWS = {"Household", "Young", "Nanami"}
TOKEN = "t" * 32


class Base(Fixture):
    def setUp(self):
        super().setUp()
        self.card = self.account("Fictional Card", kind="Credit Card", owner="Joint")
        self.src = source_of(self.db, self.card)
        self.nanami = self.account("Nanami Card", kind="Credit Card", owner="Nanami")

    def put(self, days, amount, description, account=None):
        account = account or self.card
        for day in days:
            put_row(self.db, account, source_of(self.db, account), "USD", day, amount, description)

    def html(self, query=""):
        with self.db:
            return ui.render(self.db, query, token=TOKEN, allowed_views=VIEWS, today=TODAY)

    def post(self, **data):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return ui.post(self.db, {"view": "Household", "action": "save", **data}, allowed_views=VIEWS)

    def card_html(self, html, name):
        """The table row (and its open drawer row, if any) of one subscription."""
        rows = re.findall(r'<tr class="acct-row[^"]*" id="sub-\d+">.*?</tr>(?:<tr class="tx-drawer-row.*?</form></div></td></tr>)?', html, re.S)
        return next(r for r in rows if f">{name}</a>" in r)

    def row_of(self, description):
        return self.db.execute("SELECT max(row_id) FROM account_transactions WHERE description=?", (description,)).fetchone()[0]


class Page(Base, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.put(("2026-08-14", "2026-09-14", "2026-10-14", "2026-11-14"), "-15.49", "NETFLIX.COM")
        self.put(("2026-09-02", "2026-10-02", "2026-11-02"), "-12.00", "ZQX DIGITAL SVCS")       # unknown merchant
        self.put(("2026-09-01", "2026-10-01", "2026-11-01"), "-2400.00", "MAPLE PROPERTY MGMT")  # rent: not a sub
        self.put(("2026-03-20", "2026-04-20", "2026-05-20", "2026-06-20"), "-10.99", "SPOTIFY USA")   # stopped in June
        self.put(("2025-12-05", "2026-01-05", "2026-02-05"), "-9.99", "HULU")                    # stopped > 6 months ago
        self.put(("2026-09-09", "2026-10-09", "2026-11-09"), "-6.99", "DISNEY PLUS", account=self.nanami)

    def test_known_services_are_named_and_unknown_ones_ask_for_a_name(self):
        html = self.html()
        self.assertIn(">Netflix</a>", html)
        unknown = self.card_html(html, "Zqx Digital Svcs")
        self.assertIn("name it?", unknown)
        self.assertNotIn("name it?", self.card_html(html, "Netflix"))

    def test_tiles_count_active_subscriptions_only(self):
        tiles = self.html().split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0]
        self.assertIn("<strong>2</strong>", tiles)                       # Netflix and Disney+ (known services)
        self.assertIn("$22.48", tiles)                                    # 15.49 + 6.99 a month
        self.assertIn("$269.76", tiles)                                   # x 12
        self.assertIn("2 other recurring charges", tiles)                # rent and the unknown $12

    def test_rent_is_under_other_recurring_and_spotify_is_likely_cancelled(self):
        html = self.html()
        other = html.split("🧾 Other recurring charges (2)", 1)[1].split("🛑", 1)[0]
        self.assertIn("Maple Property Mgmt", other)
        self.assertIn("Zqx Digital Svcs", other)
        cancelled = html.split("🛑 Cancelled and likely cancelled (1)", 1)[1].split("</details>", 1)[0]
        self.assertIn("Spotify", cancelled)
        self.assertIn("last Jun 20", cancelled)
        self.assertNotIn("Hulu", html)                                   # stopped more than 6 months ago

    def test_the_list_is_grouped_by_category_with_emojis(self):
        html = self.html()
        self.assertIn('<table class="acct-table tx-table tx-compact sub-table">', html)
        streaming = html.split('scope="colgroup">🎬 Streaming', 1)[1].split('<tr class="sub-group">', 1)[0]
        self.assertIn("2 · $22.48/mo", streaming)
        self.assertIn("Netflix", streaming)
        self.assertIn("Disney+", streaming)
        self.assertIn("🍿", self.card_html(html, "Netflix"))                # its own emoji
        self.assertIn("🎬", self.card_html(html, "Disney+"))               # the category's emoji

    def test_category_chips_filter_the_list(self):
        self.assertIn('<a href="/subscriptions?cat=Streaming">🎬 Streaming', self.html())
        only = self.html("cat=Streaming")
        self.assertIn("Netflix", only)
        self.assertNotIn("Maple Property", only)
        self.assertIn('aria-current="page">🎬 Streaming', only)
        with self.assertRaises(ui.Problem):
            self.html("cat=Nonsense")

    def test_you_can_move_one_to_another_category_and_back_to_the_guess(self):
        row = self.row_of("NETFLIX.COM")
        location = self.post(row=str(row), name="", note="", kind="auto", group="Gaming")
        html = self.html(urlsplit(location).query)
        self.assertIn("🎮 Gaming <span", html)
        self.assertIn('<option value="Gaming" selected>', html)
        self.post(row=str(row), name="", note="", kind="auto", group="")
        self.assertNotIn("🎮 Gaming <span", self.html())
        self.assertEqual(self.db.execute("SELECT count(*) FROM subscription_labels").fetchone(), (0,))
        self.assertIn("error=group", self.post(row=str(row), name="", note="", kind="auto", group="Nope"))

    def test_clicking_a_subscription_shows_when_each_charge_happened(self):
        row = self.row_of("NETFLIX.COM")
        html = self.html(f"open={row}")
        card = self.card_html(html, "Netflix")
        self.assertIn("Paying for 3 months", card)                       # Aug 14 to Nov 28
        self.assertIn("since Aug 2026", card)
        self.assertIn("4 regular charges · ≈ $61.96 paid in total", card)
        self.assertLess(card.index("Nov 14, 2026"), card.index("Aug 14, 2026"))      # newest first
        self.assertIn("31 days after the one before", card)
        self.assertIn("first charge we have", card)
        self.assertNotIn("Paying for", self.card_html(self.html(), "Netflix"))    # only when opened
        self.assertIn(f'href="/subscriptions?open={row}#sub-{row}"', self.card_html(self.html(), "Netflix"))

    def test_a_charge_twice_at_the_same_price_is_flagged_as_a_possible_double(self):
        self.put(("2026-11-16",), "-15.49", "NETFLIX.COM")             # two days after the regular one
        html = self.html()
        self.assertIn("⚠️ double charge?", self.card_html(html, "Netflix"))
        self.assertIn("Charged twice at $15.49: Nov 14 and Nov 16", html)
        anchor = re.search(r"open=(\d+)", self.card_html(html, "Netflix")).group(1)
        history = self.card_html(self.html(f"open={anchor}"), "Netflix")
        self.assertIn("⚠️ possible double charge", history)
        self.assertIn("other charge", history)                         # the extra one is not on the schedule
        self.assertNotIn("double charge?", self.card_html(html, "Disney+"))

    def test_marking_one_cancelled_takes_it_out_of_the_totals_at_once(self):
        row = self.row_of("NETFLIX.COM")
        self.post(row=str(row), name="", note="", kind="auto", cancelled_on="2026-11-20")
        html = self.html()
        self.assertIn("<strong>1</strong>", html.split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0])
        self.assertIn("$6.99", html.split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0])
        fold = html.split("🛑 Cancelled and likely cancelled (2)", 1)[1]
        self.assertIn("🛑 cancelled Nov 20", fold)
        self.assertNotIn("⚠️ still charged", html)                      # its last charge, Nov 14, was before that
        self.assertIn('<input type="date" name="cancelled_on" value="2026-11-20"', self.html(f"open={row}"))
        self.post(row=str(row), name="", note="", kind="auto", cancelled_on="")      # changed your mind
        tiles = self.html().split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0]
        self.assertIn("<strong>2</strong>", tiles)
        self.assertEqual(self.db.execute("SELECT count(*) FROM subscription_labels").fetchone(), (0,))

    def test_a_charge_after_the_cancel_date_is_flagged(self):
        row = self.row_of("NETFLIX.COM")
        self.post(row=str(row), name="", note="", kind="auto", cancelled_on="2026-10-01")
        html = self.html()
        self.assertIn("⚠️ still charged", html)
        self.assertIn("Charged again on Nov 14", html)
        self.assertIn("error=cancelled", self.post(row=str(row), name="", note="", kind="auto", cancelled_on="soon"))

    def test_a_vpn_is_named_and_filed_under_security(self):
        self.put(("2025-11-05", "2026-11-05"), "-59.00", "NORDVPN.COM")
        html = self.html()
        self.assertIn('scope="colgroup">🔒 Security &amp; VPN', html)
        self.assertIn(">NordVPN</a>", html)

    def chart(self, query=""):
        return self.html(query).split('<section class="sub-chart"', 1)[1].split("</section>", 1)[0]

    # Fixture on 2026-11-28: Netflix $15.49 (Aug-Nov, active), Disney+ $6.99 (Sep-Nov, active), Spotify $10.99 (Mar-Jun,
    # stopped), Hulu $9.99 (Dec-Feb, stopped); rent $2,400 and an unknown $12 are other recurring charges.

    def test_the_chart_is_the_monthly_cost_and_what_cancelling_cut(self):
        chart = self.chart()
        self.assertIn("<strong>$22.48 a month</strong> now", chart)                # Netflix + Disney+
        self.assertIn("cancelled or stopped since Dec 2025: ≈ <strong>$20.98</strong> a month less (≈ $251.76 a year)", chart)
        self.assertIn("Mar 2026: $20.98 a month", chart)                           # Hulu's last month + Spotify's first
        self.assertIn("Aug 2026: $15.49 a month", chart)
        self.assertIn("Nov 2026: $22.48 a month", chart)
        self.assertIn("Dec 2026 (projected): $22.48 a month", chart)
        self.assertIn('class="sub-today"', chart)
        self.assertIn(">Projected</text>", chart)
        self.assertIn("projected", chart.split("<table", 1)[1])

    def test_a_cancelled_subscription_drops_out_of_the_months_to_come(self):
        self.post(row=str(self.row_of("NETFLIX.COM")), name="", note="", kind="auto", cancelled_on="2026-11-20")
        chart = self.chart()
        self.assertIn("<strong>$6.99 a month</strong> now", chart)                  # only Disney+ is left
        self.assertIn("Nov 2026: $22.48 a month", chart)                            # it still cost you until the 20th
        self.assertIn("Dec 2026 (projected): $6.99 a month", chart)

    def test_the_charged_tab_shows_what_was_billed(self):
        chart = self.chart("mode=paid")
        self.assertIn('aria-current="page">Charged</a>', chart)
        self.assertIn("Nov 2026: $22.48 charged", chart)
        self.assertIn("Dec 2026 (projected): $22.48 charged", chart)
        self.assertIn("charged or due this month", chart)

    def test_the_forecast_can_be_switched_off_or_extended(self):
        off = self.chart("ahead=off")
        self.assertNotIn("(projected)", off)
        self.assertNotIn('class="sub-today"', off)
        self.assertIn("Nov 2027 (projected): $22.48 a month", self.chart("ahead=1y"))

    def test_the_range_back(self):
        short = self.chart("range=6m")
        self.assertIn("Jun 2026: $10.99 a month", short)                            # Spotify's last month
        self.assertNotIn("Dec 2025", short)
        self.assertIn('aria-current="page">6M</a>', short)

    def test_the_chart_is_stacked_by_category_with_a_legend(self):
        chart = self.chart("other=1")
        legend = chart.split('<ul class="stack-legend"', 1)[1].split("</ul>", 1)[0]
        for name in ("🎬 Streaming", "🎧 Music &amp; audio"):
            self.assertIn(name, legend)
        self.assertNotIn('<ul class="stack-legend"', self.chart("cat=Streaming"))         # one category: no legend box

    def test_other_recurring_charges_are_in_only_when_asked(self):
        plain = self.chart()
        self.assertIn("subscriptions only", plain)
        full = self.chart("other=1")
        self.assertNotIn("subscriptions only", full)
        self.assertIn("<strong>$2,434.48 a month</strong> now", full)               # + rent $2,400 and the unknown $12
        self.assertIn('aria-current="page" title="Also rent', full)

    def test_the_chart_follows_the_filters_and_keeps_its_colours(self):
        everything = self.chart("other=1")
        only = self.chart("other=1&cat=Streaming")
        self.assertIn("<strong>$22.48 a month</strong> now", only)                         # Netflix + Disney+ only
        streaming = re.findall(r'stack-band stack-c-(acct\d)', only)
        self.assertEqual(len(set(streaming)), 1)
        self.assertIn(f"stack-c-{streaming[0]}", everything)                              # the same slot as in the full chart
        self.assertNotEqual(streaming[0], "acct1")                                        # rent is the biggest, not streaming
        self.assertIn("<strong>$15.49 a month</strong> now", self.chart("view=Young"))   # no Disney+ (Nanami's card)

    def test_chart_settings_survive_clicks_elsewhere(self):
        html = self.html("range=6m&ahead=off&other=1&mode=paid")
        self.assertIn('href="/subscriptions?cat=Streaming&amp;range=6m&amp;ahead=off&amp;other=1&amp;mode=paid"', html)
        row = self.row_of("NETFLIX.COM")
        drawer = self.html(f"range=6m&ahead=off&other=1&mode=paid&open={row}")
        self.assertIn('<input type="hidden" name="mode" value="paid">', drawer)
        location = self.post(row=str(row), name="", note="", kind="auto", range="6m", ahead="off", other="1", mode="paid")
        self.assertIn("range=6m&ahead=off&other=1&mode=paid", location)
        for bad in ("range=5y", "ahead=forever", "mode=pie"):
            with self.assertRaises(ui.Problem):
                self.html(bad)

    def test_nothing_to_chart(self):
        self.assertIn("Nothing to chart for this selection yet.", self.chart("cat=Gaming"))

    def test_a_pair_at_another_price_at_the_same_merchant_is_not_a_double_of_this_one(self):
        self.put(("2026-11-05", "2026-11-08"), "-12.00", "NETFLIX.COM")   # two $12.00 buys, unlike Netflix's $15.49
        html = self.html()
        self.assertNotIn("double charge?", self.card_html(html, "Netflix"))

    def test_a_person_view_shows_their_accounts_and_joint_ones(self):
        self.assertNotIn("Disney+", self.html("view=Young"))
        self.assertIn("Disney+", self.html("view=Nanami"))
        self.assertIn("Netflix", self.html("view=Nanami"))               # joint card

    def test_name_note_and_kind_are_saved_and_shown(self):
        row = self.row_of("ZQX DIGITAL SVCS")
        location = self.post(row=str(row), name="Cloud backup", note="Young's laptop backup, 2 TB", kind="sub")
        self.assertEqual(location, f"/subscriptions?open={row}#sub-{row}")
        card = self.card_html(self.html(urlsplit(location).query), "Cloud backup")
        self.assertIn("Young&#x27;s laptop backup, 2 TB", card)
        self.assertIn('class="tx-drawer-row sub-drawer"', card)
        self.post(row=str(self.row_of("MAPLE PROPERTY MGMT")), name="", note="", kind="sub")
        self.assertIn("<strong>4</strong>", self.html())                 # the backup and rent moved to subscriptions
        self.post(row=str(self.row_of("NETFLIX.COM")), name="", note="", kind="other")
        self.assertIn("<strong>3</strong>", self.html())

    def test_a_label_survives_a_price_change(self):
        self.post(row=str(self.row_of("NETFLIX.COM")), name="Netflix family", note="", kind="auto")
        self.put(("2026-12-14",), "-17.99", "NETFLIX.COM")
        with self.db:
            html = ui.render(self.db, "", token=TOKEN, allowed_views=VIEWS, today=date(2026, 12, 20))
        card = self.card_html(html, "Netflix family")
        self.assertIn("▲", card)
        self.assertIn("Was $15.49", card)

    def test_bad_input_is_refused_without_saving(self):
        row = self.row_of("NETFLIX.COM")
        self.assertIn("error=name", self.post(row=str(row), name="x" * 41, note="", kind="auto"))
        self.assertIn("error=kind", self.post(row=str(row), name="", note="", kind="maybe"))
        self.assertIn("error=gone", self.post(row=str(self.row_of("HULU") + 999), name="", note="", kind="auto"))
        self.assertEqual(self.db.execute("SELECT count(*) FROM subscription_labels").fetchone(), (0,))
        with self.assertRaises(ui.Problem):
            self.post(row=str(row), view="Bob")
        with self.assertRaises(ui.Problem):
            self.html("view=Young&view=Nanami")
        with self.assertRaises(ui.Problem) as caught:
            ui.render(self.db, "view=Nanami", token=TOKEN, allowed_views={"Young"}, today=TODAY)
        self.assertEqual(caught.exception.status, 403)


class Credits(Base, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # The digital entertainment credit lands on Nanami's card, so it pays for the streaming charged there.
        self.put(("2026-08-14", "2026-09-14", "2026-10-14", "2026-11-14"), "-15.49", "NETFLIX.COM", account=self.nanami)
        self.put(("2026-09-09", "2026-10-09", "2026-11-09"), "-6.99", "DISNEY PLUS", account=self.nanami)
        self.put(("2026-09-21",), "-12.95", "WALMART+ MEMBER 09/26 BENTONVILLE AR")        # the text drifts every month
        self.put(("2026-10-21",), "-12.95", "Walmart+ Member 10/26 02737 8009666546 AR")
        self.put(("2026-11-21",), "-12.95", "WALMART+ MEMBER 11/26 WALMART.COM AR")
        self.put(("2026-09-08", "2026-10-08", "2026-11-08"), "-9.99", "UBER   *ONE MEMBERSHIP")
        self.put(("2026-08-22", "2026-09-22", "2026-10-22", "2026-11-22"), "25.00", "Card Digital Entertainment Credit",
                 account=self.nanami)
        self.put(("2026-09-22", "2026-10-22", "2026-11-22"), "12.95", "Card Walmart+ Credit")
        self.put(("2026-12-01",), "200.00", "Card Ring Credit")             # not a subscription credit

    def test_uber_one_is_recognised_from_its_statement_text(self):
        html = self.html()
        self.assertIn(">Uber One</a>", html)
        self.assertIn('scope="colgroup">📦 Shopping &amp; delivery', html)

    def test_the_credits_table_compares_each_credit_with_what_it_pays_for(self):
        fold = self.html().split("🎁 Credits back</summary>", 1)[1].split("</details>", 1)[0]
        self.assertNotIn("Ring", fold)
        digital = fold.split("Digital entertainment credit", 1)[1].split("</tr>", 1)[0]
        self.assertIn("$25.00", digital)                                   # the credit a month
        self.assertIn("Netflix, Disney+", digital)
        self.assertIn("$22.48", digital)                                   # what they cost a month
        self.assertIn("✅ covered · $2.52/mo of credit left over", digital)
        walmart = fold.split("Walmart+ credit", 1)[1].split("</tr>", 1)[0]
        self.assertIn("✅ covered", walmart)
        self.assertNotIn("left over", walmart)

    def test_tiles_and_list_show_the_credit(self):
        html = self.html()
        tiles = html.split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0]
        self.assertIn("$45.42", tiles)                                    # 15.49 + 6.99 + 12.95 + 9.99 a month
        self.assertIn("≈ $9.99 after credits", tiles)                     # only Uber One is left to pay
        self.assertIn("🎁 −$25.00/mo credit", html.split('scope="colgroup">🎬 Streaming', 1)[1].split("</th>", 1)[0])
        self.assertIn("🎁 −$12.95/mo credit", self.card_html(html, "Walmart+"))

    def test_a_credit_only_pays_for_charges_on_its_own_card(self):
        self.put(("2026-09-02", "2026-10-02", "2026-11-02"), "-10.99", "SPOTIFY USA")        # on the joint card
        fold = self.html().split("🎁 Credits back</summary>", 1)[1].split("</details>", 1)[0]
        digital = fold.split("Digital entertainment credit", 1)[1].split("</tr>", 1)[0]
        self.assertNotIn("Spotify", digital)
        self.assertIn("$22.48", digital)

    def test_a_credit_on_someone_elses_card_is_not_in_your_view(self):
        self.assertNotIn("Digital entertainment credit", self.html("view=Young"))
        self.assertIn("Digital entertainment credit", self.html("view=Nanami"))

    def test_an_occasional_refund_is_spread_over_the_year(self):
        self.put(("2026-09-20",), "12.00", "NETFLIX REFUND")
        fold = self.html().split("🎁 Credits back</summary>", 1)[1].split("</details>", 1)[0]
        self.assertIn("Netflix refund or credit", fold)
        self.assertIn("$1.00", fold.split("Netflix refund or credit", 1)[1].split("</tr>", 1)[0])    # 12 / 12 months


class Duplicates(Base, unittest.TestCase):
    def test_a_subscription_that_changed_its_statement_text_is_one_not_two(self):
        self.put(("2026-01-12", "2026-02-12", "2026-03-12", "2026-04-12"), "-17.99", "PAYPAL *NETFLIX")
        self.put(("2026-05-12", "2026-06-12", "2026-07-12", "2026-08-12", "2026-09-12", "2026-10-12", "2026-11-12"),
                 "-17.99", "NETFLIX.COM")
        html = self.html()
        self.assertEqual(html.count(">Netflix</a>"), 1)
        self.assertNotIn("Cancelled and likely cancelled", html)
        row = self.card_html(html, "Netflix")
        self.assertIn("next ~Dec 12", row)
        opened = self.html(f"open={self.row_of('NETFLIX.COM')}")
        self.assertIn("Paying for 10 months", self.card_html(opened, "Netflix"))      # Jan to Nov, both texts

    def test_a_bill_that_wobbles_by_cents_and_dipped_once_is_one_subscription(self):
        for day, amount in (("2026-01-26", "50.10"), ("2026-02-24", "50.10"), ("2026-03-26", "50.10"), ("2026-04-27", "50.11"),
                            ("2026-05-26", "50.11"), ("2026-06-24", "49.20"), ("2026-07-24", "50.11"), ("2026-08-24", "50.11"),
                            ("2026-09-22", "50.30"), ("2026-10-22", "50.30"), ("2026-11-23", "50.29")):
            self.put((day,), "-" + amount, "AT&T DES:AT&T ID:111 INDN:PAT DOE CO ID:222 PPD")
        html = self.html()
        self.assertEqual(html.count(">AT&amp;T</a>"), 1)
        self.assertNotIn("Cancelled and likely cancelled", html)
        self.assertIn("next ~Dec 23", self.card_html(html, "AT&amp;T"))
        anchor = re.search(r"open=(\d+)", self.card_html(html, "AT&amp;T")).group(1)
        self.assertIn("Paying for 10 months", self.card_html(self.html(f"open={anchor}"), "AT&amp;T"))      # Jan to Nov, both halves

    def test_the_same_service_on_two_cards_stays_two_subscriptions(self):
        self.put(("2026-09-04", "2026-10-04", "2026-11-04"), "-10.99", "SPOTIFY USA")
        self.put(("2026-09-14", "2026-10-14", "2026-11-14"), "-10.99", "SPOTIFY USA", account=self.nanami)
        self.assertEqual(self.html().count(">Spotify</a>"), 2)

    def test_a_price_rise_after_two_charges_is_still_one_subscription(self):
        self.put(("2026-09-13", "2026-10-12"), "-12.99", "Prime Video Channels")
        self.put(("2026-11-12", "2026-12-13"), "-14.99", "Prime Video Channels")
        self.assertIn("Prime Video Channels", self.html(""))                  # detected (as other recurring)
        # one odd higher charge is not a price rise
        self.put(("2026-09-09", "2026-10-09"), "-5.00", "LONE MERCHANT")
        self.put(("2026-11-09",), "-9.00", "LONE MERCHANT")
        self.assertNotIn("Lone Merchant", self.html(""))

    def test_still_paying_keeps_a_stopped_one_active_and_cancelling_wins(self):
        self.put(("2026-03-20", "2026-04-20", "2026-05-20", "2026-06-20"), "-10.99", "SPOTIFY USA")   # looks stopped
        self.assertIn("Cancelled and likely cancelled (1)", self.html())
        row = self.row_of("SPOTIFY USA")
        self.post(row=str(row), name="", note="", kind="auto", still_paying="1")
        html = self.html()
        self.assertNotIn("Cancelled and likely cancelled", html)
        self.assertIn("✅ kept · last Jun 20", self.card_html(html, "Spotify"))
        self.assertIn('name="still_paying" value="1" checked', self.html(f"open={row}"))
        tiles = html.split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0]
        self.assertIn("<strong>1</strong>", tiles)
        self.post(row=str(row), name="", note="", kind="auto", still_paying="1", cancelled_on="2026-11-01")
        self.assertEqual(self.db.execute("SELECT still_paying FROM subscription_labels").fetchone(), (0,))
        self.assertIn("Cancelled and likely cancelled (1)", self.html())


class Manual(Base, unittest.TestCase):
    def add(self, **fields):
        data = {"action": "add", "name": "NordVPN", "amount": "79.00", "cadence": "yearly", "last_date": "2026-11-05",
                "card": str(self.card), "group": "", "note": ""}
        data.update(fields)
        return self.post(**data)

    def test_a_yearly_subscription_added_by_hand_shows_up_with_its_costs(self):
        location = self.add()
        anchor = int(re.search(r"open=(\d+)", location).group(1))
        self.assertGreater(anchor, 10 ** 12)
        html = self.html(urlsplit(location).query)
        row = self.card_html(html, "NordVPN")
        self.assertIn("yearly", row)
        self.assertIn("$79.00", row)
        self.assertIn("$6.58", row)                                           # a twelfth a month
        self.assertIn("next ~Nov 5, 2027", row)
        self.assertIn("✋", row)
        self.assertIn("Added by hand", row)
        self.assertIn('scope="colgroup">🔒 Security &amp; VPN', html)           # a known service gets its category
        tiles = html.split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0]
        self.assertIn("<strong>1</strong>", tiles)
        self.assertIn("$79.00", tiles)                                        # a year

    def test_what_you_type_is_checked(self):
        for fields, code in (({"name": ""}, "addname"), ({"name": "x" * 41}, "addname"), ({"amount": "free"}, "addamount"),
                             ({"amount": "-5"}, "addamount"), ({"amount": "0"}, "addamount"), ({"cadence": "daily"}, "addcadence"),
                             ({"last_date": (date.today() + timedelta(days=7)).isoformat()}, "adddate"), ({"last_date": "soon"}, "adddate"),
                             ({"card": "9999"}, "addcard"), ({"card": "abc"}, "addcard"), ({"group": "Nope"}, "group")):
            self.assertIn(f"error={code}", self.add(**fields), fields)
        self.assertEqual(self.db.execute("SELECT count(*) FROM manual_subscriptions").fetchone(), (0,))
        self.assertIn("Give it a name", self.html("error=addname"))

    def test_a_card_outside_the_view_is_refused(self):
        self.assertIn("error=addcard", self.add(view="Young", card=str(self.nanami)))
        self.assertNotIn("error=", self.add(view="Nanami", card=str(self.nanami)))
        self.assertIn(">NordVPN</a>", self.html("view=Nanami"))
        self.assertNotIn(">NordVPN</a>", self.html("view=Young"))

    def test_the_form_lists_only_the_cards_of_the_view(self):
        form = self.html("view=Young").split('id="add"', 1)[1].split("</form>", 1)[0]
        self.assertIn("Fictional Card", form)
        self.assertNotIn("Nanami Card", form)

    def test_it_can_be_named_cancelled_and_removed(self):
        anchor = int(re.search(r"open=(\d+)", self.add()).group(1))
        self.post(row=str(anchor), name="NordVPN family", note="", kind="auto", cancelled_on="2026-11-20")
        html = self.html()
        self.assertIn("NordVPN family", html.split("Cancelled and likely cancelled", 1)[1])
        self.assertIn("<strong>0</strong>", html.split('<div class="stack-tiles">', 1)[1].split("</div></div>", 1)[0])
        self.assertIn("Remove this entry", self.html(f"open={anchor}"))
        self.post(row=str(anchor), action="delete")
        self.assertNotIn(">NordVPN family</a>", self.html())
        self.assertEqual(self.db.execute("SELECT count(*) FROM manual_subscriptions").fetchone(), (0,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM subscription_labels").fetchone(), (0,))

    def test_it_steps_aside_once_the_transactions_show_it(self):
        self.add(last_date="2026-11-05")
        self.assertEqual(self.html().count(">NordVPN</a>"), 1)
        self.put(("2025-11-05", "2026-11-05"), "-79.00", "NORDVPN.COM")             # two yearly charges: detected
        html = self.html()
        self.assertEqual(html.count(">NordVPN</a>"), 1)
        self.assertNotIn("✋", html)

    def test_the_chart_counts_it(self):
        self.add()
        chart = self.html().split('<section class="sub-chart"', 1)[1].split("</section>", 1)[0]
        self.assertIn("Dec 2026 (projected): $6.58 a month", chart)
        self.assertIn("Nov 2026: $6.58 a month", chart)


class Empty(Base, unittest.TestCase):
    def test_no_subscriptions_yet(self):
        self.put(("2026-11-02",), "-40.00", "BOOKSHOP")
        self.assertIn("No subscriptions found yet", self.html())


class Server(Base, unittest.TestCase):
    def test_the_tab_is_in_the_nav_and_a_post_needs_the_token(self):
        from l29_fixture import fetch, running
        self.put(("2026-09-14", "2026-10-14", "2026-11-14"), "-15.49", "NETFLIX.COM")
        row = self.row_of("NETFLIX.COM")
        with running(self.path) as srv:
            status, _h, body = fetch(srv, "/subscriptions")
            self.assertEqual(status, 200)
            self.assertIn('<a href="/subscriptions" aria-current="page">Subscriptions</a>', body)
            self.assertIn(">Netflix</a>", body)
            from contextlib import closing
            from http.client import HTTPConnection
            with closing(HTTPConnection("127.0.0.1", srv.server_port, timeout=5)) as conn:
                conn.request("POST", "/subscriptions", f"action=save&row={row}&name=X&note=&kind=auto",
                             {"Content-Type": "application/x-www-form-urlencoded"})
                self.assertEqual(conn.getresponse().status, 403)
            status, headers, _ = fetch(srv, "/subscriptions", dict(view="Household", action="save", row=str(row),
                                                                   name="Netflix (Nanami)", note="", kind="auto"))
            self.assertEqual(status, 303)
            self.assertIn(">Netflix (Nanami)</a>", fetch(srv, headers["Location"].split("#")[0])[2])


class ManualServer(Base, unittest.TestCase):
    def test_adding_by_hand_works_through_the_server_and_needs_the_token(self):
        from l29_fixture import fetch, running
        fields = dict(view="Household", action="add", name="NordVPN", amount="79.00", cadence="yearly",
                      last_date="2026-11-05", card=str(self.card), group="", note="")
        with running(self.path) as srv:
            self.assertIn("Add a subscription by hand", fetch(srv, "/subscriptions")[2])
            from contextlib import closing
            from http.client import HTTPConnection
            from urllib.parse import urlencode
            with closing(HTTPConnection("127.0.0.1", srv.server_port, timeout=5)) as conn:
                conn.request("POST", "/subscriptions", urlencode(fields), {"Content-Type": "application/x-www-form-urlencoded"})
                self.assertEqual(conn.getresponse().status, 403)                       # no page token
            status, headers, _ = fetch(srv, "/subscriptions", fields)
            self.assertEqual(status, 303)
            self.assertIn(">NordVPN</a>", fetch(srv, headers["Location"].split("#")[0])[2])


if __name__ == "__main__":
    unittest.main()
