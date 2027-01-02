"""Pro price and payment settings. Edit the constants; accounts and the key come from env."""

import os
from decimal import Decimal

PRO_PRICE_ETB = Decimal("500")  # PLACEHOLDER: set your lifetime price
PAYMENT_MAX_AGE_HOURS = 72
MAX_ATTEMPTS_PER_HOUR = 5
ACCEPTED_STATUSES = {"completed"}
SUPPORT_TELEGRAM = "worku404"
DINARCHECK_URL = "https://dinarcheck.com/api/v1/verify"


def api_key() -> str:
    return os.environ.get("DINARCHECK_API_KEY", "").strip()


def payment_accounts() -> dict:
    """Only accounts with both a number and a holder name are offered."""
    accounts = {}
    for slug, label, prefix in (
        ("telebirr", "Telebirr", "TELEBIRR"),
        ("cbe", "Commercial Bank of Ethiopia", "CBE"),
    ):
        number = os.environ.get(f"{prefix}_ACCOUNT", "").strip()
        name = os.environ.get(f"{prefix}_ACCOUNT_NAME", "").strip()
        if number and name:
            accounts[slug] = {"label": label, "number": number, "name": name}
    return accounts
