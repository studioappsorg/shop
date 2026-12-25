"""Discount codes, and codes that are worth a product (gifts, and ones the owner makes).

A discount takes money off and works with Stripe and PayPal alike. A gift code opens exactly one
product with nothing to pay, once; it isn't an amount of money, so a price that goes up later
doesn't matter.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import date, timedelta
from typing import Any

from . import clock, when
from .db import now
from .ids import new_id

LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
"""No letters or figures that look alike."""
GIFT_DAYS = 3 * 366  # Australia asks for at least three years on anything sold as a gift
OWNER_DAYS = 365
HOLD_HOURS = 2


def tidy(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum() or c == "-").strip("-")[:40]


def bare(code: str) -> str:
    return tidy(code).replace("-", "")


# ---------------------------------------------------------------------------
# Money off


def uses(conn: sqlite3.Connection, code: str, own_cart: str = "") -> int:
    """Orders that used it, with ones being paid for just now."""
    count: int = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE code = ? AND (paid_at IS NOT NULL OR status = 'pending'"
        " OR (status = 'started' AND created_at > ? AND cart_id != ?))",
        (code, when.utc_in(hours=-HOLD_HOURS), own_cart),
    ).fetchone()[0]
    return count


def discount(conn: sqlite3.Connection, code: str, cart_id: str = "") -> tuple[sqlite3.Row | None, str]:
    """The discount for a code, or what's wrong with it."""
    row: sqlite3.Row | None = conn.execute("SELECT * FROM discounts WHERE code = ?", (tidy(code),)).fetchone()
    today = clock.today(conn).isoformat()
    if row is None or not row["active"]:
        return None, "We don't know that code. Check it and try again."
    if row["starts_on"] and today < row["starts_on"]:
        return None, "That code doesn't work yet."
    if row["ends_on"] and today > row["ends_on"]:
        return None, "That code has ended."
    if row["max_uses"] and uses(conn, row["code"], cart_id) >= row["max_uses"]:
        return None, "That code has been used up."
    return row, ""


def off(row: sqlite3.Row, lines: list[tuple[str, int]]) -> int:
    """How much it takes off: `lines` are (product id, amount)."""
    only = set(json.loads(row["products"]))
    covered = sum(amount for product_id, amount in lines if not only or product_id in only)
    if row["kind"] == "percent":
        return covered * int(row["value"]) // 100
    return min(covered, int(row["value"]))


# ---------------------------------------------------------------------------
# Worth a product


def make_gift(
    conn: sqlite3.Connection, product_id: str, source: str, from_item: str | None = None, recipient: str = "",
    message: str = "", note: str = "", days: int | None = None,
) -> sqlite3.Row:  # fmt: skip
    """Call inside a transaction."""
    raw = "".join(secrets.choice(LETTERS) for _ in range(12))
    code = f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"
    ends: date = clock.today(conn) + timedelta(days=days or (GIFT_DAYS if source == "gift" else OWNER_DAYS))
    code_id = new_id("gift")
    conn.execute(
        "INSERT INTO gift_codes (id, code, product_id, source, from_item, recipient, message, note, expires_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (code_id, code, product_id, source, from_item, recipient, message, note, ends.isoformat(), now()),
    )
    made: sqlite3.Row = conn.execute("SELECT * FROM gift_codes WHERE id = ?", (code_id,)).fetchone()
    return made


def gift(conn: sqlite3.Connection, code: str) -> tuple[sqlite3.Row | None, str]:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM gift_codes WHERE REPLACE(code, '-', '') = ?", (bare(code),)
    ).fetchone()
    if row is None:
        return None, "We don't know that code. Check it and try again."
    if row["cancelled_at"]:
        return None, "That code has been cancelled. Ask whoever gave it to you."
    if row["used_order"]:
        return None, "That code has been used already."
    if clock.today(conn).isoformat() > row["expires_on"]:
        return None, "That code has run out."
    return row, ""


def gift_state(row: sqlite3.Row, today: str) -> str:
    if row["cancelled_at"]:
        return "cancelled"
    if row["used_order"]:
        return "used"
    return "expired" if today > row["expires_on"] else "unused"


def gift_view(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    product = conn.execute("SELECT name FROM products WHERE id = ?", (row["product_id"],)).fetchone()
    used = conn.execute("SELECT number FROM orders WHERE id = ?", (row["used_order"] or "",)).fetchone()
    bought = conn.execute(
        "SELECT o.id, o.number, o.email FROM order_items i JOIN orders o ON o.id = i.order_id WHERE i.id = ?",
        (row["from_item"] or "",),
    ).fetchone()
    return {
        **{k: row[k] for k in ("id", "code", "product_id", "source", "recipient", "note", "expires_on", "created_at")},
        "product": product["name"] if product else "", "state": gift_state(row, clock.today(conn).isoformat()),
        "used_order": {"id": row["used_order"], "number": used["number"]} if used else None,
        "bought": dict(bought) if bought else None,
    }  # fmt: skip
