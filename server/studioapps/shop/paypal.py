"""Paying through PayPal.

Someone buying is sent to PayPal, agrees to pay, and comes back; Shop then takes the payment
("captures" it) and the order is paid. If they never come back, PayPal's report that they agreed, or
a check every few minutes, does the same. Whichever is first: each order is paid once.

Nothing in the address they come back to, or in a report, is believed: PayPal is always asked.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from decimal import Decimal
from typing import Annotated, Any
from urllib.parse import quote

import httpx
from pydantic import Field

from . import orders, when
from .api.settings import get_group, put_group
from .db import now, transaction
from .errors import ProblemError
from .orders import At
from .schemas import Strict

log = logging.getLogger("shop.paypal")

LIVE, TEST = "https://api-m.paypal.com", "https://api-m.sandbox.paypal.com"
HEARS = [
    "CHECKOUT.ORDER.APPROVED", "PAYMENT.CAPTURE.COMPLETED", "PAYMENT.CAPTURE.DENIED", "PAYMENT.CAPTURE.DECLINED",
    "PAYMENT.CAPTURE.REFUNDED", "PAYMENT.CAPTURE.REVERSED", "CUSTOMER.DISPUTE.CREATED", "CUSTOMER.DISPUTE.RESOLVED",
]  # fmt: skip

CURRENCIES = frozenset(
    [
        "AUD",
        "CAD",
        "CHF",
        "CZK",
        "DKK",
        "EUR",
        "GBP",
        "HKD",
        "HUF",
        "ILS",
        "JPY",
        "MXN",
        "NOK",
        "NZD",
        "PHP",
        "PLN",
        "SEK",
        "SGD",
        "THB",
        "TWD",
        "USD",
    ]
)
WHOLE = frozenset({"HUF", "JPY", "TWD"})
"""PayPal takes these in whole units only."""

# Tests replace this with a pretend PayPal.
transport: httpx.BaseTransport | None = None


class PayPalSettings(Strict):
    client_id: Annotated[str, Field(max_length=200)] = ""
    secret: Annotated[str, Field(max_length=200)] = ""
    live: bool = False
    webhook_id: str = ""
    heard_at: str = ""
    """When PayPal last reported something."""

    @property
    def base(self) -> str:
        return LIVE if self.live else TEST


class PayPalError(Exception):
    def __init__(self, words: str, status: int = 0, issue: str = "") -> None:
        super().__init__(words)
        self.status = status
        self.issue = issue


def paypal_settings(conn: sqlite3.Connection) -> PayPalSettings:
    result: PayPalSettings = get_group(conn, "paypal", PayPalSettings)
    return result


def ready(conn: sqlite3.Connection) -> bool:
    s = paypal_settings(conn)
    return bool(s.client_id and s.secret)


def takes(conn: sqlite3.Connection, amount: int, currency: str) -> bool:
    """Can this be paid with PayPal?"""
    currency = currency.upper()
    if currency not in CURRENCIES or not ready(conn):
        return False
    return currency not in WHOLE or currency == "JPY" or amount % 100 == 0


# ---------------------------------------------------------------------------
# Money: here it's whole cents (whole yen), there it's "49.00"


def figure(amount: int, currency: str) -> str:
    if currency == "JPY":
        return str(amount)
    return str(amount // 100) if currency in WHOLE else f"{amount // 100}.{amount % 100:02d}"


def cents(money: dict[str, Any]) -> tuple[int, str]:
    currency = str(money["currency_code"]).upper()
    value = Decimal(str(money["value"]))
    return int(value if currency == "JPY" else value * 100), currency


# ---------------------------------------------------------------------------
# Calling PayPal

_tokens: dict[tuple[str, str, str], tuple[str, float]] = {}
_lock = threading.Lock()


def _token(client: httpx.Client, s: PayPalSettings) -> str:
    key = (s.base, s.client_id, s.secret)
    with _lock:
        known = _tokens.get(key)
    if known and known[1] > time.monotonic():
        return known[0]
    r = client.post(
        f"{s.base}/v1/oauth2/token", data={"grant_type": "client_credentials"}, auth=(s.client_id, s.secret)
    )
    if r.status_code in (400, 401):
        raise PayPalError("PayPal didn't accept the Client ID and Secret.", 401)
    if r.status_code >= 400:
        raise PayPalError("Couldn't reach PayPal. Try again in a moment.", r.status_code)
    body = r.json()
    token = str(body["access_token"])
    with _lock:
        _tokens[key] = (token, time.monotonic() + max(0, int(body.get("expires_in", 0)) - 60))
    return token


def call(s: PayPalSettings, method: str, path: str, body: Any = None, once: str = "") -> dict[str, Any]:
    """`body` is JSON, or text that already is. `once`: PayPal does this only once, however often it's asked."""
    headers = {"Content-Type": "application/json", "Prefer": "return=representation"}
    if once:
        headers["PayPal-Request-Id"] = once
    content = body if isinstance(body, str) else json.dumps(body) if body is not None else None
    try:
        with httpx.Client(transport=transport, timeout=30) as client:
            for attempt in (1, 2):
                headers["Authorization"] = f"Bearer {_token(client, s)}"
                r = client.request(method, f"{s.base}{path}", content=content, headers=headers)
                if r.status_code != 401 or attempt == 2:
                    break
                with _lock:  # it's run out early
                    _tokens.pop((s.base, s.client_id, s.secret), None)
        said: dict[str, Any] = r.json() if r.content else {}
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise PayPalError("Couldn't reach PayPal. Try again in a moment.") from exc
    if r.status_code >= 400:
        details = said.get("details") or [{}]
        issue = str(details[0].get("issue") or said.get("name") or "")
        words = details[0].get("description") or said.get("message") or f"error {r.status_code}"
        raise PayPalError(f"PayPal said: {words}", r.status_code, issue)
    return said


# ---------------------------------------------------------------------------
# Connecting


def connect_account(client_id: str, secret: str, hook_url: str) -> PayPalSettings:
    """Check the Client ID and Secret, and have PayPal report to this address. The settings to save."""
    for live in (True, False):
        s = PayPalSettings(client_id=client_id, secret=secret, live=live)
        try:
            with httpx.Client(transport=transport, timeout=30) as client:
                _token(client, s)
            break
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise ProblemError(502, "paypal", "Couldn't reach PayPal", "Try again in a moment.") from exc
        except PayPalError as exc:
            if exc.status != 401:
                raise ProblemError(502, "paypal", "Couldn't reach PayPal", "Try again in a moment.") from exc
    else:
        raise ProblemError(
            422, "paypal", "Those don't work", "Check that you copied all of the Client ID and all of the Secret."
        )
    if not hook_url.startswith("https://"):
        return s  # PayPal only reports to a secure address
    try:
        _forget_hook(s, hook_url)
        wanted = {"url": hook_url, "event_types": [{"name": name} for name in HEARS]}
        s = s.model_copy(update={"webhook_id": str(call(s, "POST", "/v1/notifications/webhooks", wanted)["id"])})
    except (PayPalError, KeyError) as exc:
        log.warning("Couldn't set up PayPal's reports: %s", exc)
    return s


def _forget_hook(s: PayPalSettings, hook_url: str) -> None:
    for old in call(s, "GET", "/v1/notifications/webhooks").get("webhooks", []):
        if old.get("url") == hook_url:
            call(s, "DELETE", f"/v1/notifications/webhooks/{quote(str(old['id']), safe='')}")


# ---------------------------------------------------------------------------
# Paying


def start(conn: sqlite3.Connection, order: sqlite3.Row, url: str) -> str:
    """Set out to PayPal. Returns where to send the buyer."""
    if not takes(conn, order["total"], order["currency"]):
        raise ProblemError(503, "no-paypal", "This can't be paid for with PayPal")
    s, currency = paypal_settings(conn), order["currency"].upper()
    names = ", ".join(i["name"] for i in orders.items_of(conn, order["id"]))
    unit = {
        "custom_id": order["id"],
        "description": names[:127],
        "amount": {"currency_code": currency, "value": figure(order["total"], currency)},
    }
    back = {
        "return_url": f"{url}/thanks/{order['id']}",
        "cancel_url": f"{url}/checkout/{order['cart_id']}/pay",
        "user_action": "PAY_NOW",
        "shipping_preference": "NO_SHIPPING",
    }
    try:
        made = call(
            s, "POST", "/v2/checkout/orders",
            {"intent": "CAPTURE", "purchase_units": [unit], "payment_source": {"paypal": {"experience_context": back}}},
            f"start-{order['id']}",
        )  # fmt: skip
        go = next(x["href"] for x in made["links"] if x["rel"] in ("payer-action", "approve"))
    except (PayPalError, KeyError, StopIteration) as exc:
        log.warning("Couldn't start a PayPal payment: %s", exc)
        raise ProblemError(502, "paypal", "PayPal couldn't be opened", "Try again in a moment.") from exc
    with transaction(conn):
        conn.execute("UPDATE orders SET provider_ref = ? WHERE id = ?", (str(made["id"]), order["id"]))
    return str(go)


def finish(at: At, order: sqlite3.Row) -> None:
    """They've been to PayPal: take the payment, if they agreed to it. Asking again does no harm."""
    if not order["provider_ref"] or order["paid_at"] or order["status"] not in ("started", "pending"):
        return
    s = paypal_settings(at.conn)
    path = f"/v2/checkout/orders/{quote(order['provider_ref'], safe='')}"
    theirs = call(s, "GET", path)
    if theirs.get("status") == "APPROVED":
        try:
            theirs = call(s, "POST", f"{path}/capture", {}, f"capture-{order['id']}")
        except PayPalError as exc:
            if exc.issue == "ORDER_ALREADY_CAPTURED":
                theirs = call(s, "GET", path)
            elif exc.status == 422:  # their card was refused, say: they can go back and choose another
                log.info("PayPal wouldn't take order %s: %s", order["id"], exc)
                return
            else:
                raise
    with transaction(at.conn):
        _settle(at, order["id"], theirs)


def _settle(at: At, order_id: str, theirs: dict[str, Any]) -> None:
    """Call inside a transaction, with PayPal's own answer about the order."""
    conn = at.conn
    order = orders.get(conn, order_id)
    unit = (theirs.get("purchase_units") or [{}])[0]
    captures = (unit.get("payments") or {}).get("captures") or []
    if order["paid_at"] or theirs.get("id") != order["provider_ref"] or not captures:
        return
    capture = captures[-1]
    state = capture.get("status")
    if state == "PENDING":
        conn.execute("UPDATE orders SET status = 'pending' WHERE id = ?", (order_id,))
    elif state in ("DECLINED", "FAILED"):
        conn.execute("UPDATE orders SET status = 'failed' WHERE id = ?", (order_id,))
    elif state == "COMPLETED":
        orders.paid(at, order_id, str(capture["id"]), *cents(capture["amount"]))
    else:  # refunded before it was ever noted, say
        log.warning("PayPal order %s is %s; left alone", order["provider_ref"], state)


def refund(conn: sqlite3.Connection, order: sqlite3.Row, amount: int, once: str) -> None:
    path = f"/v2/payments/captures/{quote(order['payment'], safe='')}/refund"
    currency = order["currency"].upper()
    try:
        call(paypal_settings(conn), "POST", path,
             {"amount": {"currency_code": currency, "value": figure(amount, currency)}}, once)  # fmt: skip
    except PayPalError as exc:
        if exc.issue != "CAPTURE_FULLY_REFUNDED":  # it's been done in PayPal already
            raise ProblemError(502, "paypal", "The refund didn't go through", str(exc)) from exc


# ---------------------------------------------------------------------------
# What PayPal reports

_HEADERS = {
    "auth_algo": "paypal-auth-algo",
    "cert_url": "paypal-cert-url",
    "transmission_id": "paypal-transmission-id",
    "transmission_sig": "paypal-transmission-sig",
    "transmission_time": "paypal-transmission-time",
}


def genuine(s: PayPalSettings, headers: Any, payload: bytes) -> dict[str, Any] | None:
    """The report, if PayPal says it's really from PayPal, and for us."""
    proof = {k: headers.get(h, "") for k, h in _HEADERS.items()}
    if not s.webhook_id or not all(proof.values()):
        return None
    try:
        text = payload.decode()
        event = json.loads(text)
    except ValueError:
        return None
    if not isinstance(event, dict):
        return None
    # The report goes back exactly as it came, or its signature wouldn't match.
    asked = json.dumps({**proof, "webhook_id": s.webhook_id})[:-1] + f', "webhook_event": {text}}}'
    said = call(s, "POST", "/v1/notifications/verify-webhook-signature", asked)
    return event if said.get("verification_status") == "SUCCESS" else None


def hear(at: At, event: dict[str, Any]) -> None:
    """Handle one report, once. Anything unexpected is raised, so PayPal tries again."""
    conn, kind, thing = at.conn, str(event.get("event_type")), event.get("resource") or {}
    seen = f"paypal:{event.get('id')}"
    with transaction(conn):
        put_group(conn, "paypal", paypal_settings(conn).model_copy(update={"heard_at": now()}))
        if conn.execute("SELECT 1 FROM heard WHERE id = ?", (seen,)).fetchone():
            return
    if kind.startswith("CHECKOUT.") or kind in (
        "PAYMENT.CAPTURE.COMPLETED",
        "PAYMENT.CAPTURE.DENIED",
        "PAYMENT.CAPTURE.DECLINED",
    ):
        related = (thing.get("supplementary_data") or {}).get("related_ids") or {}
        theirs = thing.get("id") if kind.startswith("CHECKOUT") else related.get("order_id")
        order = conn.execute(
            "SELECT * FROM orders WHERE provider = 'paypal' AND provider_ref != '' AND (provider_ref = ? OR id = ?)",
            (theirs or "", thing.get("custom_id") or ""),
        ).fetchone()
        if order is not None:
            finish(at, order)
    with transaction(conn):
        if not conn.execute("INSERT OR IGNORE INTO heard VALUES (?, ?)", (seen, now())).rowcount:
            return
        if kind == "PAYMENT.CAPTURE.REFUNDED":
            for order in _orders(conn, [_capture_of(thing)]):
                total = (thing.get("seller_payable_breakdown") or {}).get("total_refunded_amount") or thing.get(
                    "amount"
                )
                if total:
                    orders.heard_refund(at, order, cents(total)[0])
        elif kind == "PAYMENT.CAPTURE.REVERSED":
            for order in _orders(conn, [_capture_of(thing)]):
                orders.dispute(at, order)
        elif kind == "CUSTOMER.DISPUTE.CREATED":
            for order in _orders(conn, _captures_in(thing)):
                orders.dispute(at, order)
        elif kind == "CUSTOMER.DISPUTE.RESOLVED":
            outcome = (thing.get("dispute_outcome") or {}).get("outcome_code")
            if outcome in ("RESOLVED_SELLER_FAVOUR", "CANCELED_BY_BUYER"):
                for order in _orders(conn, _captures_in(thing)):
                    orders.dispute_won(at, order)


def _capture_of(thing: dict[str, Any]) -> str:
    """Which payment a refund is of: PayPal links "up" to it."""
    up = next((str(x.get("href", "")) for x in thing.get("links") or [] if x.get("rel") == "up"), "")
    return up.rpartition("/captures/")[2] if "/captures/" in up else str(thing.get("id") or "")


def _captures_in(dispute: dict[str, Any]) -> list[str]:
    return [str(t.get("seller_transaction_id") or "") for t in dispute.get("disputed_transactions") or []]


def _orders(conn: sqlite3.Connection, captures: list[str]) -> list[sqlite3.Row]:
    found = []
    for capture in captures:
        found += conn.execute(
            "SELECT * FROM orders WHERE provider = 'paypal' AND payment = ? AND payment != ''", (capture,)
        ).fetchall()
    return found


# ---------------------------------------------------------------------------
# In case they never came back, and PayPal's report never arrived


def check(at: At) -> int:
    """Ask PayPal about orders nobody's finished. How many are now paid."""
    if not ready(at.conn):
        return 0
    done = 0
    for order in at.conn.execute(
        "SELECT * FROM orders WHERE provider = 'paypal' AND provider_ref != '' AND ((status = 'started' AND created_at"
        " BETWEEN ? AND ?) OR (status = 'pending' AND created_at > ?)) ORDER BY created_at LIMIT 50",
        (when.utc_in(hours=-6), when.utc_in(minutes=-3), when.utc_in(days=-30)),
    ).fetchall():
        try:
            finish(at, order)
        except PayPalError as exc:
            if exc.status != 404:  # never agreed to, and PayPal's forgotten it
                log.warning("Couldn't check a PayPal payment (will try again): %s", exc)
            continue
        done += orders.get(at.conn, order["id"])["paid_at"] is not None
    return done
