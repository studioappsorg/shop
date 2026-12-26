"""The cart and the checkout: a page at a time.

Something personalised is filled in on its own page, before it goes in the cart, so nobody has to
remember at the end what each thing was. The checkout is then only

    the questions for a thing        if they still haven't been answered (a gift code being used, or
                                     a cart left so long that what was typed has been deleted)
    your email and name
    check it all, and pay            with any code, and what has to be agreed to

Each page is an ordinary form. A cart's address is as good as a key to it, so nothing here needs a
sign-in; what's typed is sealed as it's saved, and goes after a week if it isn't paid for.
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
from starlette.datastructures import UploadFile

from .. import billing, codes, given, orders, paypal, products, questions, sealed, tenancy
from .. import cart as carts
from ..db import connect, now, transaction
from ..errors import ProblemError
from . import CART, MODE, C, home_url, origin_of, routes, slow_down


def remember(ctx: C, response: Response, cart_id: str) -> Response:
    response.set_cookie(
        CART, cart_id, max_age=30 * 86400, path=ctx.base or "/", httponly=True, samesite="lax",
        secure=ctx.settings.secure_cookies,
    )  # fmt: skip
    return response


# ---------------------------------------------------------------------------
# What makes it theirs

Files = dict[str, tuple[str, bytes]]
MOST_SENT = 100 << 20


async def _read(request: Request) -> tuple[dict[str, str], Files]:
    """A form's words and its pictures."""
    if int(request.headers.get("content-length") or 0) > MOST_SENT:
        raise ProblemError(413, "too-big", "That's too much at once", "Send smaller pictures: 20 MB each at most.")
    form: dict[str, str] = {}
    files: Files = {}
    async with request.form(max_files=12) as raw:
        for k, v in raw.multi_items():  # a picture sent already, then the empty box for another
            if isinstance(v, UploadFile):
                if v.filename:
                    files[str(k)] = (v.filename, await v.read(given.BIGGEST + 1))
            elif v or k not in form:
                form[str(k)] = str(v)[:6000]
    return form, files


def _asked(row: sqlite3.Row) -> list[questions.Question]:
    return [questions.Question(**q) for q in json.loads(row["questions"])]


class Filled:
    """What someone's told us about one thing: their answers, or who it's a gift for."""

    def __init__(self, ctx: C, asked: list[questions.Question], may_gift: bool, form: dict[str, str], files: Files) -> None:  # fmt: skip
        self.form, self.answers, self.gift = form, {}, None  # type: ignore[var-annotated]
        self.wrong: dict[str, str] = {}
        self.choose: dict[str, list[dict[str, Any]]] = {}
        if may_gift and form.get("for") == "gift":
            self.gift = {
                "to": " ".join(form.get("gift_to", "").split())[:100],
                "message": form.get("gift_message", "").strip()[:500],
            }
            return
        trouble = {}
        for q in asked:
            if q.kind == "picture" and q.key in files:
                try:
                    slow_down(ctx, "picture", 40, 60)
                    form[q.key] = given.keep(ctx.conn, *files[q.key])
                except ProblemError as exc:
                    form[q.key], trouble[q.key] = "", exc.title
        self.answers, self.wrong, self.choose = questions.read(ctx.settings, ctx.conn, asked, form)
        self.wrong |= trouble

    @property
    def good(self) -> bool:
        return not self.wrong and not self.choose


def safe_back(ctx: C, back: str) -> str:
    """Where to go once it's filled in: the cart page, or the page of the connected website they came
    from. Nowhere else."""
    if back == "cart":
        return back
    here = ctx.site["origin"] if ctx.site is not None else ""
    return back[:2000] if here and origin_of(back) == here else ""


def _return(ctx: C, back: str, cart_id: str) -> Response:
    """To the website's page, which opens its cart: the part after # tells it which."""
    if back and back != "cart":
        page, _, theirs = back.partition("#")
        return RedirectResponse(f"{page}#{theirs}.{cart_id}", 303)
    return ctx.go("/cart")


def pictures_kept(ctx: C, asked: list[questions.Question], form: dict[str, str]) -> dict[str, str]:
    """The names of the pictures sent already, so a form that comes back doesn't ask again."""
    found = {q.key: given.about(ctx.conn, form.get(q.key, "")) for q in asked if q.kind == "picture"}
    return {k: str(v["name"]) for k, v in found.items() if v}


@routes.get("/given/{token}")
def sent_picture(ctx: C, token: str) -> Response:
    """A picture a buyer sent, for them to see. Its name is as good as a key to it."""
    found = given.content(ctx.conn, token)
    if found is None:
        raise ProblemError(404, "not-found", "Not found")
    about, data = found
    return Response(data, media_type=about["type"], headers={"Cache-Control": "private, no-store", "Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"})  # fmt: skip


def own_cart(ctx: C) -> str:
    """This browser's cart, if it has one that isn't finished with."""
    row = ctx.conn.execute("SELECT id FROM carts WHERE id = ? AND order_id IS NULL", (ctx.cart_id,)).fetchone()
    return str(row["id"]) if row else ""


# ---------------------------------------------------------------------------
# The cart


@routes.post("/add")
async def add(ctx: C, request: Request) -> Response:
    form, files = await _read(request)
    return await run_in_threadpool(_add, ctx, form, files)


def _add(ctx: C, form: dict[str, str], files: Files) -> Response:
    from .pages import product_page

    product = products.get(ctx.conn, form.get("product", "")[:100])
    many = form.get("quantity", "1")
    quantity = min(max(int(many), 1), carts.MOST) if many.isdecimal() else 1
    back = safe_back(ctx, form.get("back", ""))
    asked = _asked(product)
    filled = None
    if asked:
        slow_down(ctx, "answers", 200, 60)
        filled = Filled(ctx, asked, bool(product["giftable"]), form, files)
        if not filled.good:
            return product_page(ctx, product["slug"], back, form, filled.wrong, filled.choose)
    with transaction(ctx.conn):
        cart_id = own_cart(ctx) or carts.make(ctx.conn, ctx.site["origin"] if ctx.site is not None else "")
        if filled is not None:
            carts.add_filled(ctx.conn, cart_id, product, quantity, filled.answers, filled.gift)
        else:
            carts.add(ctx.conn, cart_id, product, quantity)
    return remember(ctx, _return(ctx, back, cart_id), cart_id)


@routes.get("/cart")
def cart_page(ctx: C) -> Response:
    cart_id = own_cart(ctx)
    if not cart_id:
        return ctx.page("cart.html", t=None, items=[], gone=[], title="Your cart")
    cart = carts.get(ctx.conn, cart_id)
    ctx.from_site(cart["site"])
    gone = carts.drop_unavailable(ctx.conn, cart_id)
    t = carts.totals(ctx.conn, cart)
    items = carts.grouped(ctx.conn, t["lines"], ctx.base, private=True)
    return ctx.page("cart.html", t=t, items=items, gone=gone, cart_id=cart_id, title="Your cart")


@routes.post("/cart")
def change(
    ctx: C, product: Annotated[str, Form(max_length=100)], quantity: Annotated[int, Form(ge=0, le=99)],
    line: Annotated[str, Form(max_length=60)] = "",
) -> Response:  # fmt: skip
    cart_id = own_cart(ctx)
    if cart_id:
        with transaction(ctx.conn):
            if line:
                carts.set_line(ctx.conn, cart_id, line, quantity)
                return ctx.go("/cart")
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


def _names(cart: sqlite3.Row, lines: list[sqlite3.Row]) -> dict[str, str]:
    """The things that are asked about, by line. Two of the same are numbered."""
    may_gift = not cart["code"].startswith("gift:")
    asked = [r for r in lines if r["questions"] != "[]" or (r["giftable"] and may_gift)]
    many: dict[str, int] = {}
    names = {}
    for r in asked:
        many[r["product_id"]] = many.get(r["product_id"], 0) + 1
        same = sum(1 for x in asked if x["product_id"] == r["product_id"])
        names[r["id"]] = f"{r['name']} {many[r['product_id']]}" if same > 1 else r["name"]
    return names


def _steps(cart: sqlite3.Row, lines: list[sqlite3.Row], here: str = "") -> list[dict[str, Any]]:
    """What's left to do. Things filled in as they were added aren't steps."""
    names = _names(cart, lines)
    steps = [
        {"key": r["id"], "name": names[r["id"]], "path": f"item/{r['id']}", "done": bool(r["answers"] or r["gift"])}
        for r in lines
        if r["id"] in names and (r["id"] == here or not (r["answers"] or r["gift"]))
    ]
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
def item_page(ctx: C, cart_id: str, line_id: str, back: str = "") -> Response:
    cart, t = _open(ctx, cart_id)
    line = _line(ctx, t, line_id)
    response = _item_page(ctx, cart, t, line, {**_form_of(ctx, line), "back": safe_back(ctx, back)}, {}, {})
    return remember(ctx, response, cart_id)


def _form_of(ctx: C, line: sqlite3.Row) -> dict[str, str]:
    """What they answered before, as the form has it."""
    form: dict[str, str] = {}
    for key, value in (carts.answers(ctx.conn, line) or {}).items():
        if isinstance(value, dict) and "known" in value:
            form[key] = value["time"] or ""
            if not value["known"]:
                form[f"{key}_unknown"] = "1"
        elif isinstance(value, dict) and "picture" in value:
            form[key] = str(value["picture"])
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
    steps = _steps(cart, t["lines"], line["id"])
    name = _names(cart, t["lines"]).get(line["id"], line["name"])
    asked = _asked(line)
    return ctx.page(
        "item.html", 422 if wrong or choose else 200, cart=cart, steps=steps, here=line["id"], line=line, name=name,
        questions=asked, sent=pictures_kept(ctx, asked, form), back=form.get("back", ""), form=form, wrong=wrong, choose=choose,
        may_gift=bool(line["giftable"]) and not cart["code"].startswith("gift:"), title=name,
    )  # fmt: skip


@routes.post("/checkout/{cart_id}/item/{line_id}")
async def save_item(ctx: C, request: Request, cart_id: str, line_id: str) -> Response:
    form, files = await _read(request)
    return await run_in_threadpool(_save_item, ctx, cart_id, line_id, form, files)


def _save_item(ctx: C, cart_id: str, line_id: str, form: dict[str, str], files: Files) -> Response:
    slow_down(ctx, "answers", 200, 60)
    cart, t = _open(ctx, cart_id)
    line = _line(ctx, t, line_id)
    form["back"] = back = safe_back(ctx, form.get("back", ""))
    may_gift = bool(line["giftable"]) and not cart["code"].startswith("gift:")
    filled = Filled(ctx, _asked(line), may_gift, form, files)
    if not filled.good:
        return _item_page(ctx, cart, t, line, form, filled.wrong, filled.choose)
    gift = json.dumps(filled.gift) if filled.gift is not None else ""
    with transaction(ctx.conn):
        ctx.conn.execute(
            "UPDATE cart_items SET answers = ?, answered_at = ?, gift = ? WHERE id = ?",
            ("" if gift else sealed.seal(ctx.conn, filled.answers), now(), gift, line_id),
        )
        carts.touch(ctx.conn, cart_id)
    return _return(ctx, back, cart_id) if back else _next(ctx, cart_id)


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
    names = _names(cart, t["lines"])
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
