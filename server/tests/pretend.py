"""A pretend Stripe and PayPal, for tests."""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import time
from typing import Any
from urllib.parse import parse_qsl

import httpx
from fastapi.testclient import TestClient

from studioapps.shop import billing, paypal
from studioapps.shop.api.settings import put_group
from studioapps.shop.config import Settings
from studioapps.shop.db import transaction

from .conftest import account_db

WHSEC = "whsec_test"
HOOK = {
    "paypal-auth-algo": "SHA256withRSA", "paypal-cert-url": "https://api.paypal.com/cert", "paypal-transmission-id": "t",
    "paypal-transmission-sig": "good", "paypal-transmission-time": "2026-12-25T00:00:00Z",
}  # fmt: skip


class Stripe:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.refunds: list[dict[str, str]] = []
        self.n = itertools.count(1)
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        path = request.url.path.removeprefix("/v1")
        form = dict(parse_qsl(request.read().decode()))
        if path == "/checkout/sessions":
            id_ = f"cs_{next(self.n)}"
            total, i = 0, 0
            while f"line_items[{i}][quantity]" in form:
                total += int(form[f"line_items[{i}][quantity]"]) * int(
                    form[f"line_items[{i}][price_data][unit_amount]"]
                )
                i += 1
            self.sessions[id_] = {
                "id": id_, "status": "open", "payment_status": "unpaid", "payment_intent": None, "amount_total": total,
                "currency": form["line_items[0][price_data][currency]"], "metadata": {"order": form["metadata[order]"]},
                "form": form,
            }  # fmt: skip
            return httpx.Response(200, json={"id": id_, "url": f"https://checkout.stripe.com/c/{id_}"})
        if path.startswith("/checkout/sessions/"):
            return httpx.Response(200, json=self.sessions[path.rpartition("/")[2]])
        if path == "/refunds":
            self.refunds.append(form)
            return httpx.Response(200, json={"id": "re_1"})
        raise AssertionError(path)

    def pay(self, location: str) -> dict[str, Any]:
        """The buyer pays. Stripe's account of it."""
        s = self.sessions[location.rpartition("/")[2]]
        s |= {"status": "complete", "payment_status": "paid", "payment_intent": f"pi_{s['id']}"}
        return s


class PayPal:
    def __init__(self) -> None:
        self.orders: dict[str, dict[str, Any]] = {}
        self.refunds: list[Any] = []
        self.captures = 0
        self.n = itertools.count(1)
        self.refuse = ""
        self.outcome = "COMPLETED"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, raw = request.url.path, request.read().decode()
        if path == "/v1/oauth2/token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 32400})
        body = json.loads(raw) if raw else None
        if path == "/v1/notifications/verify-webhook-signature":
            ok = body["transmission_sig"] == "good" and body["webhook_id"] == "WHOOK"
            return httpx.Response(200, json={"verification_status": "SUCCESS" if ok else "FAILURE"})
        if path == "/v2/checkout/orders":
            id_ = f"PP{next(self.n)}"
            self.orders[id_] = {"id": id_, "status": "PAYER_ACTION_REQUIRED", "purchase_units": body["purchase_units"],
                                "back": body["payment_source"]["paypal"]["experience_context"]}  # fmt: skip
            return httpx.Response(200, json={"id": id_, "links": [{"rel": "payer-action", "href": f"https://www.sandbox.paypal.com/checkoutnow?token={id_}"}]})  # fmt: skip
        if path.endswith("/refund"):
            self.refunds.append(body)
            return httpx.Response(201, json={"id": "REF1"})
        order = self.orders[path.split("/")[4]]
        if path.endswith("/capture"):
            if self.refuse:
                return httpx.Response(422, json={"details": [{"issue": self.refuse, "description": "No."}]})
            self.captures += 1
            unit = order["purchase_units"][0]
            unit["payments"] = {
                "captures": [{"id": f"CAP{order['id']}", "status": self.outcome, "amount": unit["amount"]}]
            }
            order["status"] = "COMPLETED"
        return httpx.Response(200, json={k: v for k, v in order.items() if k != "back"})

    def agree(self, location: str) -> None:
        self.orders[location.rpartition("token=")[2]]["status"] = "APPROVED"


def connect(settings: Settings) -> None:
    """Both, as if the owner had connected them."""
    conn = account_db(settings)
    with transaction(conn):
        put_group(conn, "stripe", billing.StripeSettings(secret_key="sk_test_1", webhook_secret=WHSEC))
        put_group(conn, "paypal", paypal.PayPalSettings(client_id="A" * 40, secret="E" * 40, webhook_id="WHOOK"))
    conn.close()


def stripe_says(client: TestClient, kind: str, obj: dict[str, Any], id_: str = "evt_1", secret: str = WHSEC) -> int:
    body = json.dumps({"id": id_, "type": kind, "data": {"object": obj}}).encode()
    t = int(time.time())
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return client.post(
        "/store/stripe/webhook", content=body, headers={"stripe-signature": f"t={t},v1={sig}"}
    ).status_code


def paypal_says(client: TestClient, kind: str, resource: dict[str, Any], id_: str = "WH-1", sig: str = "good") -> int:
    body = json.dumps({"id": id_, "event_type": kind, "resource": resource})
    return client.post(
        "/store/paypal/webhook", content=body, headers={**HOOK, "paypal-transmission-sig": sig}
    ).status_code
