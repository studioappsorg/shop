"""/api/v1/products: what's for sale, its pictures, information, questions and delivery."""

from __future__ import annotations

import json
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Request, Response, UploadFile
from pydantic import Field, field_validator, model_validator

from .. import audit, pictures, products
from ..db import now, transaction
from ..deps import Db, ReadKey, WriteKey, place_of
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..questions import SETS as QUESTION_SETS
from ..questions import Question, check
from ..schemas import Strict

router = APIRouter(tags=["Products"])

Title = Annotated[str, Field(min_length=1, max_length=120)]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=100)]


class Table(Strict):
    columns: Annotated[list[Annotated[str, Field(max_length=100)]], Field(min_length=1, max_length=8)]
    rows: Annotated[
        list[Annotated[list[Annotated[str, Field(max_length=300)]], Field(max_length=8)]], Field(max_length=100)
    ] = []
    note: Annotated[str, Field(max_length=500)] = ""

    @model_validator(mode="after")
    def _square(self) -> Table:
        n = len(self.columns)
        self.rows = [[*r[:n], *[""] * (n - len(r))] for r in self.rows]
        return self


class Section(Strict):
    title: Title
    kind: Literal["text", "table", "files"] = "text"
    content: dict[str, Any] = {}
    """Text: {"body": Markdown}. A table: {"columns", "rows", "note"}. Files: {"files": [ids]}."""
    agree: bool = False
    """Text only: the buyer has to agree to it before paying."""

    @model_validator(mode="after")
    def _content(self) -> Section:
        if self.kind == "text":
            self.content = {"body": str(self.content.get("body") or "")[:60_000]}
        elif self.kind == "table":
            self.content = Table.model_validate({"columns": ["", ""]} | self.content).model_dump()
        else:
            self.content = {"files": [str(f)[:60] for f in (self.content.get("files") or [])][:20]}
        self.agree = self.agree and self.kind == "text"
        return self


class ProductSection(Strict):
    shared_id: str | None = None
    """A shared section, in place of one written here."""
    section: Section | None = None

    @model_validator(mode="after")
    def _one(self) -> ProductSection:
        if (self.shared_id is None) == (self.section is None):
            raise ValueError("give a shared section or one written here")
        return self


class ProductIn(Strict):
    name: Title
    price: Annotated[int, Field(ge=0, le=100_000_000)] = 0
    """In cents, tax included."""


class ProductPatch(Strict):
    name: Title | None = None
    slug: Slug | None = None
    summary: Annotated[str, Field(max_length=300)] | None = None
    description: Annotated[str, Field(max_length=200_000)] | None = None
    category: Annotated[str, Field(max_length=60)] | None = None
    label: Annotated[str, Field(max_length=30)] | None = None
    price: Annotated[int, Field(ge=0, le=100_000_000)] | None = None
    status: Literal["draft", "live", "sold_out", "archived"] | None = None
    delivery: Literal["download", "made", "access", "arranged"] | None = None
    delivery_note: Annotated[str, Field(max_length=1000)] | None = None
    member_product: Annotated[str, Field(max_length=100)] | None = None
    join_url: Annotated[str, Field(max_length=1000, pattern=r"^(https?://\S+)?$")] | None = None
    most: Annotated[int, Field(ge=0, le=99)] | None = None
    giftable: bool | None = None
    questions: Annotated[list[Question], Field(max_length=30)] | None = None
    sections: Annotated[list[ProductSection], Field(max_length=30)] | None = None
    files: Annotated[list[str], Field(max_length=20)] | None = None
    """What a download gives them."""

    @field_validator("questions")
    @classmethod
    def _asked(cls, value: list[Question] | None) -> list[Question] | None:
        return check(value) if value is not None else None


def _base(request: Request) -> str:
    from ..store import path_base

    return path_base(request.app.state.settings, place_of(request))


def _full(request: Request, conn: sqlite3.Connection, product_id: str) -> dict[str, Any]:
    from ..store import home_url

    row = products.get(conn, product_id)
    url = home_url(request.app.state.settings, place_of(request))
    return {
        **products.full(conn, row, _base(request)),
        "missing": products.to_sell(conn, row),
        "url": f"{url}/p/{row['slug']}",
    }


@router.get("/products", summary="Products")
def list_products(request: Request, conn: Db, _: ReadKey, archived: bool = False) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM products" + ("" if archived else " WHERE status != 'archived'") + " ORDER BY position, name"
    ).fetchall()
    sold = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT i.product_id, SUM(i.quantity) FROM order_items i JOIN orders o ON o.id = i.order_id"
            " WHERE o.paid_at IS NOT NULL AND i.status != 'refunded' GROUP BY i.product_id"
        )
    }
    return {"data": [{**products.brief(conn, r, _base(request)), "sold": sold.get(r["id"], 0)} for r in rows],
            "categories": sorted({r["category"] for r in rows if r["category"]})}  # fmt: skip


@router.post("/products", status_code=201, summary="Add a product")
def add_product(body: ProductIn, request: Request, conn: Db, who: WriteKey) -> dict[str, Any]:
    product_id = new_id("product")
    with transaction(conn):
        last = conn.execute("SELECT COALESCE(MAX(position), 0) FROM products").fetchone()[0]
        conn.execute(
            "INSERT INTO products (id, slug, name, price, position, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                product_id,
                products.free_slug(conn, products.slugify(body.name)),
                body.name,
                body.price,
                last + 1,
                now(),
                now(),
            ),
        )
        audit.record(conn, who, "product", product_id, "added", {"name": body.name})
    return _full(request, conn, product_id)


class OrderIn(Strict):
    ids: Annotated[list[str], Field(max_length=2000)]


@router.put("/products/order", status_code=204, summary="The order products are shown in")
def order_products(body: OrderIn, conn: Db, _: WriteKey) -> Response:
    with transaction(conn):
        for n, product_id in enumerate(body.ids):
            if conn.execute(
                "UPDATE products SET position = ? WHERE id = ? AND position != ?", (n, product_id, n)
            ).rowcount:
                products.changed(conn, product_id)
    return Response(status_code=204)


@router.get("/products/{product_id}", summary="One product")
def read_product(product_id: str, request: Request, conn: Db, _: ReadKey) -> dict[str, Any]:
    return _full(request, conn, product_id)


@router.patch("/products/{product_id}", summary="Change a product")
def patch_product(product_id: str, body: ProductPatch, request: Request, conn: Db, who: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        row = products.get(conn, product_id)
        given = body.model_dump(exclude_unset=True)
        plain = {k: v for k, v in given.items() if k not in ("questions", "sections", "files") and v is not None}
        if "slug" in plain and products.free_slug(conn, plain["slug"], row["id"]) != plain["slug"]:
            raise ProblemError(409, "slug-taken", "Another product has that web address")
        if "giftable" in plain:
            plain["giftable"] = int(plain["giftable"])
        if body.questions is not None:
            plain["questions"] = json.dumps([q.model_dump() for q in body.questions])
        for field, value in plain.items():
            conn.execute(f"UPDATE products SET {field} = ? WHERE id = ?", (value, row["id"]))
        if body.sections is not None:
            _put_sections(conn, row["id"], body.sections)
        if body.files is not None:
            conn.execute("DELETE FROM product_files WHERE product_id = ?", (row["id"],))
            for n, file_id in enumerate(dict.fromkeys(body.files)):
                if conn.execute("SELECT 1 FROM files WHERE id = ? AND ready = 1 AND item_id IS NULL", (file_id,)).fetchone() is None:  # fmt: skip
                    raise not_found("File", file_id)
                conn.execute("INSERT INTO product_files VALUES (?, ?, ?)", (row["id"], file_id, n))
        fresh = products.get(conn, row["id"])
        if body.status == "live":
            products.refuse_unready(conn, fresh)
        products.changed(conn, row["id"])
        shown = {k: v for k, v in audit.diff(dict(row), plain).items() if k not in ("description", "questions")}
        audit.record(conn, who, "product", row["id"], "changed", shown)
    return _full(request, conn, row["id"])


def _put_sections(conn: sqlite3.Connection, product_id: str, sections: list[ProductSection]) -> None:
    conn.execute("DELETE FROM product_sections WHERE product_id = ?", (product_id,))
    for n, s in enumerate(sections):
        if s.shared_id is not None:
            _shared(conn, s.shared_id)
            conn.execute(
                "INSERT INTO product_sections (product_id, position, shared_id) VALUES (?, ?, ?)",
                (product_id, n, s.shared_id),
            )
        elif s.section is not None:
            conn.execute(
                "INSERT INTO product_sections (product_id, position, title, kind, content, agree) VALUES (?, ?, ?, ?, ?, ?)",
                (product_id, n, s.section.title, s.section.kind, json.dumps(s.section.content), int(s.section.agree)),
            )


@router.post("/products/{product_id}/copy", status_code=201, summary="Make another like it")
def copy_product(product_id: str, request: Request, conn: Db, who: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        row = dict(products.get(conn, product_id))
        old, fresh = row["id"], new_id("product")
        row |= {
            "id": fresh,
            "name": f"{row['name']} (copy)"[:120],
            "status": "draft",
            "created_at": now(),
            "updated_at": now(),
        }
        row["slug"] = products.free_slug(conn, products.slugify(row["name"]))
        conn.execute(
            f"INSERT INTO products ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values())
        )
        for table in ("product_pictures", "product_sections", "product_files"):
            for r in conn.execute(f"SELECT * FROM {table} WHERE product_id = ?", (old,)).fetchall():
                values = {**dict(r), "product_id": fresh}
                conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})", tuple(values.values()))  # fmt: skip
        audit.record(conn, who, "product", fresh, "copied", {"from": old})
    return _full(request, conn, fresh)


@router.delete("/products/{product_id}", status_code=204, summary="Delete a product nobody has bought")
def delete_product(product_id: str, conn: Db, who: WriteKey) -> Response:
    with transaction(conn):
        row = products.get(conn, product_id)
        bought = conn.execute(
            "SELECT 1 FROM order_items i JOIN orders o ON o.id = i.order_id WHERE i.product_id = ? AND o.paid_at IS NOT NULL",
            (row["id"],),
        ).fetchone()
        if bought or conn.execute("SELECT 1 FROM gift_codes WHERE product_id = ?", (row["id"],)).fetchone():
            raise ProblemError(409, "bought", "People have bought it", "Archive it instead: it leaves the shop, and their orders stay as they were.")  # fmt: skip
        conn.execute("UPDATE products SET status = 'archived' WHERE id = ?", (row["id"],))
        products.changed(conn, row["id"])
        conn.execute("DELETE FROM products WHERE id = ?", (row["id"],))
        audit.record(conn, who, "product", row["id"], "deleted", {"name": row["name"]})
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Pictures


@router.post("/pictures", status_code=201, summary="Upload a picture")
def add_picture(request: Request, conn: Db, _: WriteKey, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    """For a product, or for writing in a description (as `pic/<id>`)."""
    data = file.file.read(pictures.BIGGEST + 1)
    with transaction(conn):
        picture_id = pictures.add(conn, place_of(request), data)
    found = pictures.one(conn, picture_id, _base(request))
    assert found is not None
    return found


class PictureIn(Strict):
    id: str
    alt: Annotated[str, Field(max_length=300)] = ""
    dark_id: str | None = None


class PicturesIn(Strict):
    pictures: Annotated[list[PictureIn], Field(max_length=products.MOST_PICTURES)]


@router.put("/products/{product_id}/pictures", summary="A product's pictures, in order (the first is the main one)")
def put_pictures(product_id: str, body: PicturesIn, request: Request, conn: Db, _: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        row = products.get(conn, product_id)
        conn.execute("DELETE FROM product_pictures WHERE product_id = ?", (row["id"],))
        for n, p in enumerate({p.id: p for p in body.pictures}.values()):
            for picture_id in filter(None, (p.id, p.dark_id)):
                if conn.execute("SELECT 1 FROM pictures WHERE id = ?", (picture_id,)).fetchone() is None:
                    raise not_found("Picture", picture_id)
            conn.execute("INSERT INTO product_pictures VALUES (?, ?, ?, ?, ?)", (row["id"], p.id, p.dark_id, p.alt, n))
        products.changed(conn, row["id"])
    return _full(request, conn, row["id"])


# ---------------------------------------------------------------------------
# Shared sections, and starting sets


def _shared(conn: sqlite3.Connection, section_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM shared_sections WHERE id = ?", (section_id,)).fetchone()
    if row is None:
        raise not_found("Shared section", section_id)
    return row


def _shared_view(conn: sqlite3.Connection, r: sqlite3.Row) -> dict[str, Any]:
    used = conn.execute(
        "SELECT COUNT(DISTINCT product_id) FROM product_sections WHERE shared_id = ?", (r["id"],)
    ).fetchone()[0]
    return {"id": r["id"], "title": r["title"], "kind": r["kind"], "content": json.loads(r["content"]), "agree": bool(r["agree"]), "used": used}  # fmt: skip


@router.get("/sections", summary="Shared sections: written once, used on many products")
def list_shared(conn: Db, _: ReadKey) -> dict[str, Any]:
    return {
        "data": [_shared_view(conn, r) for r in conn.execute("SELECT * FROM shared_sections ORDER BY title").fetchall()]
    }


@router.post("/sections", status_code=201, summary="Add a shared section")
def add_shared(body: Section, conn: Db, _: WriteKey) -> dict[str, Any]:
    section_id = new_id("section")
    with transaction(conn):
        conn.execute("INSERT INTO shared_sections VALUES (?, ?, ?, ?, ?, ?)", (section_id, body.title, body.kind, json.dumps(body.content), int(body.agree), now()))  # fmt: skip
    return _shared_view(conn, _shared(conn, section_id))


@router.put("/sections/{section_id}", summary="Change a shared section, everywhere it's used")
def put_shared(section_id: str, body: Section, conn: Db, _: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        _shared(conn, section_id)
        conn.execute("UPDATE shared_sections SET title = ?, kind = ?, content = ?, agree = ?, updated_at = ? WHERE id = ?",
                     (body.title, body.kind, json.dumps(body.content), int(body.agree), now(), section_id))  # fmt: skip
        _tell(conn, section_id)
    return _shared_view(conn, _shared(conn, section_id))


@router.delete("/sections/{section_id}", status_code=204, summary="Delete a shared section, from every product")
def delete_shared(section_id: str, conn: Db, _: WriteKey) -> Response:
    with transaction(conn):
        _shared(conn, section_id)
        _tell(conn, section_id)
        conn.execute("DELETE FROM shared_sections WHERE id = ?", (section_id,))
    return Response(status_code=204)


def _tell(conn: sqlite3.Connection, section_id: str) -> None:
    for r in conn.execute(
        "SELECT DISTINCT product_id FROM product_sections WHERE shared_id = ?", (section_id,)
    ).fetchall():
        products.changed(conn, r["product_id"])


class SetIn(Strict):
    kind: Literal["sections", "questions"]
    name: Title
    content: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=30)]

    @model_validator(mode="after")
    def _right(self) -> SetIn:
        if self.kind == "sections":
            self.content = [Section(**s).model_dump() for s in self.content]
        else:
            self.content = [q.model_dump() for q in check([Question(**q) for q in self.content])]
        return self


@router.get("/sets", summary="Starting sets of sections and questions: Shop's, then your own")
def list_sets(conn: Db, _: ReadKey) -> dict[str, Any]:
    own = [{"id": r["id"], "kind": r["kind"], "name": r["name"], "content": json.loads(r["content"]), "own": True}
           for r in conn.execute("SELECT * FROM sets ORDER BY name")]  # fmt: skip
    built = [
        {**s, "kind": "sections", "own": False, "content": [Section(**x).model_dump() for x in s["content"]]}
        for s in products.SECTION_SETS
    ] + [
        {
            **s,
            "kind": "questions",
            "own": False,
            "content": [Question(**x).model_dump() for x in s["content"]],
        }
        for s in QUESTION_SETS
    ]
    return {"data": built + own}


@router.post("/sets", status_code=201, summary="Save a set of your own")
def add_set(body: SetIn, conn: Db, _: WriteKey) -> dict[str, Any]:
    set_id = new_id("set")
    with transaction(conn):
        conn.execute("INSERT INTO sets VALUES (?, ?, ?, ?)", (set_id, body.kind, body.name, json.dumps(body.content)))
    return {"id": set_id, **body.model_dump(), "own": True}


@router.delete("/sets/{set_id}", status_code=204, summary="Delete a set of your own")
def delete_set(set_id: str, conn: Db, _: WriteKey) -> Response:
    with transaction(conn):
        conn.execute("DELETE FROM sets WHERE id = ?", (set_id,))
    return Response(status_code=204)
