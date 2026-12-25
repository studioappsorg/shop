"""Card payments, through Stripe. (PayPal is in paypal.py.)

Stripe takes the money: Shop sends people to its Checkout and never sees a card. What Stripe then
reports (its webhook) is what makes an order paid; coming back to the thank-you page proves nothing.
In case the report never arrives, Stripe is also asked about payments that were started and not
finished.

Reports can arrive twice, late or in the wrong order. Each is handled once (by its id), and an order
can only be paid once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sqlite3
import time
from typing import Annotated, Any

import httpx
from pydantic import Field

from . import orders, when
from .api.settings import get_group, put_group
from .config import Settings
from .db import connect, now, transaction
from .errors import ProblemError
from .orders import At
from .schemas import Strict
from .worker import JOBS, Job

log = logging.getLogger("shop.billing")

API = "https://api.stripe.com/v1"
VERSION = "2024-06-20"
HEARS = [
    "checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.async_payment_failed",
    "checkout.session.expired", "charge.refunded", "charge.dispute.created", "charge.dispute.closed",
]  # fmt: skip

# Tests replace this with a pretend Stripe.
transport: httpx.BaseTransport | None = None


class StripeSettings(Strict):
    secret_key: Annotated[str, Field(max_length=300, pattern=r"^((sk|rk)_(test|live)_\w+)?$")] = ""
    webhook_secret: Annotated[str, Field(max_length=200, pattern=r"^(whsec_\S+)?$")] = ""
    connected_id: str = ""
    """On the hosted service: the business's own Stripe account (Stripe Connect)."""
    can_charge: bool = False
    """On the hosted service: Stripe says it can take payments."""
    business: str = ""
    """The Stripe account's name, so an owner can see they've connected the right one."""
    heard_at: str = ""
    """When Stripe last reported something."""


def platform_key() -> str:
    """On the hosted service, where businesses connect their own Stripe accounts to the platform's
    (Stripe Connect) and paste no keys. Empty anywhere else."""
    return os.environ.get("SHOP_STRIPE_PLATFORM_KEY", "")


def saved_settings(conn: sqlite3.Connection) -> StripeSettings:
    result: StripeSettings = get_group(conn, "stripe", StripeSettings)
    return result


def stripe_settings(conn: sqlite3.Connection) -> StripeSettings:
    """What to call Stripe with."""
    s = saved_settings(conn)
    if platform_key():
        return s.model_copy(update={"secret_key": platform_key() if s.connected_id else "", "webhook_secret": ""})
    return s.model_copy(update={"connected_id": ""})


def ready(conn: sqlite3.Connection) -> bool:
    s = stripe_settings(conn)
    if platform_key():
        return bool(s.connected_id and s.can_charge)
    return bool(s.secret_key and s.webhook_secret)


def onboard(conn: sqlite3.Connection, main: sqlite3.Connection, account_id: str, back: str) -> str:
    """Hosted: where the business goes to connect (or finish connecting) its own Stripe account."""
    s = saved_settings(conn)
    platform = StripeSettings(secret_key=platform_key())
    try:
        connected = s.connected_id
        if not connected:
            connected = str(call(platform, "POST", "/accounts", {"type": "standard"}, f"account-{account_id}")["id"])
            with transaction(main):
                main.execute("INSERT OR REPLACE INTO stripe_accounts VALUES (?, ?)", (connected, account_id))
            with transaction(conn):
                _save(conn, s.model_copy(update={"connected_id": connected}))
        link = call(
            platform, "POST", "/account_links",
            {"account": connected, "type": "account_onboarding", "return_url": back, "refresh_url": back},
        )  # fmt: skip
    except StripeError as exc:
        raise ProblemError(502, "stripe", "Couldn't start connecting Stripe", str(exc)) from exc
    return str(link["url"])


def refresh(conn: sqlite3.Connection) -> None:
    """Hosted: ask Stripe whether the business's account can take payments yet."""
    s = saved_settings(conn)
    if not (platform_key() and s.connected_id):
        return
    try:
        who = call(StripeSettings(secret_key=platform_key()), "GET", f"/accounts/{s.connected_id}")
    except StripeError:
        return
    with transaction(conn):
        name = (who.get("business_profile") or {}).get("name") or s.business
        _save(conn, s.model_copy(update={"can_charge": bool(who.get("charges_enabled")), "business": str(name)}))


def _save(conn: sqlite3.Connection, s: StripeSettings) -> None:
    put_group(conn, "stripe", s)


class StripeError(Exception):
    pass


def _flat(params: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Stripe's forms: {"a": {"b": [1]}} → {"a[b][0]": "1"}."""
    out: dict[str, str] = {}
    for k, v in params.items():
        key = f"{prefix}[{k}]" if prefix else k
        if isinstance(v, dict):
            out |= _flat(v, key)
        elif isinstance(v, list):
            out |= _flat({str(i): x for i, x in enumerate(v)}, key)
        elif v is not None:
            out[key] = str(v).lower() if isinstance(v, bool) else str(v)
    return out


def call(
    s: StripeSettings, method: str, path: str, params: dict[str, Any] | None = None, once: str = ""
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {s.secret_key}", "Stripe-Version": VERSION}
    if s.connected_id:
        headers["Stripe-Account"] = s.connected_id
    if once:
        headers["Idempotency-Key"] = once
    data = _flat(params or {})
    try:
        with httpx.Client(transport=transport, timeout=20) as client:
            if method == "GET":
                r = client.get(f"{API}{path}", params=data, headers=headers)
            else:
                r = client.request(method, f"{API}{path}", data=data, headers=headers)
        body: dict[str, Any] = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise StripeError("Couldn't reach Stripe. Try again in a moment.") from exc
    if r.status_code >= 400:
        said = (body.get("error") or {}).get("message") or f"error {r.status_code}"
        raise StripeError(f"Stripe said: {said}")
    return body


# ---------------------------------------------------------------------------
# Paying


def start(conn: sqlite3.Connection, order: sqlite3.Row, url: str, account_id: str) -> str:
    """Open a Checkout for an order. Returns where to send the buyer."""
    s = stripe_settings(conn)
    if not ready(conn):
        raise ProblemError(503, "no-stripe", "Card payments aren't set up yet")
    currency = order["currency"].lower()
    items = orders.items_of(conn, order["id"])
    if order["discount"]:  # the total's what counts: Stripe shows it as one line
        lines = [{"quantity": 1, "price_data": {"currency": currency, "unit_amount": order["total"],
                  "product_data": {"name": ", ".join(i["name"] for i in items)[:250]}}}]  # fmt: skip
    else:
        lines = [
            {"quantity": i["quantity"], "price_data": {"currency": currency, "unit_amount": i["price"], "product_data": {"name": i["name"]}}}
            for i in items if i["price"]
        ]  # fmt: skip
    meta = {"order": order["id"], "account": account_id}
    params: dict[str, Any] = {
        "mode": "payment", "line_items": lines, "metadata": meta, "payment_intent_data": {"metadata": meta},
        "customer_email": order["email"], "client_reference_id": order["id"],
        "success_url": f"{url}/thanks/{order['id']}", "cancel_url": f"{url}/checkout/{order['cart_id']}/pay",
        "expires_at": int(time.time()) + 12 * 3600,
    }  # fmt: skip
    try:
        made = call(s, "POST", "/checkout/sessions", params, f"start-{order['id']}")
    except StripeError as exc:
        log.warning("Couldn't start a checkout: %s", exc)
        raise ProblemError(502, "stripe", "The payment page couldn't be opened", "Try again in a moment.") from exc
    with transaction(conn):
        conn.execute("UPDATE orders SET provider_ref = ? WHERE id = ?", (str(made["id"]), order["id"]))
    return str(made["url"])


def _settle(at: At, session: dict[str, Any]) -> None:
    """Call inside a transaction, with Stripe's own account of a Checkout."""
    order_id = str((session.get("metadata") or {}).get("order", ""))
    order = at.conn.execute("SELECT * FROM orders WHERE id = ? AND provider = 'stripe'", (order_id,)).fetchone()
    if order is None or (order["provider_ref"] and order["provider_ref"] != session.get("id")):
        return  # something else in this Stripe account
    if session.get("payment_status") not in ("paid", "no_payment_required"):
        if session.get("status") == "complete":  # a bank transfer, say, that takes days
            at.conn.execute("UPDATE orders SET status = 'pending' WHERE id = ? AND status = 'started'", (order_id,))
        elif session.get("status") == "expired":
            at.conn.execute("UPDATE orders SET status = 'failed' WHERE id = ? AND status = 'started'", (order_id,))
        return
    orders.paid(at, order_id, str(session.get("payment_intent") or ""), int(session.get("amount_total") or 0),
                str(session.get("currency") or ""))  # fmt: skip


def finish(at: At, order: sqlite3.Row) -> None:
    """They're back, and Stripe hasn't said yet: ask it."""
    if not order["provider_ref"]:
        return
    session = call(stripe_settings(at.conn), "GET", f"/checkout/sessions/{order['provider_ref']}")
    with transaction(at.conn):
        _settle(at, session)


# ---------------------------------------------------------------------------
# What Stripe reports


def check_signature(payload: bytes, header: str, secret: str, tolerance: int = 300) -> bool:
    parts = [p.split("=", 1) for p in header.split(",") if "=" in p]
    stamp = next((v for k, v in parts if k.strip() == "t"), "")
    if not secret or not stamp.isdigit() or abs(time.time() - int(stamp)) > tolerance:
        return False
    want = hmac.new(secret.encode(), f"{stamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(want.encode(), v.encode()) for k, v in parts if k.strip() == "v1")


def hear(at: At, event: dict[str, Any]) -> None:
    """Handle one report, once. Anything unexpected is raised, so Stripe tries again."""
    conn, kind, obj = at.conn, str(event["type"]), event["data"]["object"]
    with transaction(conn):
        fresh = conn.execute("INSERT OR IGNORE INTO heard VALUES (?, ?)", (event["id"], now())).rowcount
        _save(conn, saved_settings(conn).model_copy(update={"heard_at": now()}))
        if not fresh:
            return
        if kind in (
            "checkout.session.completed",
            "checkout.session.async_payment_succeeded",
            "checkout.session.expired",
        ):
            _settle(at, obj)
        elif kind == "checkout.session.async_payment_failed":
            conn.execute(
                "UPDATE orders SET status = 'failed' WHERE provider_ref = ? AND status = 'pending'", (obj.get("id"),)
            )
        elif kind in ("charge.refunded", "charge.dispute.created", "charge.dispute.closed"):
            order = conn.execute(
                "SELECT * FROM orders WHERE provider = 'stripe' AND payment = ? AND payment != ''",
                (obj.get("payment_intent"),),
            ).fetchone()
            if order is None:
                return
            if kind == "charge.refunded":
                orders.heard_refund(at, order, int(obj.get("amount_refunded") or 0))
            elif kind == "charge.dispute.created":
                orders.dispute(at, order)
            elif obj.get("status") == "won":
                orders.dispute_won(at, order)


def refund(conn: sqlite3.Connection, order: sqlite3.Row, amount: int, once: str) -> None:
    try:
        call(stripe_settings(conn), "POST", "/refunds", {"payment_intent": order["payment"], "amount": amount}, once)
    except StripeError as exc:
        raise ProblemError(502, "stripe", "The refund didn't go through", str(exc)) from exc


def parse(payload: bytes) -> dict[str, Any]:
    event: dict[str, Any] = json.loads(payload)
    return event


# ---------------------------------------------------------------------------
# In case a report never arrives


def check(at: At) -> int:
    """Ask Stripe about payments nobody has finished. How many are now paid."""
    if not ready(at.conn):
        return 0
    done = 0
    for order in at.conn.execute(
        "SELECT * FROM orders WHERE provider = 'stripe' AND provider_ref != '' AND ((status = 'started' AND created_at"
        " BETWEEN ? AND ?) OR (status = 'pending' AND created_at > ?)) ORDER BY created_at LIMIT 50",
        (when.utc_in(hours=-13), when.utc_in(minutes=-5), when.utc_in(days=-30)),
    ).fetchall():
        try:
            finish(at, order)
        except StripeError as exc:
            log.warning("Couldn't check a payment (will try again): %s", exc)
            continue
        done += orders.get(at.conn, order["id"])["paid_at"] is not None
    return done


def run(settings: Settings) -> None:
    from . import paypal
    from .store import home_url

    for where, account in when.each_account(settings):
        conn = connect(where.database_path)
        try:
            at = At(conn, account["name"] or "Shop", home_url(settings, where), where.app_url)
            check(at)
            paypal.check(at)
        except Exception:
            log.exception("Couldn't check payments for %s", where.account_id)
        finally:
            conn.close()


JOBS.append(Job("payments", 300, run))


# ---------------------------------------------------------------------------
# Connecting


def connect_key(conn: sqlite3.Connection, secret_key: str, hook_url: str) -> StripeSettings:
    """Check a secret key and have Stripe report to this address. The settings to save."""
    s = StripeSettings(**{**saved_settings(conn).model_dump(), "secret_key": secret_key, "connected_id": ""})
    try:
        who = call(s, "GET", "/account")
    except StripeError as exc:
        raise ProblemError(422, "stripe", "That key doesn't work", str(exc)) from exc
    name = ((who.get("business_profile") or {}).get("name") or (who.get("settings") or {}).get("dashboard", {}).get("display_name")
            or who.get("id") or "")  # fmt: skip
    secret = ""
    if hook_url.startswith("https://"):
        try:
            for old in call(s, "GET", "/webhook_endpoints", {"limit": 100}).get("data", []):
                if old.get("url") == hook_url:
                    call(s, "DELETE", f"/webhook_endpoints/{old['id']}")
            made = call(
                s, "POST", "/webhook_endpoints", {"url": hook_url, "enabled_events": HEARS, "api_version": VERSION}
            )  # fmt: skip
            secret = made["secret"]
        except StripeError as exc:
            log.warning("Couldn't set up Stripe's reports: %s", exc)  # the owner can do it by hand
    return s.model_copy(update={"webhook_secret": secret, "business": str(name), "heard_at": ""})
