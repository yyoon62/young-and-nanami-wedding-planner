"""The one collapsed "How these numbers work" box (L26 part 4).

Every explanatory sentence that used to sit above the list lives here (nothing dropped), grouped as short
bullets. The page shows at most two short notes plus this summary line.
"""
from html import escape

NOTES = ("💡 Income includes refunds. Net = income minus spending, not measured savings.",
         "🔁 Pending items, transfers and card payments are left out of the totals.")

_POINTS = (
    "💰 Income includes refunds. Net is income minus spending, not measured savings.",
    "🔁 Transfers between your own accounts, pending items and unmatched card payments are left out of the totals.",
    "⚠️ A card payment to confirm has no matching bank payment yet. Marking it Transfer clears it, but the bank "
    "payment still counts as spending until it is matched or marked Transfer too.",
    "📅 Dates are the bank's posted date (UTC). Where an account has no data for the whole period, the card says "
    "so and nothing is extrapolated.",
    "👥 Young and Nanami views include joint accounts and any row you assigned to them (↺ resets it).",
    "🏷️ A category you pick by hand beats a merchant rule, which beats automatic sorting. List filters never "
    "change the totals.",
)
SYNC_NOTE = "🔄 Sync refreshes all linked accounts and shares the balance sync quota."


def notes_html():
    return '<ul class="tx-notes">' + "".join(f"<li>{escape(n)}</li>" for n in NOTES) + "</ul>"


def info_box(coverage_items, *, can_sync=False, categories_html=""):
    """coverage_items: already-escaped <li> strings for the per-account coverage list."""
    body = "<ul>" + "".join(f"<li>{escape(t)}</li>" for t in _POINTS) + (
        f"<li>{escape(SYNC_NOTE)}</li>" if can_sync else "") + "</ul>" + categories_html
    body += ("<h4>Accounts and coverage</h4><ul>" + "".join(coverage_items) + "</ul>" if coverage_items
             else "<p>No included accounts in this view.</p>")
    return f'<details class="tx-info"><summary>ℹ️ How these numbers work</summary><div class="tx-info-body">{body}</div></details>'
