"""Pictures buyers send for something personalised: a photo to print, say.

They're as private as the rest of what a buyer tells the shop, so each is sealed (sealed.py) in the
account's `given/` folder, under a long random name that's as good as a key to it. The answers hold
the name; once no answers do (delivered a while ago, never paid for, forgotten) the picture goes.
The picture itself is kept just as it was sent, because it may be printed.
"""

from __future__ import annotations

import io
import json
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from . import sealed
from .errors import ProblemError

BIGGEST = 20 << 20
GRACE = 3 * 3600
"""Sent, but the form hasn't gone through yet."""
KINDS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
NAME = re.compile(r"^[A-Za-z0-9_-]{32}$")


def _folder(conn: sqlite3.Connection) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()["file"]).with_name("given")


def keep(conn: sqlite3.Connection, filename: str, data: bytes) -> str:
    if len(data) > BIGGEST:
        raise ProblemError(413, "too-big", "That picture is too big: 20 MB at most.")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            kind, (width, height) = KINDS[str(opened.format)], opened.size
            opened.load()
    except (KeyError, UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise ProblemError(422, "not-a-picture", "We can't use that file. Send a JPEG, PNG or WebP picture.") from exc
    name = " ".join(re.sub(r"[\x00-\x1f\"/\\]", " ", filename).split())[-120:] or "picture"
    token = secrets.token_urlsafe(24)
    folder = _folder(conn)
    folder.mkdir(mode=0o700, exist_ok=True)
    said = json.dumps({"name": name, "type": kind, "width": width, "height": height, "size": len(data)}).encode()
    partial = folder / f".{token}"
    partial.write_bytes(sealed.seal_bytes(conn, said) + b"\n" + sealed.seal_bytes(conn, data))
    partial.chmod(0o600)
    partial.replace(folder / token)
    return token


def _read(conn: sqlite3.Connection, token: str, part: int) -> bytes | None:
    if not NAME.match(token):
        return None
    path = _folder(conn) / token
    if not path.is_file():
        return None
    with path.open("rb") as file:
        first = file.readline().strip()
        return sealed.unseal_bytes(conn, file.read() if part else first)


def about(conn: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    """The answer that's kept for a picture, or None if it isn't there."""
    said = _read(conn, token, 0)
    return {"picture": token, **json.loads(said)} if said else None


def content(conn: sqlite3.Connection, token: str) -> tuple[dict[str, Any], bytes] | None:
    said, data = about(conn, token), _read(conn, token, 1)
    return (said, data) if said is not None and data is not None else None


def tokens(answers: Any) -> set[str]:
    return {str(v["picture"]) for v in (answers or {}).values() if isinstance(v, dict) and v.get("picture")}


def drop(conn: sqlite3.Connection, names: set[str]) -> None:
    for token in names:
        if NAME.match(token):
            (_folder(conn) / token).unlink(missing_ok=True)


def tidy(conn: sqlite3.Connection, grace: int = GRACE) -> int:
    """Delete the pictures no answers mention."""
    folder = _folder(conn)
    if not folder.is_dir():
        return 0
    used: set[str] = set()
    for row in conn.execute(
        "SELECT answers FROM cart_items WHERE answers != '' UNION ALL SELECT answers FROM order_items WHERE answers != ''"
    ):
        answers = sealed.unseal(conn, row["answers"])
        if answers is None:
            return 0  # the key's wrong: say nothing about what's used
        used |= tokens(answers)
    gone = 0
    for path in folder.iterdir():
        if path.name not in used and path.stat().st_mtime < time.time() - grace:
            path.unlink(missing_ok=True)
            gone += 1
    return gone
