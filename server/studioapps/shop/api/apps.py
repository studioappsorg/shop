"""/api/v1/webhooks, /sites and /catalogue: other apps, and the websites that show the products."""

from __future__ import annotations

import json
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import Field

from .. import audit, eventlist, events, money, netguard, products
from ..db import now, transaction
from ..deps import Db, OwnerKey, OwnerReadKey, ReadKey, WriteKey, place_of
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict
from .settings import general

router = APIRouter(tags=["Other apps"])


def _check_address(url: str) -> None:
    try:
        netguard.check_literal(url)
    except netguard.BlockedAddress as exc:
        raise ProblemError(422, "private-address", "That's a private address", "Use one on the internet.") from exc


# ---------------------------------------------------------------------------
# Webhooks


class WebhookIn(Strict):
    app: Literal["", "ledger", "reports", "inbox", "members"] = ""
    """What's at the other end, which decides what it's told. Empty: anything else."""
    url: Annotated[str, Field(max_length=1000, pattern=r"^https?://\S+$")]
    events: Annotated[list[str], Field(min_length=1)] | None = None
    """For anything else: which events, or ["*"]."""
    answers: bool = False
    """`item.ordered` carries what the buyer told you."""


class WebhookPatch(Strict):
    active: bool | None = None
    answers: bool | None = None


def _hook(conn: sqlite3.Connection, webhook_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM webhooks WHERE id = ?", (webhook_id,)).fetchone()
    if row is None:
        raise not_found("Webhook", webhook_id)
    return row


def _view(conn: sqlite3.Connection, r: sqlite3.Row) -> dict[str, Any]:
    last = conn.execute(
        "SELECT event, status, last_error, created_at FROM outgoing WHERE webhook_id = ? AND (attempts > 0 OR status != 'waiting') ORDER BY id DESC",
        (r["id"],),
    ).fetchone()  # fmt: skip
    failed = conn.execute(
        "SELECT COUNT(*) FROM outgoing WHERE webhook_id = ? AND status = 'failed'", (r["id"],)
    ).fetchone()[0]
    return {"id": r["id"], "app": r["app"], "url": r["url"], "events": json.loads(r["events"]), "answers": bool(r["answers"]),
            "active": bool(r["active"]), "last": dict(last) if last else None, "failed": failed}  # fmt: skip


@router.get("/webhooks", summary="Webhooks, and the events there are")
def list_webhooks(conn: Db, _: OwnerReadKey) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM webhooks ORDER BY id").fetchall()
    return {"data": [_view(conn, r) for r in rows], "events": list(events.EVENTS)}


@router.post("/webhooks", status_code=201, summary="Add a webhook (its secret is shown once)")
def add_webhook(body: WebhookIn, conn: Db, who: OwnerKey) -> dict[str, Any]:
    wanted = eventlist.FOR_APP[body.app] if body.app else (body.events or ["*"])
    unknown = set(wanted) - {"*", *events.EVENTS}
    if unknown:
        raise ProblemError(422, "no-event", "There's no such event", ", ".join(sorted(unknown)))
    _check_address(body.url)
    if body.app and conn.execute("SELECT 1 FROM webhooks WHERE app = ?", (body.app,)).fetchone():
        raise ProblemError(409, "connected", "There's one for that app already", "Remove it first.")
    with transaction(conn):
        id_, secret = new_id("webhook"), events.new_secret()
        conn.execute(
            "INSERT INTO webhooks (id, app, url, events, answers, secret, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (id_, body.app, body.url, json.dumps(wanted), int(body.answers), secret, now()),
        )
        audit.record(conn, who, "webhook", id_, "created", {"url": body.url, "app": body.app, "answers": body.answers})
    return {**_view(conn, _hook(conn, id_)), "secret": secret}


@router.patch("/webhooks/{webhook_id}", summary="Switch a webhook off or on, or its answers")
def patch_webhook(webhook_id: str, body: WebhookPatch, conn: Db, who: OwnerKey) -> dict[str, Any]:
    with transaction(conn):
        _hook(conn, webhook_id)
        for field, value in body.model_dump(exclude_none=True).items():
            conn.execute(f"UPDATE webhooks SET {field} = ? WHERE id = ?", (int(value), webhook_id))
        audit.record(conn, who, "webhook", webhook_id, "changed", body.model_dump(exclude_none=True))
    return _view(conn, _hook(conn, webhook_id))


@router.delete("/webhooks/{webhook_id}", status_code=204, summary="Remove a webhook")
def remove_webhook(webhook_id: str, conn: Db, who: OwnerKey) -> Response:
    with transaction(conn):
        _hook(conn, webhook_id)
        conn.execute("DELETE FROM webhooks WHERE id = ?", (webhook_id,))
        audit.record(conn, who, "webhook", webhook_id, "removed")
    return Response(status_code=204)


@router.get("/messages", summary="What's been sent to other apps, newest first")
def list_messages(conn: Db, _: OwnerReadKey, failed: bool = False) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT o.id, o.event, o.status, o.attempts, o.last_error, o.next_attempt_at, o.created_at, w.app, COALESCE(w.url, s.origin) AS url,"
        " o.site_id FROM outgoing o LEFT JOIN webhooks w ON w.id = o.webhook_id LEFT JOIN sites s ON s.id = o.site_id"
        + (" WHERE o.status = 'failed'" if failed else "") + " ORDER BY o.id DESC LIMIT 200"
    )  # fmt: skip
    return {"data": [dict(r) for r in rows]}


@router.post("/messages/{message_id}/again", status_code=204, summary="Send a message again")
def again(message_id: str, conn: Db, _: OwnerKey) -> Response:
    """The same message, with the same id."""
    with transaction(conn):
        done = conn.execute(
            "UPDATE outgoing SET status = 'waiting', attempts = 0, last_error = '', next_attempt_at = ? WHERE id = ?",
            (now(), message_id),
        ).rowcount
    if not done:
        raise not_found("Message", message_id)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Websites


class Look(Strict):
    """A website's own design, for the shop's pages to be drawn in."""

    css: Annotated[str, Field(max_length=6_000_000)] = ""
    before: Annotated[str, Field(max_length=500_000)] = ""
    after: Annotated[str, Field(max_length=500_000)] = ""
    attrs: Annotated[str, Field(max_length=500, pattern=r'^[a-z0-9 ="_-]*$')] = ""
    icon: Annotated[str, Field(max_length=200_000)] = ""
    home: Annotated[str, Field(max_length=500, pattern=r"^(https?://\S+)?$")] = ""
    """The website's own page of products, for "All products" and "Keep looking"."""


class SiteIn(Strict):
    url: Annotated[str, Field(max_length=300)]
    name: Annotated[str, Field(max_length=200)] = ""
    look: Look | None = None
    """Leave out to keep the one it has."""
    hook_url: Annotated[str, Field(max_length=1000, pattern=r"^(https?://\S+)?$")] | None = None
    """Told when a product changes."""


def _site_view(r: sqlite3.Row) -> dict[str, Any]:
    return {"id": r["id"], "origin": r["origin"], "name": r["name"], "has_look": r["look"] != "{}", "hears": bool(r["hook_url"]),
            "updated_at": r["updated_at"]}  # fmt: skip


@router.get("/sites", summary="Websites that show this shop's products")
def list_sites(conn: Db, _: ReadKey) -> dict[str, Any]:
    return {"data": [_site_view(r) for r in conn.execute("SELECT * FROM sites ORDER BY origin").fetchall()]}


@router.put("/sites", summary="Connect a website, or bring it up to date")
def put_site(body: SiteIn, conn: Db, who: WriteKey) -> dict[str, Any]:
    """Pages calls this as it's connected and each time it publishes. The answer has the secret its
    messages are signed with."""
    from ..store import origin_of

    origin = origin_of(body.url)
    if not origin:
        raise ProblemError(422, "bad-address", "That isn't a web address", "It looks like https://example.com.")
    if body.hook_url:
        _check_address(body.hook_url)
    with transaction(conn):
        row = conn.execute("SELECT * FROM sites WHERE origin = ?", (origin,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO sites (id, origin, name, hook_secret, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (new_id("site"), origin, body.name, events.new_secret(), now(), now()),
            )
            audit.record(conn, who, "site", origin, "connected")
        if body.look is not None:
            conn.execute("UPDATE sites SET look = ? WHERE origin = ?", (body.look.model_dump_json(), origin))
        if body.hook_url is not None:
            conn.execute("UPDATE sites SET hook_url = ? WHERE origin = ?", (body.hook_url, origin))
        conn.execute("UPDATE sites SET name = ?, updated_at = ? WHERE origin = ?", (body.name, now(), origin))
    row = conn.execute("SELECT * FROM sites WHERE origin = ?", (origin,)).fetchone()
    return {**_site_view(row), "secret": row["hook_secret"]}


@router.delete("/sites/{site_id}", status_code=204, summary="Disconnect a website")
def delete_site(site_id: str, conn: Db, who: OwnerKey) -> Response:
    with transaction(conn):
        row = conn.execute("SELECT origin FROM sites WHERE id = ?", (site_id,)).fetchone()
        if row is None:
            raise not_found("Website", site_id)
        conn.execute("DELETE FROM sites WHERE id = ?", (site_id,))
        audit.record(conn, who, "site", row["origin"], "disconnected")
    return Response(status_code=204)


@router.get("/catalogue", summary="Everything on sale, as a website may show it")
def catalogue(request: Request, conn: Db, _: ReadKey, product: str = "") -> dict[str, Any]:
    from ..store import home_url

    base = home_url(request.app.state.settings, place_of(request))
    rows = products.on_sale(conn)
    if product:
        rows = [r for r in rows if product in (r["id"], r["slug"])]
    return {"data": [
        {**products.public(conn, r, base), "price_text": money.words(r["price"], general(conn).currency, code=False)} for r in rows], "currency": general(conn).currency, "store": base,
            "categories": products.categories(conn)}  # fmt: skip
