"""Verify a transfer receipt with DinarCheck and grant lifetime Pro once per receipt."""

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from app.pro import config

ADDIS = timezone(timedelta(hours=3))


class PaymentError(Exception):
    def __init__(self, en: str, am: str, status: int = 400):
        super().__init__(en)
        self.en, self.am, self.status = en, am, status


NOT_VERIFIED = (
    "We could not verify this payment. Contact support on Telegram with your transaction number.",
    "ክፍያውን ማረጋገጥ አልቻልንም። የግብይት ቁጥርዎን ይዘው በTelegram ያግኙን።",
)
TRY_LATER = ("Verification is unavailable. Try again later.", "ማረጋገጫው አሁን አይሰራም። ቆይተው ይሞክሩ።")


def fetch_receipt(provider: str, sms: str) -> dict:
    request = urllib.request.Request(
        config.DINARCHECK_URL,
        data=json.dumps({"provider": provider, "sms": sms, "params": {}}).encode(),
        headers={
            "Content-Type": "application/json",
            "X-API-Key": config.api_key(),
            "User-Agent": "Nebab/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 413, 422):
            raise PaymentError(
                "Receipt not found. Paste the whole SMS, unchanged.",
                "ደረሰኙ አልተገኘም። ሙሉውን SMS ሳይቀይሩ ይለጥፉ።",
            ) from exc
        raise PaymentError(*TRY_LATER, status=503) from exc
    except (OSError, ValueError) as exc:
        raise PaymentError(*TRY_LATER, status=503) from exc
    if not body.get("success") or not isinstance(body.get("data"), dict):
        raise PaymentError(*NOT_VERIFIED)
    return body["data"]


def _name(value) -> str:
    return " ".join(str(value or "").split()).casefold()


def _tail(value) -> str:
    """Last four digits; providers may mask the middle of an account number."""
    return re.sub(r"\D", "", str(value or ""))[-4:]


def check_receipt(data: dict, provider: str, account: dict, now: datetime | None = None) -> str:
    """Return the receipt ID if every check passes; missing fields always fail."""
    now = now or datetime.now(timezone.utc)
    try:
        amount = Decimal(str(data.get("amount")).replace(",", ""))
        paid_at = datetime.fromisoformat(str(data.get("payment_time")).replace("Z", "+00:00"))
        if paid_at.tzinfo is None:  # CBE is documented as UTC; Telebirr assumed local
            paid_at = paid_at.replace(tzinfo=timezone.utc if provider == "cbe" else ADDIS)
        age = now - paid_at
        ok = (
            str(data.get("status") or "").strip().lower() in config.ACCEPTED_STATUSES
            and data.get("currency") in (None, "ETB")
            and amount.is_finite()
            and amount >= config.PRO_PRICE_ETB
            and _name(data.get("receiver_name")) == _name(account["name"])
            and len(_tail(data.get("receiver_account"))) == 4
            and _tail(data.get("receiver_account")) == _tail(account["number"])
            and timedelta(hours=-1) <= age <= timedelta(hours=config.PAYMENT_MAX_AGE_HOURS)
        )
    except (InvalidOperation, ValueError):
        ok = False
    invoice_id = str(data.get("invoice_id") or "").strip().upper()
    if not ok or not invoice_id:
        raise PaymentError(*NOT_VERIFIED)
    return invoice_id


def _record_attempt(db, username: str) -> None:
    cursor = db.execute(
        "SELECT COUNT(*) AS total FROM pro_payment_attempts WHERE username = ? AND attempted_at > ?",
        (username, int(time.time()) - 3600),
    )
    total = cursor.fetchone()["total"]
    if total >= config.MAX_ATTEMPTS_PER_HOUR:
        raise PaymentError("Too many attempts. Try again in an hour.", "ብዙ ሙከራዎች። ከአንድ ሰዓት በኋላ ይሞክሩ።", 429)
    db.execute(
        "INSERT INTO pro_payment_attempts (username, attempted_at) VALUES (?, ?)",
        (username, int(time.time())),
    )
    db.commit()


def verify_and_grant(db, pro_service, username: str, provider: str, sms: str) -> None:
    account = config.payment_accounts().get(provider)
    if not account or not config.api_key():
        raise PaymentError(*TRY_LATER, status=503)
    if not sms or len(sms) > 1000:
        raise PaymentError("Paste your confirmation SMS (up to 1000 characters).", "የማረጋገጫ SMS ይለጥፉ (እስከ 1000 ፊደላት)።")
    _record_attempt(db, username)
    data = fetch_receipt(provider, sms)
    invoice_id = check_receipt(data, provider, account)
    try:
        cursor = db.execute(
            """INSERT INTO pro_payments (provider, invoice_id, username, amount)
               VALUES (?, ?, ?, ?) ON CONFLICT (provider, invoice_id) DO NOTHING""",
            (provider, invoice_id, username, str(data["amount"])),
        )
        if cursor.rowcount != 1:
            raise PaymentError("This receipt has already been used.", "ይህ ደረሰኝ ቀድሞ ጥቅም ላይ ውሏል።", 409)
        pro_service.grant_pro(username, granted_by=f"dinarcheck:{provider}")  # commits both rows
    except Exception:
        db.rollback()
        raise
