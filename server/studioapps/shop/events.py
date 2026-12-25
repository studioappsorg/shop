"""Telling other apps what happened.

`emit()` is called inside the transaction that makes a change, so a message is saved with its change
or not at all. Behind StudioHub it goes to the hub, for its activity feed and automations
(hubevents.py). Either way it also goes to the webhooks in Settings: a signed POST, tried again with
growing gaps for about three days, the same id each time so a repeat can be ignored.

    X-Studio-Signature: t=<unix time>,v1=<HMAC-SHA256 of "<t>.<body>">

Two things are left out unless they're wanted. The buyer's answers (birth details, say) are only in
`item.ordered`, and only for a webhook set to have them. The buyer's download link is only in
`item.ready`, and only for Inbox: whoever has it can open the order.

Connected websites are told when a product changes, half a minute later, so a run of small changes
makes one message.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from . import hubevents, netguard, when
from .config import Settings
from .db import connect, now, transaction
from .eventlist import EVENTS
from .ids import new_id
from .worker import JOBS, Job

log = logging.getLogger("shop.webhooks")

BACKOFF = [60, 300, 900, 3600, 6 * 3600, 12 * 3600, 24 * 3600, 24 * 3600]
CHANGE_WAIT = 30
INBOX_MINUTES = 15
"""How long Inbox has to take an email before Shop sends it itself."""

__all__ = ["EVENTS", "emit"]

# Tests replace this to answer for other apps.
transport: httpx.BaseTransport | None = None


def _hooks(conn: sqlite3.Connection, kind: str) -> list[sqlite3.Row]:
    rows = conn.execute("SELECT * FROM webhooks WHERE active = 1 ORDER BY id").fetchall()
    return [h for h in rows if {"*", kind} & set(json.loads(h["events"]))]


def emit(
    conn: sqlite3.Connection, kind: str, data: dict[str, Any], link: str = "", about: str = "",
    answers: dict[str, Any] | None = None,
) -> None:  # fmt: skip
    """Call inside the transaction that makes the change."""
    hubevents.queue(conn, kind, data, link)
    for hook in _hooks(conn, kind):
        if kind == "item.ready" and hook["app"] == "inbox":
            continue  # it has its own, with the link (through_inbox)
        extra = {"answers": answers} if answers is not None and hook["answers"] else {}
        _save(conn, kind, {**data, **extra}, about, webhook=hook["id"])


def _save(
    conn: sqlite3.Connection, kind: str, data: dict[str, Any], about: str, webhook: str | None = None,
    site: str | None = None, wait: int = 0,
) -> str:  # fmt: skip
    message_id = new_id("event")
    person = data.get("person") or {}
    payload = {
        "id": message_id, "type": kind, "account": hubevents.account_name(conn), "occurred_at": now(),
        "actor": {"type": "customer", **person} if person.get("email") else None, "data": data,
    }  # fmt: skip
    conn.execute(
        "INSERT INTO outgoing (id, webhook_id, site_id, event, payload, about, next_attempt_at, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (message_id, webhook, site, kind, json.dumps(payload, default=str), about, when.utc_in(seconds=wait), now()),
    )
    return message_id


def product_changed(conn: sqlite3.Connection, product: dict[str, Any], gone: bool) -> None:
    """Call inside a transaction. Connected websites (and anyone listening) hear once things settle."""
    kind = "product.removed" if gone else "product.changed"
    about = {"product": {k: product[k] for k in ("id", "slug", "name")}}
    conn.execute(
        "DELETE FROM outgoing WHERE about = ? AND status = 'waiting' AND attempts = 0 AND event LIKE 'product.%'",
        (product["id"],),
    )
    for site in conn.execute("SELECT id FROM sites WHERE hook_url != ''").fetchall():
        _save(conn, kind, about, product["id"], site=site["id"], wait=CHANGE_WAIT)
    for hook in _hooks(conn, kind):
        _save(conn, kind, about, product["id"], webhook=hook["id"], wait=CHANGE_WAIT)


def through_inbox(conn: sqlite3.Connection, item_id: str, data: dict[str, Any], link: str) -> bool:
    """Call inside a transaction. Hand Inbox the "it's ready" email. False if Inbox isn't connected."""
    bare = {k: v for k, v in data.items() if k not in ("button", "reply_to_order")}
    emit(conn, "item.ready", bare, link, about=item_id)
    inbox = next((h for h in _hooks(conn, "item.ready") if h["app"] == "inbox"), None)
    if inbox is None:
        return False
    _save(conn, "item.ready", data, item_id, webhook=inbox["id"])
    return True


def new_secret() -> str:
    return f"shs_{secrets.token_urlsafe(32)}"


def sign(secret: str, body: bytes, at: int | None = None) -> str:
    t = at or int(time.time())
    return f"t={t},v1={hmac.new(secret.encode(), f'{t}.'.encode() + body, hashlib.sha256).hexdigest()}"


# ---------------------------------------------------------------------------
# Sending


def deliver(conn: sqlite3.Connection, on_answer: Callable[[sqlite3.Row, dict[str, Any]], None] | None = None) -> int:
    rows = conn.execute(
        "SELECT o.*, COALESCE(w.url, s.hook_url) AS url, COALESCE(w.secret, s.hook_secret) AS secret, w.app FROM outgoing o"
        " LEFT JOIN webhooks w ON w.id = o.webhook_id LEFT JOIN sites s ON s.id = o.site_id"
        " WHERE o.status = 'waiting' AND o.next_attempt_at <= ? ORDER BY o.id LIMIT 50",
        (now(),),
    ).fetchall()
    sent = 0
    for row in rows:
        error, answer = _try(row)
        with transaction(conn):
            still = conn.execute("SELECT status FROM outgoing WHERE id = ?", (row["id"],)).fetchone()
            if still is None or still["status"] != "waiting":
                continue
            if not error:
                conn.execute(
                    "UPDATE outgoing SET status = 'sent', attempts = attempts + 1, last_error = '' WHERE id = ?",
                    (row["id"],),
                )
                sent += 1
                if on_answer:
                    on_answer(row, answer)
                continue
            done = row["attempts"] >= len(BACKOFF)
            later = when.iso(datetime.now(UTC) + timedelta(seconds=BACKOFF[min(row["attempts"], len(BACKOFF) - 1)]))
            conn.execute(
                "UPDATE outgoing SET status = ?, attempts = attempts + 1, last_error = ?, next_attempt_at = ? WHERE id = ?",
                ("failed" if done else "waiting", error[:300], later, row["id"]),
            )
    conn.execute("DELETE FROM outgoing WHERE created_at < ?", (when.utc_in(days=-30),))
    return sent


def _try(row: sqlite3.Row) -> tuple[str, dict[str, Any]]:
    body = row["payload"].encode()
    headers = {"Content-Type": "application/json", "User-Agent": "Shop-Webhooks/1", "X-Studio-Event": row["event"],
               "X-Studio-Signature": sign(row["secret"], body)}  # fmt: skip
    try:
        if transport is None:
            netguard.check_resolved(row["url"])
        with httpx.Client(transport=transport, timeout=10, follow_redirects=False) as client:
            r = client.post(row["url"], content=body, headers=headers)
        if r.status_code >= 300:
            return f"It answered with error {r.status_code}", {}
        try:
            answer = r.json() if len(r.content) < 100_000 else {}
        except ValueError:
            answer = {}
        return "", answer if isinstance(answer, dict) else {}
    except netguard.BlockedAddress:
        return "It's a private address, which can't be used", {}
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        return f"It couldn't be reached ({type(exc).__name__})", {}


def _heard(conn: sqlite3.Connection, row: sqlite3.Row, answer: dict[str, Any]) -> None:
    """What an app's answer means."""
    from . import orders

    if row["event"] == "sale.paid":
        invoice = answer.get("invoice_url")
        if isinstance(invoice, str) and invoice.startswith("https://") and len(invoice) < 1000:
            conn.execute("UPDATE orders SET invoice_url = ? WHERE id = ?", (invoice, row["about"]))
        if row["app"] == "members":  # it has given them what they bought
            for i in orders.items_of(conn, row["about"]):
                if i["delivery"] == "access" and i["status"] == "waiting" and not i["gift"]:
                    orders.opened(conn, i["id"])
    elif row["event"] == "item.ready" and row["app"] == "inbox":
        orders.told(conn, row["about"])


def send_for(settings: Settings, conn: sqlite3.Connection, business: str, url: str, app_url: str) -> int:
    """One account's messages, and any email Inbox hasn't taken in time."""
    from . import orders

    sent = deliver(conn, lambda row, answer: _heard(conn, row, answer))
    late = conn.execute(
        "SELECT o.id, o.about FROM outgoing o JOIN webhooks w ON w.id = o.webhook_id WHERE o.event = 'item.ready'"
        " AND w.app = 'inbox' AND (o.status = 'failed' OR (o.status = 'waiting' AND o.attempts > 0 AND o.created_at < ?))",
        (when.utc_in(minutes=-INBOX_MINUTES),),
    ).fetchall()
    for row in late:
        with transaction(conn):
            conn.execute("UPDATE outgoing SET status = 'skipped' WHERE id = ?", (row["id"],))
            i = conn.execute("SELECT status FROM order_items WHERE id = ?", (row["about"],)).fetchone()
            if i is not None and i["status"] == "ready":
                orders.send_ready(orders.At(conn, business, url, app_url), row["about"])
    return sent


def run(settings: Settings) -> None:
    from .store import home_url

    for where, account in when.each_account(settings):
        conn = connect(where.database_path)
        try:
            send_for(settings, conn, account["name"] or "Shop", home_url(settings, where), where.app_url)
        except Exception:
            log.exception("Couldn't send %s's messages", where.account_id)
        finally:
            conn.close()


JOBS.append(Job("webhooks", 5, run))
