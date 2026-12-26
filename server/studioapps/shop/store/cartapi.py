"""The cart, for connected websites: small JSON answers, with no key.

Only websites connected in Settings may use it from a browser (CORS), and what it says is only what
anyone could see: names, prices and a cart whose long id the browser already has. Nothing about the
buyer is here; that's asked at the checkout, on the shop's own pages.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi.responses import JSONResponse, Response
from pydantic import Field

from .. import cart as carts
from .. import products
from ..db import transaction
from ..errors import ProblemError
from ..schemas import Strict
from . import C, Ctx, origin_of, routes, slow_down


class Line(Strict):
    product: Annotated[str, Field(min_length=1, max_length=100)]
    """Its web name or id."""
    quantity: Annotated[int, Field(ge=0, le=99)] = 1
    line: Annotated[str, Field(max_length=60)] = ""
    """One personalised thing in the cart, by its line."""


class NewCart(Strict):
    items: Annotated[list[Line], Field(max_length=40)] = []


def _allowed(ctx: Ctx) -> str:
    """The website asking, if it's one that's connected."""
    origin = origin_of(ctx.request.headers.get("origin", ""))
    if not origin:
        return ""
    row = ctx.conn.execute("SELECT origin FROM sites WHERE origin = ?", (origin,)).fetchone()
    return str(row["origin"]) if row else ""


def _answer(ctx: Ctx, data: Any, status: int = 200) -> Response:
    headers = {"Cache-Control": "no-store", "Vary": "Origin"}
    if origin := _allowed(ctx):
        headers["Access-Control-Allow-Origin"] = origin
    return JSONResponse(data, status, headers=headers)


def _safely(ctx: Ctx, work: Callable[[], Any], status: int = 200) -> Response:
    """What went wrong is said in the same way, so the website's script can read it."""
    try:
        return _answer(ctx, work(), status)
    except ProblemError as exc:
        return _answer(ctx, {"title": exc.title, "detail": exc.detail or "", "code": exc.slug}, exc.status)


@routes.options("/api/{rest:path}")
def preflight(ctx: C, rest: str) -> Response:
    headers = {"Vary": "Origin"}
    if origin := _allowed(ctx):
        headers |= {
            "Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "GET, POST, PUT",
            "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "3600",
        }  # fmt: skip
    return Response(status_code=204, headers=headers)


@routes.get("/api/products")
def prices(ctx: C, ids: str = "") -> Response:
    """Today's price and whether it can be bought, for products a page is showing."""
    found = {}
    for which in ids.split(",")[:100]:
        row = ctx.conn.execute(
            "SELECT * FROM products WHERE (slug = ? OR id = ?) AND status IN ('live', 'sold_out')", (which, which)
        ).fetchone()
        if row is not None:
            found[which] = {
                "price": row["price"],
                "price_text": ctx.money(row["price"]),
                "available": row["status"] == "live",
            }
    return _answer(ctx, {"data": found, "currency": ctx.currency})


@routes.post("/api/carts")
def new_cart(ctx: C, body: NewCart, lines: bool = False) -> Response:
    def work() -> dict[str, Any]:
        slow_down(ctx, "cart", 120, 60)
        with transaction(ctx.conn):
            cart_id = carts.make(ctx.conn, _allowed(ctx))
            for line in body.items:
                carts.add(ctx.conn, cart_id, products.get(ctx.conn, line.product), line.quantity)
        return carts.public(ctx.conn, cart_id, ctx.url, lines)

    return _safely(ctx, work, 201)


@routes.get("/api/carts/{cart_id}")
def read_cart(ctx: C, cart_id: str, lines: bool = False) -> Response:
    """With `lines`, each personalised thing is a line of its own."""
    return _safely(ctx, lambda: carts.public(ctx.conn, cart_id, ctx.url, lines))


@routes.post("/api/carts/{cart_id}/items")
def add_item(ctx: C, cart_id: str, body: Line, lines: bool = False) -> Response:
    """Add some more of a product."""
    return _safely(ctx, lambda: _change(ctx, cart_id, body, True, lines))


@routes.put("/api/carts/{cart_id}/items")
def set_item(ctx: C, cart_id: str, body: Line, lines: bool = False) -> Response:
    """How many of a product there should be. None takes it out."""
    return _safely(ctx, lambda: _change(ctx, cart_id, body, False, lines))


def _change(ctx: Ctx, cart_id: str, body: Line, more: bool, by_line: bool) -> dict[str, Any]:
    if carts.get(ctx.conn, cart_id)["order_id"]:
        raise ProblemError(404, "no-cart", "That cart has been paid for")
    with transaction(ctx.conn):
        if body.line and not more:
            carts.set_line(ctx.conn, cart_id, body.line, body.quantity)
        else:
            product = products.get(ctx.conn, body.product)
            (carts.add if more else carts.set_quantity)(ctx.conn, cart_id, product, body.quantity)
    return carts.public(ctx.conn, cart_id, ctx.url, by_line)
