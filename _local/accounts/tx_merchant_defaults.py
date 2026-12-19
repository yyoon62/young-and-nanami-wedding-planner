"""Built-in category defaults for obvious, unambiguous national merchants.

Matched against the cleaned merchant key (tx_categories.clean_merchant: lowercase, processor prefixes and
digit tokens removed), on whole words only. First match wins, so specific entries come before general ones
("uber eats" before "uber"). Deliberately short and conservative: a name that could mean two things
(apple, shell company, target as a verb) is left to the classifier or to the user. Only built-in category names
are used, and never Income or a transfer-like category, since those change totals.
"""
import re

_RULES = (
    ("Dining", ("uber eats", "ubereats", "doordash", "grubhub", "seamless", "starbucks", "dunkin", "chipotle",
                "mcdonald's", "mcdonalds", "shake shack", "sweetgreen", "chick-fil-a", "panera", "domino's",
                "dominos", "dig inn")),
    ("Transport", ("uber", "lyft", "mta", "e-zpass", "ezpass", "citi bike", "citibike", "amtrak")),
    ("Groceries", ("trader joe's", "trader joes", "whole foods", "wholefds", "costco", "stop & shop", "key food",
                   "fairway", "instacart", "aldi")),
    # Specific Amazon services come before the generic "amazon" (Shopping) below.
    ("Subscriptions", ("amazon prime", "amazon download", "amazon downloads", "prime video", "kindle unlimited",
                       "netflix", "spotify", "hulu", "disney plus", "disneyplus", "hbo max", "youtube premium",
                       "icloud", "dropbox", "audible")),
    ("Shopping", ("amazon", "amzn", "target", "walmart", "best buy", "home depot", "ikea", "uniqlo")),
    ("Utilities", ("con edison", "coned", "verizon", "t-mobile", "at&t", "xfinity", "spectrum")),
    ("Travel", ("airbnb", "delta air", "united airlines", "jetblue", "american airlines", "southwest airlines",
                "marriott", "hilton", "hyatt", "expedia")),
    ("Health", ("cvs", "walgreens", "duane reade", "one medical")),
    ("Entertainment", ("amc theatres", "regal cinemas", "ticketmaster", "stubhub")),
)


def _compile(words):
    return re.compile(r"(?<![\w])(?:" + "|".join(re.escape(w) for w in words) + r")(?![\w])")


_COMPILED = tuple((category, _compile(words)) for category, words in _RULES)


def default_category(key):
    """Built-in category for a cleaned merchant key, or None."""
    if not key:
        return None
    for category, pattern in _COMPILED:
        if pattern.search(key):
            return category
    return None
