"""How the shop is going, and what's waiting to be done."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, time
from typing import Any

from . import billing, clock, paypal, when
from .api.settings import general

TO_DO = (
    "o.status IN ('paid', 'completed') AND i.status = 'waiting' AND NOT (i.delivery = 'made' AND i.trouble = '' AND i.check_place = 0"
    " AND EXISTS (SELECT 1 FROM webhooks w WHERE w.app = 'reports' AND w.active = 1))"
)
"""Items someone has to do something about: not ones a report maker is busy with, unless it's in trouble."""


def month_start(conn: sqlite3.Connection) -> str:
    first = clock.today(conn).replace(day=1)
    return when.iso(datetime.combine(first, time(0), tzinfo=clock.zone(conn)).astimezone(UTC))


def figures(conn: sqlite3.Connection) -> dict[str, Any]:
    currency = general(conn).currency
    paid = "SELECT COUNT(*) FROM orders WHERE paid_at >= ? AND test = 0"
    return {
        "to_do": conn.execute(
            f"SELECT COUNT(DISTINCT o.id) FROM order_items i JOIN orders o ON o.id = i.order_id WHERE {TO_DO}"
        ).fetchone()[0],
        "orders_week": conn.execute(paid, (when.utc_in(days=-7),)).fetchone()[0],
        "orders_month": conn.execute(paid, (month_start(conn),)).fetchone()[0],
        "taken_month": conn.execute(
            "SELECT COALESCE(SUM(total - refunded), 0) FROM orders WHERE paid_at >= ? AND currency = ? AND test = 0",
            (month_start(conn), currency),
        ).fetchone()[0],
        "currency": currency,
    }  # fmt: skip


def attention(conn: sqlite3.Connection, owner: bool) -> list[dict[str, Any]]:
    """What needs someone, most pressing first."""
    items: list[dict[str, Any]] = []

    def add(key: str, count: int, one: str, many: str, link: str, level: str = "normal") -> None:
        if count:
            text = one if count == 1 else many.format(count)
            items.append({"key": key, "text": text, "count": count, "link": link, "level": level})

    def count(sql: str, *args: Any) -> int:
        n: int = conn.execute(sql, args).fetchone()[0]
        return n

    waiting = f"FROM order_items i JOIN orders o ON o.id = i.order_id WHERE {TO_DO}"
    add(
        "trouble",
        count(f"SELECT COUNT(*) {waiting} AND i.trouble != ''"),
        "1 item couldn't be made",
        "{} items couldn't be made",
        "/orders",
        "urgent",
    )
    add(
        "places",
        count(f"SELECT COUNT(*) {waiting} AND i.check_place = 1"),
        "1 place to check",
        "{} places to check",
        "/orders",
        "urgent",
    )
    add("orders", count(f"SELECT COUNT(DISTINCT o.id) {waiting}"), "1 order to do", "{} orders to do", "/orders")
    add(
        "disputes",
        count("SELECT COUNT(*) FROM orders WHERE status = 'disputed'"),
        "1 payment is being questioned",
        "{} payments are being questioned",
        "/orders?tab=all",
        "urgent",
    )
    add(
        "held",
        count("SELECT COUNT(*) FROM orders WHERE status = 'pending'"),
        "1 payment is on hold",
        "{} payments are on hold",
        "/orders?tab=all",
    )
    if owner:
        add(
            "webhooks",
            count("SELECT COUNT(*) FROM outgoing WHERE status = 'failed'"),
            "1 message to another app failed",
            "{} messages to other apps failed",
            "/settings?tab=apps",
        )
        add(
            "email",
            count("SELECT COUNT(*) FROM mail_queue WHERE status = 'failed'"),
            "1 email couldn't be sent",
            "{} emails couldn't be sent",
            "/settings?tab=email",
            "urgent",
        )
    return items  # fmt: skip


def steps(conn: sqlite3.Connection, email_ready: bool) -> list[dict[str, Any]]:
    """What gets a shop selling."""

    def some(sql: str) -> bool:
        return conn.execute(sql).fetchone() is not None

    return [
        {"key": "product", "done": some("SELECT 1 FROM products")},
        {"key": "live", "done": some("SELECT 1 FROM products WHERE status = 'live'")},
        {"key": "payments", "done": billing.ready(conn) or paypal.ready(conn)},
        {"key": "email", "done": email_ready},
        {"key": "sale", "done": some("SELECT 1 FROM orders WHERE paid_at IS NOT NULL")},
    ]
