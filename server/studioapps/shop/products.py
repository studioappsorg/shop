"""Products: what a shop sells, as its screens, its pages and other apps see them."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from typing import Any

from . import events, pictures
from .db import now
from .errors import ProblemError, not_found
from .questions import Question

MOST_PICTURES = 12

SECTION_SETS: list[dict[str, Any]] = [
    {"id": "food", "name": "Food and drink", "content": [
        {"title": "Ingredients", "kind": "text"},
        {"title": "Allergens", "kind": "text"},
        {"title": "Nutrition", "kind": "table", "content": {
            "columns": ["", "Per serve", "Per 100 g"],
            "rows": [[name, "", ""] for name in ("Energy", "Protein", "Fat, total", "– saturated", "Carbohydrate", "– sugars", "Sodium")],
            "note": "Serves per pack:  ·  Serve size:"}},
        {"title": "Storage", "kind": "text"},
    ]},
    {"id": "reports", "name": "Reports and digital", "content": [
        {"title": "What's inside", "kind": "text"},
        {"title": "How it's made", "kind": "text"},
        {"title": "Sample", "kind": "files"},
        {"title": "Terms", "kind": "text", "agree": True},
    ]},
    {"id": "goods", "name": "Goods", "content": [
        {"title": "Specifications", "kind": "table", "content": {"columns": ["", ""], "rows": [["Size", ""], ["Weight", ""], ["Made from", ""]], "note": ""}},
        {"title": "Care", "kind": "text"},
        {"title": "Delivery and returns", "kind": "text"},
    ]},
]  # fmt: skip


def slugify(name: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:80] or "product"


def free_slug(conn: sqlite3.Connection, wanted: str, own: str = "") -> str:
    slug, n = wanted, 2
    while conn.execute("SELECT 1 FROM products WHERE slug = ? AND id != ?", (slug, own)).fetchone():
        slug, n = f"{wanted}-{n}", n + 1
    return slug


def get(conn: sqlite3.Connection, which: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM products WHERE id = ? OR slug = ?", (which, which)).fetchone()
    if row is None:
        raise not_found("Product", which)
    return row


def questions_of(row: sqlite3.Row) -> list[Question]:
    return [Question(**q) for q in json.loads(row["questions"])]


def changed(conn: sqlite3.Connection, product_id: str) -> None:
    """Call inside a transaction, after any change: connected websites are told."""
    row = conn.execute("SELECT id, slug, name, status FROM products WHERE id = ?", (product_id,)).fetchone()
    conn.execute("UPDATE products SET updated_at = ? WHERE id = ?", (now(), product_id))
    gone = row["status"] in ("draft", "archived")
    events.product_changed(conn, dict(row), gone)


# ---------------------------------------------------------------------------
# Pictures and sections


def pictures_of(conn: sqlite3.Connection, product_id: str, base: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT pp.alt, pp.dark_id, p.* FROM product_pictures pp JOIN pictures p ON p.id = pp.picture_id"
        " WHERE pp.product_id = ? ORDER BY pp.position",
        (product_id,),
    ).fetchall()
    found = []
    for r in rows:
        shown = pictures.view(r, base)
        assert shown is not None
        found.append({**shown, "alt": r["alt"], "dark": pictures.one(conn, r["dark_id"], base)})
    return found


def sections_of(conn: sqlite3.Connection, product_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT ps.shared_id, COALESCE(s.title, ps.title) AS title, COALESCE(s.kind, ps.kind) AS kind,"
        " COALESCE(s.content, ps.content) AS content, COALESCE(s.agree, ps.agree) AS agree"
        " FROM product_sections ps LEFT JOIN shared_sections s ON s.id = ps.shared_id"
        " WHERE ps.product_id = ? ORDER BY ps.position",
        (product_id,),
    ).fetchall()
    return [
        {"shared_id": r["shared_id"], "title": r["title"], "kind": r["kind"], "content": json.loads(r["content"]),
         "agree": bool(r["agree"])}
        for r in rows
    ]  # fmt: skip


def is_blank(section: dict[str, Any]) -> bool:
    """Nothing's been put in it: it isn't shown to buyers."""
    c = section["content"]
    if section["kind"] == "text":
        return not str(c.get("body") or "").strip()
    if section["kind"] == "files":
        return not c.get("files")
    return not any(str(cell).strip() for row in c.get("rows") or [] for cell in row[1:] or row)


def file_names(conn: sqlite3.Connection, ids: list[str]) -> list[dict[str, Any]]:
    found = []
    for file_id in ids:
        row = conn.execute("SELECT * FROM files WHERE id = ? AND ready = 1", (file_id,)).fetchone()
        if row is not None:
            found.append({"id": row["id"], "title": row["title"], "filename": row["filename"], "size": row["size"]})
    return found


# ---------------------------------------------------------------------------
# As they're seen


def brief(conn: sqlite3.Connection, row: sqlite3.Row, base: str) -> dict[str, Any]:
    """For lists."""
    first = pictures_of(conn, row["id"], base)[:1]
    return {
        "id": row["id"], "slug": row["slug"], "name": row["name"], "summary": row["summary"], "category": row["category"],
        "label": row["label"], "price": row["price"], "status": row["status"], "delivery": row["delivery"],
        "join_url": row["join_url"], "picture": first[0] if first else None, "position": row["position"],
        "updated_at": row["updated_at"], "personal": row["questions"] != "[]",
    }  # fmt: skip


def full(conn: sqlite3.Connection, row: sqlite3.Row, base: str) -> dict[str, Any]:
    """Everything, for the product's own screen."""
    files = conn.execute(
        "SELECT f.id FROM product_files pf JOIN files f ON f.id = pf.file_id WHERE pf.product_id = ? ORDER BY pf.position",
        (row["id"],),
    )
    return {
        **brief(conn, row, base), "description": row["description"], "delivery_note": row["delivery_note"],
        "member_product": row["member_product"], "most": row["most"], "giftable": bool(row["giftable"]),
        "questions": json.loads(row["questions"]), "pictures": pictures_of(conn, row["id"], base),
        "sections": sections_of(conn, row["id"]), "files": file_names(conn, [f["id"] for f in files]),
        "created_at": row["created_at"],
    }  # fmt: skip


def public(conn: sqlite3.Connection, row: sqlite3.Row, base: str) -> dict[str, Any]:
    """What a website may show: nothing that's the owner's business only. `base` is the shop's full address."""
    sections = []
    for s in sections_of(conn, row["id"]):
        if is_blank(s):
            continue
        content = s["content"]
        if s["kind"] == "files":
            content = {"files": [
                {"title": f["title"], "filename": f["filename"], "size": f["size"], "url": f"{base}/file/{f['id']}"}
                for f in file_names(conn, content.get("files") or [])
            ]}  # fmt: skip
        sections.append({"title": s["title"], "kind": s["kind"], "content": content})
    return {
        **brief(conn, row, base), "description": with_pictures(row["description"], base),
        "pictures": pictures_of(conn, row["id"], base), "sections": sections, "url": f"{base}/p/{row['slug']}",
        "asks": bool(json.loads(row["questions"])), "note": row["delivery_note"], "giftable": bool(row["giftable"]), "most": row["most"],
    }  # fmt: skip


_PICTURE = re.compile(r"\]\(pic/(pic_[0-9A-Z]{26})\)")


def with_pictures(markdown: str, base: str) -> str:
    """Pictures put in the writing are kept as pic/<id>; on a page they need their whole address."""
    return _PICTURE.sub(rf"]({base}/pic/\1)", markdown)


def on_sale(conn: sqlite3.Connection, category: str = "") -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM products WHERE status IN ('live', 'sold_out') AND (? = '' OR category = ?) ORDER BY position, name",
        (category, category),
    ).fetchall()


def categories(conn: sqlite3.Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT category FROM products WHERE status IN ('live', 'sold_out') AND category != '' ORDER BY category"
        )
    ]


def to_sell(conn: sqlite3.Connection, row: sqlite3.Row) -> list[str]:
    """What's still missing before it can go on sale."""
    missing: list[str] = []
    if row["join_url"]:
        return missing
    if row["delivery"] == "download" and not conn.execute(
        "SELECT 1 FROM product_files WHERE product_id = ?", (row["id"],)
    ).fetchone():  # fmt: skip
        missing.append("Add the file buyers get, under Delivery.")
    if row["delivery"] == "access" and not row["member_product"]:
        missing.append("Say what it opens in Members, under Delivery.")
    return missing


def refuse_unready(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    missing = to_sell(conn, row)
    if missing:
        raise ProblemError(409, "not-ready", "It isn't ready to sell yet", " ".join(missing))
