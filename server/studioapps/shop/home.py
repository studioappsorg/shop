"""What needs someone's attention, for StudioHub's left panel (contract 2, design §7.3)."""

from __future__ import annotations

import sqlite3
from typing import Any

from . import summary


def attention(conn: sqlite3.Connection, user_id: str | None, owner: bool, prefix: str) -> list[dict[str, Any]]:
    return [{**item, "link": prefix + item["link"]} for item in summary.attention(conn, owner)]
