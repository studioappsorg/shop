"""What buyers tell the shop (birth details, say) is kept sealed in the database.

The key is a file beside the database, `shop.key`, made the first time it's needed. An account's
backup holds both, so it can be restored anywhere; a copy of the database alone gives nothing away.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

KEY_FILE = "shop.key"
_keys: dict[str, Fernet] = {}


def _box(conn: sqlite3.Connection) -> Fernet:
    path = Path(conn.execute("PRAGMA database_list").fetchone()["file"]).with_name(KEY_FILE)
    known = _keys.get(str(path))
    if known is None:
        if not path.exists():
            fresh = path.with_suffix(".new")
            fresh.write_bytes(Fernet.generate_key())
            fresh.chmod(0o600)
            try:
                os.link(fresh, path)  # only the first of two at once
            except FileExistsError:
                pass
            except OSError:
                fresh.replace(path)
            fresh.unlink(missing_ok=True)
        known = _keys[str(path)] = Fernet(path.read_bytes())
    return known


def forget(database: Path) -> None:
    """The key file has been replaced (a backup was restored)."""
    _keys.pop(str(database.with_name(KEY_FILE)), None)


def seal_bytes(conn: sqlite3.Connection, value: bytes) -> bytes:
    return _box(conn).encrypt(value)


def unseal_bytes(conn: sqlite3.Connection, sealed: bytes) -> bytes | None:
    try:
        return _box(conn).decrypt(sealed)
    except InvalidToken:
        return None


def seal(conn: sqlite3.Connection, value: Any) -> str:
    return _box(conn).encrypt(json.dumps(value).encode()).decode()


def unseal(conn: sqlite3.Connection, sealed: str) -> Any:
    """What was sealed, or None if there's nothing there or it can't be read."""
    if not sealed:
        return None
    try:
        return json.loads(_box(conn).decrypt(sealed.encode()))
    except (InvalidToken, ValueError):
        return None
