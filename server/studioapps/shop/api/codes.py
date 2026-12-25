"""/api/v1/discounts and /gift-codes: money off, and codes worth a product."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import Field, model_validator

from .. import audit, clock, codes, products
from ..db import now, transaction
from ..deps import Db, ReadKey, WriteKey, place_of
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict

router = APIRouter(tags=["Codes"])


class DiscountIn(Strict):
    code: Annotated[str, Field(min_length=3, max_length=40)]
    kind: Literal["percent", "amount"] = "percent"
    value: Annotated[int, Field(ge=1, le=100_000_000)]
    """Whole percent, or cents."""
    products: list[str] = []
    """Which products. None: all."""
    starts_on: date | None = None
    ends_on: date | None = None
    max_uses: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    active: bool = True

    @model_validator(mode="after")
    def _sensible(self) -> DiscountIn:
        self.code = codes.tidy(self.code)
        if len(self.code) < 3:
            raise ValueError("Use at least three letters or figures")
        if self.kind == "percent" and self.value > 100:
            raise ValueError("A percentage can't be more than 100")
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("It ends before it starts")
        return self


def _discount(conn: sqlite3.Connection, discount_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM discounts WHERE id = ?", (discount_id,)).fetchone()
    if row is None:
        raise not_found("Discount code", discount_id)
    return row


def _view(conn: sqlite3.Connection, r: sqlite3.Row) -> dict[str, Any]:
    return {
        **dict(r),
        "products": json.loads(r["products"]),
        "active": bool(r["active"]),
        "uses": codes.uses(conn, r["code"]),
    }


@router.get("/discounts", summary="Discount codes")
def list_discounts(conn: Db, _: ReadKey) -> dict[str, Any]:
    return {
        "data": [
            _view(conn, r) for r in conn.execute("SELECT * FROM discounts ORDER BY active DESC, id DESC").fetchall()
        ]
    }


def _free(conn: sqlite3.Connection, code: str, own: str = "") -> None:
    if conn.execute("SELECT 1 FROM discounts WHERE code = ? AND id != ?", (code, own)).fetchone():
        raise ProblemError(409, "code-taken", f"{code} is already a code")


@router.post("/discounts", status_code=201, summary="Add a discount code")
def add_discount(body: DiscountIn, conn: Db, who: WriteKey) -> dict[str, Any]:
    _free(conn, body.code)
    discount_id = new_id("discount")
    with transaction(conn):
        conn.execute(
            "INSERT INTO discounts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (discount_id, body.code, body.kind, body.value, json.dumps(body.products), body.starts_on and body.starts_on.isoformat(),
             body.ends_on and body.ends_on.isoformat(), body.max_uses, int(body.active), now()),
        )  # fmt: skip
        audit.record(conn, who, "discount", discount_id, "added", {"code": body.code})
    return _view(conn, _discount(conn, discount_id))


@router.put("/discounts/{discount_id}", summary="Change a discount code")
def put_discount(discount_id: str, body: DiscountIn, conn: Db, who: WriteKey) -> dict[str, Any]:
    _discount(conn, discount_id)
    _free(conn, body.code, discount_id)
    with transaction(conn):
        conn.execute(
            "UPDATE discounts SET code = ?, kind = ?, value = ?, products = ?, starts_on = ?, ends_on = ?, max_uses = ?, active = ? WHERE id = ?",
            (body.code, body.kind, body.value, json.dumps(body.products), body.starts_on and body.starts_on.isoformat(),
             body.ends_on and body.ends_on.isoformat(), body.max_uses, int(body.active), discount_id),
        )  # fmt: skip
        audit.record(conn, who, "discount", discount_id, "changed", {"code": body.code})
    return _view(conn, _discount(conn, discount_id))


@router.delete("/discounts/{discount_id}", status_code=204, summary="Delete a discount code")
def delete_discount(discount_id: str, conn: Db, who: WriteKey) -> Response:
    with transaction(conn):
        row = _discount(conn, discount_id)
        conn.execute("DELETE FROM discounts WHERE id = ?", (discount_id,))
        audit.record(conn, who, "discount", discount_id, "deleted", {"code": row["code"]})
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Worth a product


class GiftsIn(Strict):
    product_id: str
    count: Annotated[int, Field(ge=1, le=100)] = 1
    source: Literal["owner", "test"] = "owner"
    """`test` orders work like real ones, and are left out of the figures."""
    note: Annotated[str, Field(max_length=200)] = ""
    days: Annotated[int, Field(ge=1, le=3650)] = codes.OWNER_DAYS


@router.get("/gift-codes", summary="Gift codes: bought, and ones you've made")
def list_gifts(request: Request, conn: Db, _: ReadKey) -> dict[str, Any]:
    from ..store import home_url

    rows = conn.execute("SELECT * FROM gift_codes ORDER BY id DESC LIMIT 2000").fetchall()
    return {"data": [codes.gift_view(conn, r) for r in rows], "redeem": f"{home_url(request.app.state.settings, place_of(request))}/redeem",
            "today": clock.today(conn).isoformat()}  # fmt: skip


@router.post("/gift-codes", status_code=201, summary="Make codes that are worth a product, once each")
def make_gifts(body: GiftsIn, conn: Db, who: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        product = products.get(conn, body.product_id)
        made = [
            codes.make_gift(conn, product["id"], body.source, note=body.note, days=body.days) for _ in range(body.count)
        ]
        audit.record(conn, who, "gift", product["id"], "made", {"count": body.count, "note": body.note})
    return {"data": [codes.gift_view(conn, r) for r in made]}


@router.post("/gift-codes/{gift_id}/cancel", summary="Stop a gift code working")
def cancel_gift(gift_id: str, conn: Db, who: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        row = conn.execute("SELECT * FROM gift_codes WHERE id = ?", (gift_id,)).fetchone()
        if row is None:
            raise not_found("Gift code", gift_id)
        if row["used_order"]:
            raise ProblemError(409, "used", "It's been used already")
        conn.execute("UPDATE gift_codes SET cancelled_at = COALESCE(cancelled_at, ?) WHERE id = ?", (now(), gift_id))
        audit.record(conn, who, "gift", gift_id, "cancelled")
    fresh = conn.execute("SELECT * FROM gift_codes WHERE id = ?", (gift_id,)).fetchone()
    return codes.gift_view(conn, fresh)
