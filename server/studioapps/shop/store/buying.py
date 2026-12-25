"""The cart and the checkout: a page at a time.

    the questions for each thing     only for products that have some
    your email and name
    check it all, and pay            with any code, and what has to be agreed to

Each page is an ordinary form. A cart's address is as good as a key to it, so nothing here needs a
sign-in; what's typed is sealed as it's saved, and goes after a day if it isn't paid for.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Annotated, Any

from fastapi import Form, Request
from fastapi.responses import RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from .. import billing, codes, orders, paypal, products, questions, sealed, tenancy
from .. import cart as carts
from ..db import connect, now, transaction
from ..errors import ProblemError
from . import CART, MODE, C, home_url, routes, slow_down


def remember(ctx: C, response: Response, cart_id: str) -> Response:
    response.set_cookie(
        CART, cart_id, max_age=30 * 86400, path=ctx.base or "/", httponly=True, samesite="lax",
        secure=ctx.settings.secure_cookies,
    )  # fmt: skip
    return response


def _own_cart(ctx: C) -> str:
    """This browser's cart, if it has one that isn't finished with."""
    row = ctx.conn.execute("SELECT id FROM carts WHERE id = ? AND order_id IS NULL", (ctx.cart_id,)).fetchone()
    return str(row["id"]) if row else ""


# ---------------------------------------------------------------------------
# The cart


@routes.post("/add")
def add(
    ctx: C, product: Annotated[str, Form(max_length=100)], quantity: Annotated[int, Form(ge=1, le=99)] = 1
) -> Response:
    with transaction(ctx.conn):
        cart_id = _own_cart(ctx) or carts.make(ctx.conn, ctx.site["origin"] if ctx.site is not None else "")
        carts.add(ctx.conn, cart_id, products.get(ctx.conn, product), quantity)
    return remember(ctx, ctx.go("/cart"), cart_id)


@routes.get("/cart")
def cart_page(ctx: C) -> Response:
    cart_id = _own_cart(ctx)
    if not cart_id:
        return ctx.page("cart.html", t=None, items=[], gone=[], title="Your cart")
    cart = carts.get(ctx.conn, cart_id)
    ctx.from_site(cart["site"])
    gone = carts.drop_unavailable(ctx.conn, cart_id)
    t = carts.totals(ctx.conn, cart)
    return ctx.page("cart.html", t=t, items=_grouped(ctx, t["lines"]), gone=gone, cart_id=cart_id, title="Your cart")


def _grouped(ctx: C, lines: list[sqlite3.Row]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for r in lines:
        if r["product_id"] in found:
            found[r["product_id"]]["quantity"] += r["quantity"]
            continue
        shown = products.pictures_of(ctx.conn, r["product_id"], ctx.base)[:1]
        found[r["product_id"]] = {"slug": r["slug"], "name": r["name"], "price": r["price"], "quantity": r["quantity"],
                                  "picture": shown[0] if shown else None}  # fmt: skip
    return list(found.values())


@routes.post("/cart")
def change(
    ctx: C, product: Annotated[str, Form(max_length=100)], quantity: Annotated[int, Form(ge=0, le=99)]
) -> Response:
    cart_id = _own_cart(ctx)
    if cart_id:
        with transaction(ctx.conn):
            carts.set_quantity(ctx.conn, cart_id, products.get(ctx.conn, product), quantity)
    return ctx.go("/cart")


# ---------------------------------------------------------------------------
# The checkout


def _open(ctx: C, cart_id: str) -> tuple[sqlite3.Row, dict[str, Any]]:
    cart = carts.get(ctx.conn, cart_id)
    ctx.from_site(cart["site"])
    if cart["order_id"]:
        raise ProblemError(409, "paid", "This has been paid for", "The email we sent has a link to your order.")
    if not cart["code"].startswith("gift:"):
        carts.drop_unavailable(ctx.conn, cart_id)
    t = carts.totals(ctx.conn, cart)
    if not t["lines"]:
        raise ProblemError(404, "empty", "Your cart is empty", "Choose something first.")
    return cart, t


def _steps(cart: sqlite3.Row, lines: list[sqlite3.Row]) -> list[dict[str, Any]]:
    may_gift = not cart["code"].startswith("gift:")
    asked = [r for r in lines if r["questions"] != "[]" or (r["giftable"] and may_gift)]
    many: dict[str, int] = {}
    steps = []
    for r in asked:
        many[r["product_id"]] = many.get(r["product_id"], 0) + 1
        same = sum(1 for x in asked if x["product_id"] == r["product_id"])
        name = f"{r['name']} {many[r['product_id']]}" if same > 1 else r["name"]
        steps.append({"key": r["id"], "name": name, "path": f"item/{r['id']}", "done": bool(r["answers"] or r["gift"])})
    steps.append({"key": "you", "name": "About you", "path": "you", "done": bool(cart["email"])})
    steps.append({"key": "pay", "name": "Check and pay", "path": "pay", "done": False})
    return steps


@routes.get("/checkout/{cart_id}")
def checkout(ctx: C, cart_id: str, mode: str = "") -> Response:
    """On to the first thing that isn't done. `mode`: the website's visitor had chosen light or dark."""
    cart, t = _open(ctx, cart_id)
    step = next(s for s in _steps(cart, t["lines"]) if not s["done"])
    response = remember(ctx, ctx.go(f"/checkout/{cart_id}/{step['path']}"), cart_id)
    if mode in ("light", "dark"):
        response.set_cookie(MODE, mode, max_age=30 * 86400, path=ctx.base or "/", samesite="lax", secure=ctx.settings.secure_cookies)  # fmt: skip
    return response


def _next(ctx: C, cart_id: str) -> Response:
    """The next step after this one that isn't done, or checking and paying."""
    cart = carts.get(ctx.conn, cart_id)
    steps = _steps(cart, carts.lines(ctx.conn, cart_id))
    step = next(s for s in steps if not s["done"])
    return ctx.go(f"/checkout/{cart_id}/{step['path']}")


def _line(ctx: C, t: dict[str, Any], line_id: str) -> sqlite3.Row:
    found: sqlite3.Row | None = next((r for r in t["lines"] if r["id"] == line_id), None)
    if found is None:
        raise ProblemError(404, "not-found", "That isn't in your cart any more")
    return found


@routes.get("/checkout/{cart_id}/item/{line_id}")
def item_page(ctx: C, cart_id: str, line_id: str) -> Response:
    cart, t = _open(ctx, cart_id)
    line = _line(ctx, t, line_id)
    return _item_page(ctx, cart, t, line, _form_of(ctx, line), {}, {})


def _form_of(ctx: C, line: sqlite3.Row) -> dict[str, str]:
    """What they answered before, as the form has it."""
    form: dict[str, str] = {}
    for key, value in (carts.answers(ctx.conn, line) or {}).items():
        if isinstance(value, dict) and "known" in value:
            form[key] = value["time"] or ""
            if not value["known"]:
                form[f"{key}_unknown"] = "1"
        elif isinstance(value, dict):
            form[key] = value.get("label", "")
            if value.get("found") is False:
                form[f"{key}_as_typed"] = value["label"]
        elif isinstance(value, bool):
            form[key] = "1" if value else ""
        else:
            form[key] = str(value)
    gift = carts.gift_of(line)
    if gift:
        form |= {"for": "gift", "gift_to": gift.get("to", ""), "gift_message": gift.get("message", "")}
    return form


def _item_page(
    ctx: C, cart: sqlite3.Row, t: dict[str, Any], line: sqlite3.Row, form: dict[str, str], wrong: dict[str, str],
    choose: dict[str, list[dict[str, Any]]],
) -> Response:  # fmt: skip
    steps = _steps(cart, t["lines"])
    name = next(s["name"] for s in steps if s["key"] == line["id"])
    return ctx.page(
        "item.html", 422 if wrong or choose else 200, cart=cart, steps=steps, here=line["id"], line=line, name=name,
        questions=[questions.Question(**q) for q in json.loads(line["questions"])], form=form, wrong=wrong, choose=choose,
        may_gift=bool(line["giftable"]) and not cart["code"].startswith("gift:"), title=name,
    )  # fmt: skip


@routes.post("/checkout/{cart_id}/item/{line_id}")
async def save_item(ctx: C, request: Request, cart_id: str, line_id: str) -> Response:
    raw = await request.form()
    form = {str(k): str(v)[:6000] for k, v in raw.items() if isinstance(v, str)}
    return await run_in_threadpool(_save_item, ctx, cart_id, line_id, form)


def _save_item(ctx: C, cart_id: str, line_id: str, form: dict[str, str]) -> Response:
    slow_down(ctx, "answers", 200, 60)
    cart, t = _open(ctx, cart_id)
    line = _line(ctx, t, line_id)
    asked = [questions.Question(**q) for q in json.loads(line["questions"])]
    if form.get("for") == "gift" and line["giftable"] and not cart["code"].startswith("gift:"):
        gift = {
            "to": " ".join(form.get("gift_to", "").split())[:100],
            "message": form.get("gift_message", "").strip()[:500],
        }
        with transaction(ctx.conn):
            ctx.conn.execute(
                "UPDATE cart_items SET gift = ?, answers = '', answered_at = NULL WHERE id = ?",
                (json.dumps(gift), line_id),
            )
            carts.touch(ctx.conn, cart_id)
        return _next(ctx, cart_id)
    answers, wrong, choose = questions.read(ctx.settings, asked, form)
    if wrong or choose:
        return _item_page(ctx, cart, t, line, form, wrong, choose)
    with transaction(ctx.conn):
        ctx.conn.execute(
            "UPDATE cart_items SET answers = ?, answered_at = ?, gift = '' WHERE id = ?",
            (sealed.seal(ctx.conn, answers), now(), line_id),
        )
        carts.touch(ctx.conn, cart_id)
    return _next(ctx, cart_id)


@routes.get("/checkout/{cart_id}/you")
def you_page(ctx: C, cart_id: str) -> Response:
    cart, t = _open(ctx, cart_id)
    return ctx.page("you.html", cart=cart, steps=_steps(cart, t["lines"]), here="you", email=cart["email"], name=cart["name"], wrong={}, title="About you")  # fmt: skip


@routes.post("/checkout/{cart_id}/you")
def save_you(
    ctx: C,
    cart_id: str,
    email: Annotated[str, Form(max_length=254)] = "",
    name: Annotated[str, Form(max_length=200)] = "",
) -> Response:
    cart, t = _open(ctx, cart_id)
    email, name = email.strip().lower(), " ".join(name.split())
    wrong = {}
    if not re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;.]+", email):
        wrong["email"] = "Put in your email address: it's where we send your order."
    if not name:
        wrong["name"] = "Put in your name."
    if wrong:
        return ctx.page("you.html", 422, cart=cart, steps=_steps(cart, t["lines"]), here="you", email=email, name=name, wrong=wrong, title="About you")  # fmt: skip
    with transaction(ctx.conn):
        ctx.conn.execute("UPDATE carts SET email = ?, name = ? WHERE id = ?", (email, name, cart_id))
        carts.touch(ctx.conn, cart_id)
    return _next(ctx, cart_id)


def _terms(ctx: C, lines: list[sqlite3.Row]) -> list[dict[str, str]]:
    """What has to be agreed to, once each."""
    found: list[dict[str, str]] = []
    for r in lines:
        for s in products.sections_of(ctx.conn, r["product_id"]):
            if s["agree"] and s["kind"] == "text" and not products.is_blank(s):
                words = {"title": s["title"], "body": s["content"]["body"]}
                if words not in found:
                    found.append(words)
    return found


def _pay_page(ctx: C, cart: sqlite3.Row, t: dict[str, Any], wrong: str = "", status: int = 200) -> Response:
    lines = []
    names = {s["key"]: s["name"] for s in _steps(cart, t["lines"])}
    for r, amount in zip(t["lines"], t["amounts"], strict=True):
        lines.append({
            "row": r, "amount": amount, "name": names.get(r["id"], r["name"]), "gift": carts.gift_of(r) if r["gift"] else None,
            "answers": questions.shown(json.loads(r["questions"]), carts.answers(ctx.conn, r)) if not r["gift"] else [],
            "changed": r["price"] != r["seen_price"], "asks": r["id"] in names,
        })  # fmt: skip
    return ctx.page(
        "pay.html", status, cart=cart, steps=_steps(cart, t["lines"]), here="pay", t=t, lines=lines, terms=_terms(ctx, t["lines"]),
        card=billing.ready(ctx.conn), paypal=paypal.takes(ctx.conn, t["total"], t["currency"]), wrong=wrong, title="Check and pay",
    )  # fmt: skip


@routes.get("/checkout/{cart_id}/pay")
def pay_page(ctx: C, cart_id: str, said: str = "") -> Response:
    cart, t = _open(ctx, cart_id)
    if any(carts.needs_answers(r) for r in t["lines"]) or not cart["email"]:
        return ctx.go(f"/checkout/{cart_id}")
    return _pay_page(ctx, cart, t, "The payment didn't go through. You haven't been charged. Try again, or pay another way." if said == "refused" else "")  # fmt: skip


@routes.post("/checkout/{cart_id}/code")
def use_code(ctx: C, cart_id: str, code: Annotated[str, Form(max_length=60)] = "", remove: Annotated[str, Form()] = "") -> Response:  # fmt: skip
    slow_down(ctx, "code", 20, 60)
    cart, t = _open(ctx, cart_id)
    wrong, saved = "", ""
    if not remove and code.strip():
        gift, _ = codes.gift(ctx.conn, code)
        if gift is not None:
            if any(r["product_id"] == gift["product_id"] and not r["gift"] for r in t["lines"]):
                saved = f"gift:{gift['code']}"
            else:
                wrong = (
                    f"That code is for {products.get(ctx.conn, gift['product_id'])['name']}, which isn't in your cart."
                )
        else:
            row, wrong = codes.discount(ctx.conn, code, cart_id)
            if row is not None:
                saved = f"off:{row['code']}"
                if not codes.off(row, [(r["product_id"], a) for r, a in zip(t["lines"], t["amounts"], strict=True)]):
                    wrong, saved = "That code isn't for anything in your cart.", ""
    with transaction(ctx.conn):
        ctx.conn.execute("UPDATE carts SET code = ? WHERE id = ?", (saved, cart_id))
    if wrong:
        cart, t = _open(ctx, cart_id)
        return _pay_page(ctx, cart, t, wrong, 422)
    return ctx.go(f"/checkout/{cart_id}/pay")


@routes.post("/checkout/{cart_id}/pay")
async def pay(ctx: C, request: Request, cart_id: str) -> Response:
    raw = await request.form()
    return await run_in_threadpool(_pay, ctx, cart_id, {str(k): str(v) for k, v in raw.items() if isinstance(v, str)})


def _pay(ctx: C, cart_id: str, form: dict[str, str]) -> Response:
    slow_down(ctx, "pay", 30, 60)
    cart, t = _open(ctx, cart_id)
    if any(carts.needs_answers(r) for r in t["lines"]) or not cart["email"]:
        return ctx.go(f"/checkout/{cart_id}")
    terms = _terms(ctx, t["lines"])
    if any(not form.get(f"agree_{n}") for n in range(len(terms))):
        return _pay_page(ctx, cart, t, "Tick the box to say you agree, then pay.", 422)
    if t["code_trouble"]:
        with transaction(ctx.conn):
            ctx.conn.execute("UPDATE carts SET code = '' WHERE id = ?", (cart_id,))
        cart, fresh = _open(ctx, cart_id)
        return _pay_page(ctx, cart, fresh, f"{t['code_trouble']} The total has changed.", 409)
    if form.get("total") != str(t["total"]):  # something changed while they were looking
        return _pay_page(ctx, cart, t, "The total has changed since you opened this page. Check it, then pay.", 409)
    how = "free" if t["total"] == 0 else form.get("with", "")
    if how not in ("free", "stripe", "paypal"):
        return _pay_page(ctx, cart, t, "Choose how to pay.", 422)
    with transaction(ctx.conn):
        order = orders.start(ctx.conn, cart, how, terms)
    if how == "free":
        with transaction(ctx.conn):
            orders.paid(ctx.at, order["id"], "", 0, order["currency"])
        return ctx.go(f"/thanks/{order['id']}")
    if how == "paypal":
        return RedirectResponse(paypal.start(ctx.conn, order, ctx.url), 303)
    return RedirectResponse(billing.start(ctx.conn, order, ctx.url, ctx.where.account_id), 303)


# ---------------------------------------------------------------------------
# What Stripe and PayPal report


@routes.post("/stripe/webhook")
async def stripe_webhook(ctx: C, request: Request) -> Response:
    payload = await request.body()
    secret = billing.stripe_settings(ctx.conn).webhook_secret
    if not billing.check_signature(payload, request.headers.get("stripe-signature", ""), secret):
        return Response("Bad signature", 400)
    await run_in_threadpool(billing.hear, ctx.at, billing.parse(payload))
    return Response(status_code=204)


@routes.post("/stripe/connect")
async def stripe_connect(ctx: C, request: Request) -> Response:
    """Hosted: Stripe reports every connected business's payments to this one address. Its signature
    says it's Stripe, and the report says whose it is; whose address it came to doesn't matter."""
    payload = await request.body()
    secret = os.environ.get("SHOP_STRIPE_CONNECT_SECRET", "")
    if not billing.check_signature(payload, request.headers.get("stripe-signature", ""), secret):
        return Response("Bad signature", 400)
    event = billing.parse(payload)
    row = ctx.main.execute(
        "SELECT account_id FROM stripe_accounts WHERE connected_id = ?", (event.get("account", ""),)
    ).fetchone()
    if row is not None:
        await run_in_threadpool(_hear_for, ctx, row["account_id"], event)
    return Response(status_code=204)


def _hear_for(ctx: C, account_id: str, event: dict[str, Any]) -> None:
    where = tenancy.place(ctx.settings, account_id)
    conn = connect(where.database_path)
    try:
        business = tenancy.get(ctx.main, account_id)["name"] or "Shop"
        if event.get("type") == "account.updated":
            billing.refresh(conn)
        else:
            billing.hear(orders.At(conn, business, home_url(ctx.settings, where), where.app_url), event)
    finally:
        conn.close()


@routes.post("/paypal/webhook")
async def paypal_webhook(ctx: C, request: Request) -> Response:
    return await run_in_threadpool(_paypal_hear, ctx, dict(request.headers), await request.body())


def _paypal_hear(ctx: C, given: dict[str, str], payload: bytes) -> Response:
    try:
        event = paypal.genuine(paypal.paypal_settings(ctx.conn), given, payload)
        if event is None:
            return Response("Not from PayPal", 400)
        paypal.hear(ctx.at, event)
    except paypal.PayPalError:
        return Response("Try again", 503)
    return Response(status_code=204)
