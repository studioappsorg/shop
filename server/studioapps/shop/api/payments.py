"""/api/v1/settings/stripe and /paypal: taking payments (owners)."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import Field

from .. import audit, billing, paypal
from ..db import transaction
from ..deps import Db, MainDb, OwnerKey, OwnerReadKey, place_of
from ..errors import ProblemError
from ..schemas import Strict
from .settings import put_group

router = APIRouter(tags=["Payments"])

# ---------------------------------------------------------------------------
# Stripe (owners)


class KeyIn(Strict):
    secret_key: Annotated[str, Field(pattern=r"^(sk|rk)_(test|live)_\w+$")]


class StripeIn(Strict):
    webhook_secret: Annotated[str, Field(pattern=r"^whsec_\S+$")] | None = None


def shown(request: Request, conn: sqlite3.Connection) -> dict[str, Any]:
    from ..store import home_url

    s = billing.saved_settings(conn)
    return {
        "connected": bool(s.connected_id) if billing.platform_key() else bool(s.secret_key), "test_mode": "_test_" in (billing.platform_key() or s.secret_key), "business": s.business,
        "webhook_set": bool(s.webhook_secret or billing.platform_key()), "heard_at": s.heard_at,
        "version": billing.VERSION, "hosted": bool(billing.platform_key()), "can_charge": s.can_charge, "events": billing.HEARS,
        "webhook_url": f"{home_url(request.app.state.settings, place_of(request), own=False)}/stripe/webhook",
    }  # fmt: skip


@router.get("/settings/stripe", summary="Stripe settings (no keys)")
def read_stripe(request: Request, conn: Db, _: OwnerReadKey) -> dict[str, Any]:
    billing.refresh(conn)
    return shown(request, conn)


@router.post("/settings/stripe/connect", summary="Connect Stripe with a secret key")
def connect_stripe(body: KeyIn, request: Request, conn: Db, who: OwnerKey) -> dict[str, Any]:
    if billing.platform_key():
        raise ProblemError(409, "hosted", "Connect your Stripe account instead", "No keys are needed here.")
    made = billing.connect_key(conn, body.secret_key, shown(request, conn)["webhook_url"])
    with transaction(conn):
        put_group(conn, "stripe", made)
        audit.record(conn, who, "settings", "stripe", "connected")
    return shown(request, conn)


@router.patch("/settings/stripe", summary="Change Stripe settings")
def patch_stripe(body: StripeIn, request: Request, conn: Db, who: OwnerKey) -> dict[str, Any]:
    with transaction(conn):
        changes = {k: v for k, v in body.model_dump().items() if v is not None}
        put_group(conn, "stripe", billing.saved_settings(conn).model_copy(update=changes))
        audit.record(conn, who, "settings", "stripe", "changed")
    return shown(request, conn)


@router.post("/settings/stripe/onboard", summary="Hosted: connect the business's own Stripe account")
def onboard(request: Request, conn: Db, main: MainDb, who: OwnerKey) -> dict[str, Any]:
    if not billing.platform_key():
        raise ProblemError(409, "not-hosted", "Connect Stripe with a secret key here")
    where = place_of(request)
    url = billing.onboard(conn, main, where.account_id, f"{where.app_url}settings?tab=payments")
    with transaction(conn):
        audit.record(conn, who, "settings", "stripe", "connecting")
    return {"url": url}


# ---------------------------------------------------------------------------
# PayPal (owners)


class PayPalIn(Strict):
    client_id: Annotated[str, Field(min_length=20, max_length=200, pattern=r"^[\w-]+$")]
    secret: Annotated[str, Field(min_length=20, max_length=200, pattern=r"^[\w-]+$")]


def _paypal_hook(request: Request) -> str:
    from ..store import home_url

    return f"{home_url(request.app.state.settings, place_of(request), own=False)}/paypal/webhook"


def paypal_shown(conn: sqlite3.Connection) -> dict[str, Any]:
    s = paypal.paypal_settings(conn)
    return {
        "connected": paypal.ready(conn),
        "test_mode": not s.live,
        "client_id": s.client_id,
        "webhook_set": bool(s.webhook_id),
        "heard_at": s.heard_at,
    }


@router.get("/settings/paypal", summary="PayPal settings (no secret)")
def read_paypal(conn: Db, _: OwnerReadKey) -> dict[str, Any]:
    return paypal_shown(conn)


@router.post("/settings/paypal/connect", summary="Connect PayPal with a Client ID and Secret")
def connect_paypal(body: PayPalIn, request: Request, conn: Db, who: OwnerKey) -> dict[str, Any]:
    made = paypal.connect_account(body.client_id, body.secret, _paypal_hook(request))
    with transaction(conn):
        put_group(conn, "paypal", made)
        audit.record(conn, who, "settings", "paypal", "connected")
    return paypal_shown(conn)


@router.delete("/settings/paypal", summary="Stop taking PayPal")
def disconnect_paypal(request: Request, conn: Db, who: OwnerKey) -> dict[str, Any]:
    with transaction(conn):
        put_group(conn, "paypal", paypal.PayPalSettings())
        audit.record(conn, who, "settings", "paypal", "disconnected")
    return paypal_shown(conn)


@router.delete("/settings/stripe", summary="Stop taking cards")
def disconnect_stripe(request: Request, conn: Db, who: OwnerKey) -> dict[str, Any]:
    with transaction(conn):
        put_group(conn, "stripe", billing.StripeSettings())
        audit.record(conn, who, "settings", "stripe", "disconnected")
    return shown(request, conn)
