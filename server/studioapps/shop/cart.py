"""Carts: products and quantities, and (at the checkout) what the buyer tells us about each.

A cart's id is long and random, and having it is what lets someone see it. It holds no prices that
count: everything is worked out from the products each time it's shown or paid for. A product with
questions has a line for each one, so each has its own answers; others share a line.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from . import codes, money, products, sealed, when
from .db import now, transaction
from .errors import ProblemError
from .ids import new_id

LINES = 40
MOST = 99
KEEP_DAYS = 30
ANSWER_HOURS = 24


def make(conn: sqlite3.Connection, site: str = "") -> str:
    """Call inside a transaction."""
    cart_id = secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO carts (id, site, created_at, updated_at) VALUES (?, ?, ?, ?)", (cart_id, site, now(), now())
    )
    return cart_id


def get(conn: sqlite3.Connection, cart_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM carts WHERE id = ?", (cart_id,)).fetchone()
    if row is None:
        raise ProblemError(404, "no-cart", "That cart has gone", "Carts are kept for 30 days. Start a new one.")
    return row


def touch(conn: sqlite3.Connection, cart_id: str) -> None:
    conn.execute("UPDATE carts SET updated_at = ? WHERE id = ?", (now(), cart_id))


def _count(conn: sqlite3.Connection, cart_id: str, product_id: str) -> int:
    count: int = conn.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM cart_items WHERE cart_id = ? AND product_id = ?", (cart_id, product_id)
    ).fetchone()[0]
    return count


def set_quantity(conn: sqlite3.Connection, cart_id: str, product: sqlite3.Row, quantity: int) -> None:
    """Call inside a transaction. How many of a product there are."""
    most = min(product["most"] or MOST, MOST)
    quantity = max(0, min(quantity, most))
    if quantity and (product["status"] != "live" or product["join_url"]):
        raise ProblemError(409, "not-for-sale", f"{product['name']} can't be bought just now")
    rows = conn.execute(
        "SELECT * FROM cart_items WHERE cart_id = ? AND product_id = ? ORDER BY id", (cart_id, product["id"])
    ).fetchall()
    apart = product["questions"] != "[]" or bool(product["giftable"])
    if not apart:
        for r in rows[1:]:
            conn.execute("DELETE FROM cart_items WHERE id = ?", (r["id"],))
        if not quantity:
            conn.execute("DELETE FROM cart_items WHERE cart_id = ? AND product_id = ?", (cart_id, product["id"]))
        elif rows:
            conn.execute("UPDATE cart_items SET quantity = ? WHERE id = ?", (quantity, rows[0]["id"]))
        else:
            put(conn, cart_id, product, quantity)
    else:
        # Ones nobody has filled in go first.
        spare = sorted(rows, key=lambda r: (bool(r["answers"]), r["id"]))[: max(0, len(rows) - quantity)]
        for r in spare:
            conn.execute("DELETE FROM cart_items WHERE id = ?", (r["id"],))
        for _ in range(quantity - len(rows)):
            put(conn, cart_id, product, 1)
    if conn.execute("SELECT COUNT(*) FROM cart_items WHERE cart_id = ?", (cart_id,)).fetchone()[0] > LINES:
        raise ProblemError(
            409, "cart-full", "That's as much as one cart can hold", "Pay for these, then start another."
        )
    touch(conn, cart_id)


def add(conn: sqlite3.Connection, cart_id: str, product: sqlite3.Row, quantity: int = 1) -> None:
    set_quantity(conn, cart_id, product, _count(conn, cart_id, product["id"]) + quantity)


def put(conn: sqlite3.Connection, cart_id: str, product: sqlite3.Row, quantity: int) -> None:
    """Call inside a transaction. A line of its own, whatever the product's status."""
    conn.execute(
        "INSERT INTO cart_items (id, cart_id, product_id, quantity, seen_price, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (new_id("cart_item"), cart_id, product["id"], quantity, product["price"], now()),
    )


def lines(conn: sqlite3.Connection, cart_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT i.*, p.name, p.slug, p.price, p.status AS product_status, p.questions, p.giftable, p.delivery,"
        " p.delivery_note, p.member_product, p.join_url FROM cart_items i JOIN products p ON p.id = i.product_id"
        " WHERE i.cart_id = ? ORDER BY i.id",
        (cart_id,),
    ).fetchall()


def drop_unavailable(conn: sqlite3.Connection, cart_id: str) -> list[str]:
    """Take out what's no longer on sale. Returns the names, to say so."""
    gone = [r for r in lines(conn, cart_id) if r["product_status"] != "live" or r["join_url"]]
    if gone:
        with transaction(conn):
            for r in gone:
                conn.execute("DELETE FROM cart_items WHERE id = ?", (r["id"],))
    return sorted({r["name"] for r in gone})


def needs_answers(line: sqlite3.Row) -> bool:
    """There's something to ask about it still. A gift is asked of whoever it's for, later."""
    if line["gift"]:
        return False
    return line["questions"] != "[]" and not line["answers"]


def totals(conn: sqlite3.Connection, cart: sqlite3.Row) -> dict[str, Any]:
    from .api.settings import general, store

    found = lines(conn, cart["id"])
    amounts = [r["price"] * r["quantity"] for r in found]
    subtotal, off, code, gift, said = sum(amounts), 0, "", None, ""
    if cart["code"]:
        kind, _, value = cart["code"].partition(":")
        if kind == "gift":
            gift, said = codes.gift(conn, value)
            if gift is not None:
                mine = next((r for r in found if r["product_id"] == gift["product_id"] and not r["gift"]), None)
                if mine is None:
                    gift = None
                else:
                    code, off = gift["code"], mine["price"]
        else:
            row, said = codes.discount(conn, value, cart["id"])
            if row is not None:
                code = row["code"]
                off = codes.off(row, [(r["product_id"], a) for r, a in zip(found, amounts, strict=True)])
    look = store(conn)
    total = max(0, subtotal - off)
    return {
        "lines": found, "amounts": amounts, "subtotal": subtotal, "discount": min(off, subtotal), "total": total,
        "code": code, "gift": gift, "code_trouble": said if cart["code"] and not code else "",
        "currency": general(conn).currency, "tax_name": look.tax_name,
        "tax": money.tax_in(total, look.tax_rate) if look.tax_name else 0, "count": sum(r["quantity"] for r in found),
    }  # fmt: skip


def public(conn: sqlite3.Connection, cart_id: str, base: str) -> dict[str, Any]:
    """For a website's cart panel: each product once, with today's prices."""
    cart = get(conn, cart_id)
    if cart["order_id"]:
        raise ProblemError(404, "no-cart", "That cart has been paid for")
    gone = drop_unavailable(conn, cart_id)
    t = totals(conn, cart)
    items: dict[str, dict[str, Any]] = {}
    for r in t["lines"]:
        if r["product_id"] in items:
            items[r["product_id"]]["quantity"] += r["quantity"]
            continue
        first = products.pictures_of(conn, r["product_id"], base)[:1]
        items[r["product_id"]] = {
            "product": r["slug"], "name": r["name"], "quantity": r["quantity"], "price": r["price"],
            "price_text": money.words(r["price"], t["currency"], code=False), "picture": first[0]["small"] if first else "",
        }  # fmt: skip
    return {
        "id": cart_id, "items": list(items.values()), "count": t["count"], "total": t["total"], "currency": t["currency"],
        "total_text": money.words(t["total"], t["currency"]), "discount": t["discount"], "gone": gone,
        "checkout": f"{base}/checkout/{cart_id}",
    }  # fmt: skip


def answers(conn: sqlite3.Connection, line: sqlite3.Row) -> Any:
    return sealed.unseal(conn, line["answers"])


def gift_of(line: sqlite3.Row) -> dict[str, str]:
    return dict(json.loads(line["gift"])) if line["gift"] else {}


def tidy(conn: sqlite3.Connection) -> None:
    """What's typed and never paid for doesn't stay, nor do old carts."""
    with transaction(conn):
        conn.execute(
            "UPDATE cart_items SET answers = '', answered_at = NULL WHERE answered_at < ?",
            (when.utc_in(hours=-ANSWER_HOURS),),
        )
        conn.execute("UPDATE carts SET email = '', name = '' WHERE updated_at < ?", (when.utc_in(hours=-ANSWER_HOURS),))
        conn.execute("DELETE FROM carts WHERE updated_at < ?", (when.utc_in(days=-KEEP_DAYS),))
