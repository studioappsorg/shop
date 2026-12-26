"""Looking round the shop, and what a buyer sees afterwards: their order, downloads and gift cards."""

from __future__ import annotations

import json
import sqlite3
from typing import Annotated, Any

from fastapi import Form
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from .. import billing, codes, emails, orders, paypal, pictures, places, products, storage
from ..db import transaction
from ..errors import ProblemError
from ..questions import Question
from . import CART, C, origin_of, routes, slow_down


def _shown(ctx: C, slug: str) -> tuple[sqlite3.Row, dict[str, Any]]:
    row = ctx.conn.execute(
        "SELECT * FROM products WHERE slug = ? AND status IN ('live', 'sold_out')", (slug,)
    ).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "That isn't for sale", "It may have been taken off sale.")
    return row, products.public(ctx.conn, row, ctx.base)


@routes.get("")
@routes.get("/")
def home(ctx: C, category: str = "") -> Response:
    rows = products.on_sale(ctx.conn, category)
    return ctx.page(
        "home.html", products=[products.brief(ctx.conn, r, ctx.base) for r in rows], category=category,
        categories=products.categories(ctx.conn),
    )  # fmt: skip


@routes.get("/p/{slug}")
def product(ctx: C, slug: str, back: str = "", cart: str = "") -> Response:
    """`back`: a website's page they'll go back to once it's filled in. `cart`: that website's cart,
    which counts only when the website itself sent them, so a link in an email can't slip someone
    into another person's cart."""
    from .buying import remember, safe_back

    back = safe_back(ctx, back)
    response = product_page(ctx, slug, back)
    if back and cart and ctx.site is not None and origin_of(ctx.request.headers.get("referer", "")) == ctx.site["origin"]:  # fmt: skip
        if ctx.conn.execute("SELECT 1 FROM carts WHERE id = ? AND order_id IS NULL", (cart,)).fetchone():
            remember(ctx, response, cart)
    return response


def product_page(
    ctx: C, slug: str, back: str = "", form: dict[str, str] | None = None, wrong: dict[str, str] | None = None,
    choose: dict[str, list[dict[str, Any]]] | None = None,
) -> Response:  # fmt: skip
    """A product. Something personalised has its questions beside Add to cart; someone who's just come
    from its page on a website gets only those."""
    from .buying import pictures_kept

    row, shown = _shown(ctx, slug)
    asked = [Question(**q) for q in json.loads(row["questions"])]
    form = form or {}
    return ctx.page(
        "personal.html" if back and asked else "product.html", 422 if wrong or choose else 200, p=shown, title=shown["name"],
        questions=asked, form=form, wrong=wrong or {}, choose=choose or {}, sent=pictures_kept(ctx, asked, form), back=back,
    )  # fmt: skip


@routes.get("/pic/{picture_id}/{name}")
def picture(ctx: C, picture_id: str, name: str) -> Response:
    width = name.removesuffix(".webp")
    found = pictures.path(ctx.where, picture_id, int(width)) if width.isdigit() else None
    if found is None:
        raise ProblemError(404, "not-found", "Not found")
    return FileResponse(
        found, media_type="image/webp",
        headers={"Cache-Control": "public, max-age=31536000, immutable", "Access-Control-Allow-Origin": "*"},
    )  # fmt: skip


@routes.get("/pic/{picture_id}")
def picture_in_writing(ctx: C, picture_id: str) -> Response:
    row = ctx.conn.execute("SELECT width FROM pictures WHERE id = ?", (picture_id,)).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "Not found")
    return picture(ctx, picture_id, f"{row['width']}.webp")


def _send(ctx: C, f: sqlite3.Row, inline: bool = False) -> Response:
    return RedirectResponse(storage.link(ctx.conn, f, ctx.base, inline), 303, headers={"Cache-Control": "no-store"})


@routes.get("/file/{file_id}")
def open_file(ctx: C, file_id: str) -> Response:
    """A file in a product's information (a size guide, a sample): anyone may have it."""
    f = ctx.conn.execute("SELECT * FROM files WHERE id = ? AND ready = 1 AND item_id IS NULL", (file_id,)).fetchone()
    if f is not None:
        for row in products.on_sale(ctx.conn):
            for s in products.sections_of(ctx.conn, row["id"]):
                if s["kind"] == "files" and file_id in (s["content"].get("files") or []):
                    return _send(ctx, f, inline=True)
    raise ProblemError(404, "not-found", "No such file")


@routes.get("/f/{token}")
def stored(ctx: C, token: str) -> Response:
    """A file kept on this server, by a link that works for 15 minutes."""
    try:
        good = storage.check_link(ctx.conn, token)
    except ValueError:
        good = None
    f = ctx.conn.execute("SELECT * FROM files WHERE id = ? AND ready = 1", (good[0],)).fetchone() if good else None
    if good is None or f is None or f["storage"] != "local":
        raise ProblemError(404, "not-found", "That link has run out", "Go back to your order and press Download again.")
    path = storage.local_path(ctx.where, f["key"])
    if not path.is_file():
        raise ProblemError(404, "not-found", "No such file")
    return FileResponse(
        path, media_type=f["content_type"],
        headers={"Cache-Control": "no-store", "Content-Disposition": storage.disposition(f["filename"], good[1]),
                 "Content-Security-Policy": "sandbox"},
    )  # fmt: skip


@routes.get("/places")
def find_places(ctx: C, q: str = "") -> Response:
    slow_down(ctx, "places", 600, 60)
    return JSONResponse(
        {"data": places.find(ctx.settings, q[:100])}, headers={"Cache-Control": "private, max-age=3600"}
    )


# ---------------------------------------------------------------------------
# After paying


@routes.get("/thanks/{order_id}")
def thanks(ctx: C, order_id: str) -> Response:
    """Back from paying. Being here proves nothing: Stripe or PayPal is asked."""
    slow_down(ctx, "thanks", 60, 60)
    order = orders.get(ctx.conn, order_id)
    ctx.from_site(order["site"])
    if not order["paid_at"] and order["status"] in ("started", "pending"):
        try:
            if order["provider"] == "paypal":
                paypal.finish(ctx.at, order)
            elif order["provider"] == "stripe":
                billing.finish(ctx.at, order)
        except (billing.StripeError, paypal.PayPalError):
            pass  # it's asked again every few minutes
        order = orders.get(ctx.conn, order_id)
    if order["paid_at"] and order["cart_id"] and ctx.cart_id == order["cart_id"]:
        # The browser that paid goes straight to the order.
        with transaction(ctx.conn):
            link = orders.make_link(ctx.at, order_id)
        response: Response = ctx.go(f"/order/{link.rpartition('/')[2]}?new=1")
        response.delete_cookie(CART, path=ctx.base or "/")
        return response
    if order["status"] == "failed" or (order["status"] == "started" and order["provider"] == "paypal"):
        return ctx.go(f"/checkout/{order['cart_id']}/pay?said=refused")
    email = order["email"]
    hidden = f"{email[:1]}…{email[email.find('@') - 1 :]}" if "@" in email else ""
    return ctx.page("thanks.html", order=order, email=hidden, title="Thank you")


def _gifts(ctx: C, item: sqlite3.Row) -> list[dict[str, Any]]:
    rows = ctx.conn.execute("SELECT * FROM gift_codes WHERE from_item = ? ORDER BY id", (item["id"],)).fetchall()
    return [codes.gift_view(ctx.conn, r) for r in rows]


@routes.get("/order/{token}")
def order_page(ctx: C, token: str, new: str = "", sent: str = "") -> Response:
    order, works = orders.by_link(ctx.conn, token)
    ctx.from_site(order["site"])
    if not works:
        return ctx.page("oldlink.html", token=token, sent=bool(sent), title="Your order")
    items = []
    for i in orders.items_of(ctx.conn, order["id"]):
        items.append({
            "row": i, "next": emails.next_words(i), "files": orders.files_for(ctx.conn, order, i),
            "gifts": _gifts(ctx, i) if i["gift"] else [],
        })  # fmt: skip
    return ctx.page(
        "order.html", order=order, items=items, token=token, new=bool(new), title=f"Order {order['number']}"
    )


@routes.post("/order/{token}/link")
def new_link(ctx: C, token: str) -> Response:
    slow_down(ctx, "link", 5, 60)
    order, _ = orders.by_link(ctx.conn, token)
    orders.fresh_link(ctx.at, order)
    return ctx.go(f"/order/{token}?sent=1")


@routes.get("/order/{token}/file/{file_id}")
def download(ctx: C, token: str, file_id: str) -> Response:
    order, works = orders.by_link(ctx.conn, token)
    if not works:
        return ctx.go(f"/order/{token}")
    for i in orders.items_of(ctx.conn, order["id"]):
        for f in orders.files_for(ctx.conn, order, i):
            if f["id"] == file_id:
                return _send(ctx, f)
    raise ProblemError(404, "not-found", "That isn't there any more", "Get in touch if you need it.")


@routes.get("/order/{token}/gift/{gift_id}")
def gift_card(ctx: C, token: str, gift_id: str) -> Response:
    order, works = orders.by_link(ctx.conn, token)
    ctx.from_site(order["site"])
    row = ctx.conn.execute(
        "SELECT g.*, p.name AS product, p.slug FROM gift_codes g JOIN order_items i ON i.id = g.from_item"
        " JOIN products p ON p.id = g.product_id WHERE g.id = ? AND i.order_id = ?",
        (gift_id, order["id"]),
    ).fetchone()
    if row is None or not works:
        return ctx.go(f"/order/{token}")
    shown = products.pictures_of(ctx.conn, row["product_id"], ctx.base)[:1]
    return ctx.page(
        "giftcard.html", gift=row, picture=shown[0] if shown else None, title="Gift card", name=json.dumps(row["code"])
    )


@routes.get("/redeem")
def redeem_page(ctx: C, code: str = "") -> Response:
    return ctx.page("redeem.html", code=code[:40], wrong="", title="Use a gift code")


@routes.post("/redeem")
def redeem(ctx: C, code: Annotated[str, Form(max_length=60)] = "") -> Response:
    from .. import cart as carts
    from .buying import remember

    slow_down(ctx, "code", 20, 60)
    gift, wrong = codes.gift(ctx.conn, code)
    if gift is None:
        return ctx.page("redeem.html", 422, code=code, wrong=wrong, title="Use a gift code")
    with transaction(ctx.conn):
        product = products.get(ctx.conn, gift["product_id"])
        cart_id = carts.make(ctx.conn)
        # A code keeps working for its product even once that's off sale.
        carts.put(ctx.conn, cart_id, product, 1)
        ctx.conn.execute("UPDATE carts SET code = ? WHERE id = ?", (f"gift:{gift['code']}", cart_id))
    return remember(ctx, ctx.go(f"/checkout/{cart_id}"), cart_id)
