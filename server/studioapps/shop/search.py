"""StudioHub's search everywhere (contract 2, design §7.4): products and orders."""

from __future__ import annotations

import sqlite3
from typing import Any


def for_hub(conn: sqlite3.Connection, q: str, prefix: str, limit: int) -> list[dict[str, Any]]:
    words = q.strip()
    if len(words) < 2:
        return []
    safe = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = f"%{safe}%"
    found = [
        {"type": "product", "kind": "product", "title": r["name"], "subtitle": "Product", "link": f"{prefix}/products/{r['id']}"}
        for r in conn.execute(
            "SELECT id, name FROM products WHERE status != 'archived' AND name LIKE ? ESCAPE '\\' ORDER BY name LIMIT ?", (like, limit)
        )
    ]  # fmt: skip
    found += [
        {"type": "order", "kind": "order", "title": f"Order {r['number']}", "subtitle": f"Order · {r['name'] or r['email']}",
         "link": f"{prefix}/orders/{r['id']}"}
        for r in conn.execute(
            "SELECT id, number, name, email FROM orders WHERE number IS NOT NULL AND (CAST(number AS TEXT) = ?"
            " OR name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\') ORDER BY number DESC LIMIT ?",
            (words, like, like, limit),
        )
    ]  # fmt: skip
    return found[:limit]
