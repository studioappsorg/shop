"""Product pictures: kept whole, with smaller copies for phones, in the account's folder.

Anyone may see a picture (they're on the shop's pages), so they're served straight from
`pictures/<id>/<width>.webp`, and never change: a new picture gets a new id.
"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from .config import Place
from .db import now
from .errors import ProblemError
from .ids import new_id

BIGGEST = 30 << 20
WIDTHS = (320, 640, 1024, 1600)
FULL = 2400
Image.MAX_IMAGE_PIXELS = 80_000_000


def _srgb(image: Image.Image) -> Image.Image:
    profile = image.info.get("icc_profile")
    mode = "RGBA" if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info else "RGB"
    if profile and image.mode in ("RGB", "RGBA", "L", "CMYK"):
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            out = "RGB" if image.mode == "CMYK" else mode
            changed = ImageCms.profileToProfile(image, source, ImageCms.createProfile("sRGB"), outputMode=out)
            if changed is not None:
                return changed
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass
    return image.convert(mode)


def add(conn: sqlite3.Connection, where: Place, data: bytes) -> str:
    """Call inside a transaction. Returns the picture's id."""
    if not data or len(data) > BIGGEST:
        raise ProblemError(413, "too-big", "That picture is too big", "Pictures can be up to 30 MB.")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            if opened.format not in ("PNG", "JPEG", "WEBP", "GIF", "AVIF", "TIFF", "BMP"):
                raise UnidentifiedImageError
            image = _srgb(ImageOps.exif_transpose(opened))
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise ProblemError(
            422, "not-a-picture", "That isn't a picture Shop can use", "Use a PNG, JPEG or WebP."
        ) from exc
    picture_id = new_id("picture")
    folder = where.folder / "pictures" / picture_id
    folder.mkdir(parents=True, exist_ok=True)
    if image.width > FULL:
        image = image.resize((FULL, max(1, round(image.height * FULL / image.width))), Image.Resampling.LANCZOS)
    widths = [w for w in WIDTHS if w < image.width]
    for width in widths:
        small = image.resize((width, max(1, round(image.height * width / image.width))), Image.Resampling.LANCZOS)
        small.save(folder / f"{width}.webp", "WEBP", quality=82, method=4)
    image.save(folder / f"{image.width}.webp", "WEBP", quality=86, method=4)
    conn.execute(
        "INSERT INTO pictures (id, width, height, widths, created_at) VALUES (?, ?, ?, ?, ?)",
        (picture_id, image.width, image.height, json.dumps(widths), now()),
    )
    return picture_id


def view(row: sqlite3.Row | None, base: str) -> dict[str, Any] | None:
    """A picture for a page: its address, its size, and its smaller copies. `base` is the shop's
    address (or path), with no / at the end."""
    if row is None:
        return None
    widths = json.loads(row["widths"])
    return {
        "id": row["id"], "url": f"{base}/pic/{row['id']}/{row['width']}.webp", "width": row["width"], "height": row["height"],
        "srcset": ", ".join(f"{base}/pic/{row['id']}/{w}.webp {w}w" for w in [*widths, row["width"]]),
        "small": f"{base}/pic/{row['id']}/{next((w for w in widths if w >= 320), row['width'])}.webp",
    }  # fmt: skip


def one(conn: sqlite3.Connection, picture_id: str | None, base: str) -> dict[str, Any] | None:
    if not picture_id:
        return None
    return view(conn.execute("SELECT * FROM pictures WHERE id = ?", (picture_id,)).fetchone(), base)


def path(where: Place, picture_id: str, width: int) -> Path | None:
    found = where.folder / "pictures" / picture_id / f"{width}.webp"
    return found if picture_id.replace("_", "").isalnum() and found.is_file() else None


def tidy(conn: sqlite3.Connection, where: Place, before: str) -> int:
    """Pictures nothing uses any more, a while after they were added."""
    from .api.settings import store

    look = store(conn)
    used = {look.logo, look.logo_dark}
    gone = 0
    described = " ".join(r["description"] for r in conn.execute("SELECT description FROM products"))
    described += " ".join(r["content"] for r in conn.execute("SELECT content FROM product_sections"))
    described += " ".join(r["content"] for r in conn.execute("SELECT content FROM shared_sections"))
    for row in conn.execute(
        "SELECT id FROM pictures WHERE created_at < ? AND id NOT IN (SELECT picture_id FROM product_pictures)"
        " AND id NOT IN (SELECT dark_id FROM product_pictures WHERE dark_id IS NOT NULL)",
        (before,),
    ).fetchall():
        if row["id"] in used or row["id"] in described:
            continue
        conn.execute("DELETE FROM pictures WHERE id = ?", (row["id"],))
        shutil.rmtree(where.folder / "pictures" / row["id"], ignore_errors=True)
        gone += 1
    return gone
