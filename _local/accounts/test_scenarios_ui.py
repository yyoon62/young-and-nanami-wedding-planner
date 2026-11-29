"""L33 Scenarios tab, server side: the real starting point, defaults, events, existing debt, the slider fragment and its
CSP, saved scenarios (token, uniqueness, inputs only) and the additive migration. Fictional data only."""
from contextlib import closing
from datetime import date
import json
import re
import sqlite3
import tempfile
from pathlib import Path
import unittest
from urllib.parse import urlencode

import scenarios
import scenarios_store
from l29_fixture import fetch, running, seed
from server import init_db


class Base(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="fictional-l33-", dir=Path(tempfile.gettempdir()).resolve()))
        self.path = Path(tmp) / "accounts.sqlite3"
        seed(self.path)
        self.srv = self.enterContext(running(self.path))

    def get(self, query):
        return fetch(self.srv, "/?" + query)

    def rows(self, sql):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql).fetchall()


class Page(Base):
    def test_tab_is_current_plain_link_and_carries_view_and_currency(self):
        status, _, body = self.get("chart=scenarios&view=Young&currency=USD")
        self.assertEqual(status, 200)
        self.assertRegex(body, r'<a href="/\?view=Young&amp;currency=USD&amp;chart=scenarios#net-worth" aria-current="page">Scenarios</a>')
        self.assertIn('id="scn"', body)

    def test_real_start_liquid_retire_and_debt_match_the_accounts_page(self):
        _, _, body = self.get("chart=scenarios")
        # fictional Household USD: checking 3,900 + savings 15,000 + 7,600 = 26,500 cash; no retirement; debts 25,520
        self.assertIn("today $26,500 cash &amp; savings + $0 retirement &amp; other − $25,520 existing debt", body)
        self.assertIn("Balances as of <time>2026-11-27</time>", body)
        _, _, history = self.get("")
        self.assertIn("USD 980.00", history)        # 26,500 - 25,520: the same net worth the Accounts page shows

    def test_investments_count_as_liquid_and_retirement_as_other(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            for nick, kind, bal in (("Fictional Brokerage", "Brokerage", "1000.00"), ("Fictional 401k", "401(k)", "2000.00")):
                db.execute("""INSERT INTO accounts (institution,nickname,kind,side,currency,balance,asof,owner,update_method)
                    VALUES ('Birch',?,?,'asset','USD',?,'2026-11-27','Joint','Fictional')""", (nick, kind, bal))
        _, _, body = self.get("chart=scenarios")
        self.assertIn("today $27,500 cash &amp; savings + $2,000 retirement &amp; other − $25,520 existing debt", body)

    def test_unclassified_assets_join_retirement_and_other(self):
        import scenarios_ui
        from projections import Balances
        with closing(sqlite3.connect(self.path)) as db:
            got = scenarios_ui.start(db, "Household", "USD", lambda kind: "Property" if kind == "Savings" else "Checking",
                                     date(2026, 11, 28))
        self.assertEqual((got["liquid"], got["retire"], got["debt"]), (3900.0, 22600.0, 25520.0))

    def test_first_visit_defaults_follow_the_decisions(self):
        _, _, body = self.get("chart=scenarios")
        for name, value in (("wed", 80000), ("price", 1200000), ("kids", 2), ("wedm", 12), ("buym", 24), ("childm", 36), ("gap", 30)):
            self.assertRegex(body, rf'<input type="range" name="{name}" min="[\d.]+" max="[\d.]+" step="[\d.]+" value="{value}">')
        self.assertIn("🧪", body)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM scenarios WHERE name != 'Fictional Plan A'"), [(0,)])  # not auto-saved

    def test_take_home_and_living_come_from_saved_projection_assumptions(self):
        _, _, body = self.get("chart=scenarios")
        self.assertIn("saved Projection assumptions", body)
        self.assertRegex(body, r'name="take" min="[\d.]+" max="[\d.]+" step="[\d.]+" value="5200"')
        self.assertRegex(body, r'name="live" min="[\d.]+" max="[\d.]+" step="[\d.]+" value="400"')     # 3,400 spending - 3,000 rent

    def test_events_sit_on_the_axis_with_their_cash_effect(self):
        _, _, body = self.get("chart=scenarios")
        for icon, word in (("💍", "Wedding"), ("🏠", "House"), ("👶", "Child 1"), ("👶", "Child 2")):
            self.assertRegex(body, rf'{icon}<title>{word}, [^<]*(−|-)\$')
        self.assertIn("cash (down payment + closing + furnishing)", body)
        self.assertEqual(body.count("👶<title>"), 2)

    def test_existing_debt_is_its_own_series_below_zero_and_in_net_worth(self):
        _, _, body = self.get("chart=scenarios&f=1&kids=0&price=400000&buym=120&wed=0")
        self.assertIn("stack-c-debt", body)
        self.assertIn("Existing debt", body)
        payload = re.search(r'data-chart="([^"]+)"', body).group(1).replace("&quot;", '"').replace("&amp;", "&")
        rows = json.loads(payload)["rows"]
        self.assertIn(["Existing debt", "-$25,520", "debt"], rows[0]["parts"])
        self.assertEqual(rows[0]["net"], "$980")             # starting net worth == Accounts page net worth

    def test_no_accounts_starts_from_zero_and_says_so(self):
        empty = self.path.parent / "empty.sqlite3"
        init_db(empty)
        with running(empty) as srv:
            status, _, body = fetch(srv, "/?chart=scenarios")
        self.assertEqual(status, 200)
        self.assertIn("No saved balances in this view: this scenario starts from zero.", body)

    def test_garbage_inputs_never_500(self):
        status, _, body = self.get("chart=scenarios&f=1&wed=abc&buym=99999&kids=9&years=7&scenario=zz&price=nan")
        self.assertEqual(status, 200)
        self.assertRegex(body, r'name="buym" min="[\d.]+" max="[\d.]+" step="1" value="120"')

    def test_url_carries_inputs_so_a_link_reproduces_the_view(self):
        _, _, a = self.get("chart=scenarios&f=1&price=900000&down=10&kids=1&years=20")
        self.assertRegex(a, r'name="price" min="[\d.]+" max="[\d.]+" step="[\d.]+" value="900000"')
        self.assertRegex(a, r'name="years" form="scn-form" value="20" checked')

    def test_lowest_cash_verdict_and_tiles_match_the_model(self):
        _, _, body = self.get("chart=scenarios&f=1&take=20000&live=9000&rent=3000&price=750000&wed=80000")
        self.assertIn("Housing a month", body)
        v = {**scenarios.DEFAULTS, "take": 20000, "live": 9000, "price": 750000, "liquid": 26500.0, "retire": 0.0}
        model = scenarios.compute(v, 120)
        self.assertIn(f"${round(model.housing_at_buy):,}", body)
        self.assertIn(f"${round(model.cash):,} cash to buy", body)


class IncomePresets(Base):
    def test_presets_are_plain_links_that_fill_the_income_change(self):
        _, _, body = self.get("chart=scenarios")
        for label in ("Job loss, 2 years", "Stay-at-home parent", "New job, lower pay", "New job, higher pay", "No income change"):
            self.assertIn(label, body)
        href = re.search(r'<a href="([^"]+)">🏡 Stay-at-home parent', body)[1].replace("&amp;", "&")
        status, _, page = fetch(self.srv, href)
        self.assertEqual(status, 200)
        self.assertRegex(page, r'name="jobdur" min="[\d.]+" max="[\d.]+" step="1" value="0"')
        self.assertIn('name="jobon" value="1" checked', page)
        self.assertIn("from then on", page)                    # the event marker says it lasts

    def test_a_raise_and_for_good_display_sensibly(self):
        _, _, page = self.get("chart=scenarios&f=1&jobon=1&joblost=-3000&jobdur=0&jobm=12")
        self.assertIn("+$3,000/mo from then on", page)
        self.assertIn("for good", page)


class Layout(Base):
    def test_second_child_is_a_front_control_and_sliders_sit_below_the_chart(self):
        _, _, body = self.get("chart=scenarios")
        children = body[body.index("<h3>👶 Children</h3>"):]
        self.assertIn('name="gap"', children[:children.index("</div></div>")])
        self.assertLess(body.index('id="scn-out"'), body.index("🎛️ Wedding, house and children"))
        self.assertIn('class="stack-fold scn-events-fold" open', body)          # collapsible, open by default

    def test_horizon_pills_sit_in_the_legend_row_and_events_get_dotted_lines(self):
        _, _, frag = self.get("chart=scenarios&fragment=1")
        self.assertRegex(frag, r'<div class="scn-legendrow"><ul class="stack-legend".*</ul><span class="scn-hzs"')
        self.assertEqual(frag.count('class="scn-evline"'), 4)               # wedding, house, two births


class Fragment(Base):
    def test_fragment_is_only_the_result_area_and_allows_same_origin_fetch(self):
        status, headers, body = self.get("chart=scenarios&fragment=1&f=1&wed=100000")
        self.assertEqual(status, 200)
        self.assertNotIn("<html", body)
        self.assertIn("stack-chart", body)
        self.assertNotIn('id="scn-form"', body)
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertNotIn("unsafe", headers["Content-Security-Policy"])

    def test_full_scenarios_page_allows_connect_but_other_tabs_do_not(self):
        _, headers, _ = self.get("chart=scenarios")
        self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        for query in ("", "chart=projection"):
            _, headers, _ = self.get(query)
            self.assertIn("connect-src 'none'", headers["Content-Security-Policy"])

    def test_fragment_for_unknown_currency_is_a_400(self):
        status, _, _ = self.get("chart=scenarios&fragment=1&currency=JPY")
        self.assertEqual(status, 400)


class Saving(Base):
    def token(self, **data):
        return fetch(self.srv, "/scenarios", {**data})

    def form(self, **over):
        base = {k: str(v) for k, v in scenarios.DEFAULTS.items()}
        return {"view": "Household", "currency": "USD", "years": "10", **base, **over}

    def test_save_as_stores_inputs_only_and_redirects_to_it(self):
        status, headers, _ = fetch(self.srv, "/scenarios", self.form(action="save_as", name="Plan B", wed="95000"))
        self.assertEqual(status, 303)
        (sid, name, raw), = self.rows("SELECT id, name, inputs FROM scenarios WHERE name='Plan B'")
        self.assertIn(f"scenario={sid}", headers["Location"])
        stored = json.loads(raw)
        self.assertEqual(stored["wed"], 95000)
        self.assertNotIn("liquid", stored)
        self.assertNotIn("retire", stored)
        self.assertNotIn("26500", raw)                     # no balance ever lands in the table
        _, _, body = self.get(f"chart=scenarios&scenario={sid}")
        self.assertRegex(body, r'name="wed" min="[\d.]+" max="[\d.]+" step="[\d.]+" value="95000"')
        self.assertIn('aria-current="page">Plan B</a>', body)
        self.assertIn('aria-label="Delete Plan B"', body)

    def test_save_as_new_is_the_only_save_and_every_saved_pill_has_its_own_x(self):
        _, _, none = self.get("chart=scenarios")
        self.assertNotIn("🗑️", none)
        self.assertNotIn("unsaved", none)
        fetch(self.srv, "/scenarios", self.form(action="save_as", name="Plan B"))
        sid = self.rows("SELECT id FROM scenarios WHERE name='Plan B'")[0][0]
        status, _, _ = fetch(self.srv, "/scenarios", self.form(action="save", scenario=str(sid), wed="120000"))
        self.assertEqual(status, 422)                                     # no overwrite action any more
        self.assertEqual(json.loads(self.rows(f"SELECT inputs FROM scenarios WHERE id={sid}")[0][0])["wed"], 80000)

    def test_names_are_unique_per_view_and_currency_and_errors_travel_as_codes(self):
        fetch(self.srv, "/scenarios", self.form(action="save_as", name="Plan B"))
        status, headers, _ = fetch(self.srv, "/scenarios", self.form(action="save_as", name="Plan B"))
        self.assertEqual(status, 303)
        self.assertIn("scn_error=dup", headers["Location"])
        status, headers, _ = fetch(self.srv, "/scenarios", self.form(action="save_as", name="   "))
        self.assertIn("scn_error=name", headers["Location"])
        status, _, _ = fetch(self.srv, "/scenarios", self.form(action="save_as", name="Plan B", view="Young"))
        self.assertEqual(status, 303)                      # same name, other view: fine
        _, _, page = self.get("chart=scenarios&scn_error=dup")
        self.assertIn("There is already a scenario with that name.", page)

    def test_rename_and_delete(self):
        fetch(self.srv, "/scenarios", self.form(action="save_as", name="Plan B"))
        sid = self.rows("SELECT id FROM scenarios WHERE name='Plan B'")[0][0]
        fetch(self.srv, "/scenarios", self.form(action="rename", scenario=str(sid), new_name="Plan C"))
        self.assertEqual(self.rows(f"SELECT name FROM scenarios WHERE id={sid}"), [("Plan C",)])
        fetch(self.srv, "/scenarios", self.form(action="save_as", name="Plan D"))
        other = self.rows("SELECT id FROM scenarios WHERE name = 'Plan D'")[0][0]
        status, headers, _ = fetch(self.srv, "/scenarios", self.form(action="delete", scenario=str(sid), keep=str(other)))
        self.assertEqual(status, 303)
        self.assertEqual(self.rows(f"SELECT COUNT(*) FROM scenarios WHERE id={sid}"), [(0,)])
        self.assertIn(f"scenario={other}", headers["Location"])             # the pill you were on stays selected

    def test_a_write_without_the_page_token_is_refused(self):
        from http.client import HTTPConnection
        body = urlencode(self.form(action="save_as", name="Sneaky"))
        with closing(HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)) as conn:
            conn.request("POST", "/scenarios", body, {"Content-Type": "application/x-www-form-urlencoded"})
            self.assertEqual(conn.getresponse().status, 403)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM scenarios WHERE name='Sneaky'"), [(0,)])

    def test_unknown_view_or_currency_is_refused_and_nothing_is_written(self):
        for over in ({"view": "Stranger"}, {"currency": "JPY"}):
            status, _, _ = fetch(self.srv, "/scenarios", self.form(action="save_as", name="X", **over))
            self.assertEqual(status, 422)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM scenarios WHERE name='X'"), [(0,)])


class Migration(unittest.TestCase):
    def test_install_twice_on_an_older_database_is_additive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.sqlite3"
            init_db(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("DROP TABLE scenarios")           # a database from before L33
            init_db(path)
            init_db(path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM scenarios").fetchone(), (0,))
                cols = [r[1] for r in db.execute("PRAGMA table_info(scenarios)")]
        self.assertEqual(cols, ["id", "view", "currency", "name", "inputs", "created_at", "updated_at"])

    def test_corrupt_saved_row_is_treated_as_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.sqlite3"
            init_db(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO scenarios (view,currency,name,inputs) VALUES ('Household','USD','Bad','not json')")
                self.assertIsNone(scenarios_store.load(db, 1, "Household", "USD"))


if __name__ == "__main__":
    unittest.main()
