"""Built-in obvious-merchant defaults: precedence, whole-word matching, and BUILTIN-only categories."""
import unittest

from tx_categories import BUILTIN, clean_merchant, resolve
from tx_merchant_defaults import _RULES, default_category

ROW = dict(category="", category_manual=0, account_id=1, source="s", currency="USD", merchant="x",
           description="", payee="", amount="-12.00")
CANON = {c.casefold(): c for c in BUILTIN}


def row(merchant, **kw):
    return dict(ROW, merchant=merchant, description=merchant, **kw)


class MerchantDefaults(unittest.TestCase):
    def test_obvious_merchants_resolve_by_cleaned_key(self):
        for raw, want in (("POS DEBIT UBER EATS 8005928996 NY", "Dining"), ("UBER *TRIP HELP.UBER.COM", "Transport"),
                          ("TRADER JOE'S #123", "Groceries"), ("AMZN Mktp US*2K4", "Shopping"),
                          ("NETFLIX.COM", "Subscriptions"), ("COSTCO WHSE #0123", "Groceries")):
            self.assertEqual(resolve(row(raw), ({}, {}), {}, CANON), (want, "default"), raw)

    def test_whole_words_only_and_unknowns_fall_through(self):
        for raw in ("Targeted Ads LLC", "Spectrumx Labs", "Maple Cafe", ""):
            self.assertIsNone(default_category(clean_merchant(raw)), raw)
        self.assertEqual(resolve(row("Maple Cafe"), ({}, {}), {}, CANON), ("", "none"))

    def test_manual_rule_and_stamp_beat_the_default_and_default_beats_classifier(self):
        key = clean_merchant("NETFLIX.COM")
        rules = ({}, {(1, "s", "USD", key): "Entertainment"})
        self.assertEqual(resolve(row("NETFLIX.COM"), rules, {}, CANON), ("Entertainment", "rule"))
        self.assertEqual(resolve(row("NETFLIX.COM", category="Other", category_manual=1), ({}, {}), {}, CANON),
                         ("Other", "manual"))
        self.assertEqual(resolve(row("NETFLIX.COM", category="Other"), ({}, {}), {}, CANON), ("Other", "stamp"))
        self.assertEqual(resolve(row("NETFLIX.COM"), ({}, {}), {key: ("Shopping", "suggested", "")}, CANON),
                         ("Subscriptions", "default"))

    def test_amazon_services_are_subscriptions_but_plain_amazon_is_shopping(self):
        for raw, want in (("Amazon Prime*AB12", "Subscriptions"), ("AMAZON DOWNLOADS", "Subscriptions"),
                          ("AMAZON.COM*XY9", "Shopping"), ("AMZN Mktp US", "Shopping")):
            self.assertEqual(resolve(row(raw), ({}, {}), {}, CANON)[0], want, raw)

    def test_a_refund_credit_gets_the_same_category(self):
        self.assertEqual(resolve(row("AMAZON.COM", amount="25.00"), ({}, {}), {}, CANON), ("Shopping", "default"))

    def test_only_plain_builtin_categories_are_used(self):
        self.assertLessEqual({c for c, _ in _RULES}, set(BUILTIN))

    def test_a_one_off_charge_at_a_default_subscription_merchant_shows_as_shopping(self):
        from tx_recurring import one_off_category
        r = row("NETFLIX.COM")
        self.assertEqual(one_off_category(dict(r, recurring=None), "Subscriptions", "default", CANON), ("Shopping", True))
        self.assertEqual(one_off_category(dict(r, recurring=object()), "Subscriptions", "default", CANON),
                         ("Subscriptions", False))


if __name__ == "__main__":
    unittest.main()
