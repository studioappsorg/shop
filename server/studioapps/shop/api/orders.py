"""/api/v1/orders: what's been bought, what they told you, and sending it."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Request, Response, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import Field

from .. import audit, codes, emails, given, orders, questions, sealed, storage, summary
from ..db import transaction
from ..deps import Db, MainDb, OwnerKey, ReadKey, WriteKey, place_of
from ..errors import ProblemError, not_found
from ..orders import At
from ..schemas import Strict
from .settings import store

router = APIRouter(tags=["Orders"])
PAGE = 50


def at_of(request: Request, conn: sqlite3.Connection, main: sqlite3.Connection) -> At:
    from .. import tenancy
    from ..store import home_url

    where = place_of(request)
    name = tenancy.get(main, where.account_id)["name"] or "Shop"
    return At(conn, name, home_url(request.app.state.settings, where), where.app_url)


def _row(conn: sqlite3.Connection, o: sqlite3.Row) -> dict[str, Any]:
    return {
        **{k: o[k] for k in ("id", "number", "status", "email", "name", "total", "currency", "refunded", "provider", "created_at", "paid_at")},
        "test": bool(o["test"]),
        "items": [
            {"id": i["id"], "name": i["name"], "quantity": i["quantity"], "status": i["status"], "delivery": i["delivery"],
             "gift": bool(i["gift"]), "check_place": bool(i["check_place"]), "trouble": i["trouble"]}
            for i in orders.items_of(conn, o["id"])
        ],
    }  # fmt: skip


@router.get("/orders", summary="Orders, newest first")
def list_orders(
    conn: Db, _: ReadKey, view: Literal["todo", "all"] = "all", q: Annotated[str, Field(max_length=100)] = "", page: Annotated[int, Field(ge=1)] = 1,
) -> dict[str, Any]:  # fmt: skip
    where, args = "o.paid_at IS NOT NULL OR o.status = 'pending'", []
    where = f"({where})"
    if view == "todo":
        where += f" AND EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.id AND {summary.TO_DO})"
    if words := q.strip():
        like = "%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where += (
            " AND (CAST(o.number AS TEXT) = ? OR o.email LIKE ? ESCAPE '\\' OR o.name LIKE ? ESCAPE '\\'"
            " OR EXISTS (SELECT 1 FROM order_items i WHERE i.order_id = o.id AND i.name LIKE ? ESCAPE '\\'))"
        )
        args = [words.lstrip("#"), like, like, like]
    count = conn.execute(f"SELECT COUNT(*) FROM orders o WHERE {where}", args).fetchone()[0]
    way = "ASC" if view == "todo" else "DESC"  # whoever's waited longest first
    rows = conn.execute(
        f"SELECT o.* FROM orders o WHERE {where} ORDER BY COALESCE(o.paid_at, o.created_at) {way}, o.id {way} LIMIT ? OFFSET ?",
        [*args, PAGE, (page - 1) * PAGE],
    ).fetchall()
    return {"data": [_row(conn, r) for r in rows], "count": count, "page": page, "per_page": PAGE}


def full(conn: sqlite3.Connection, o: sqlite3.Row) -> dict[str, Any]:
    items = []
    for i in orders.items_of(conn, o["id"]):
        asked = json.loads(i["questions"])
        given = sealed.unseal(conn, i["answers"])
        gifts = conn.execute("SELECT * FROM gift_codes WHERE from_item = ? ORDER BY id", (i["id"],)).fetchall()
        files = conn.execute("SELECT * FROM files WHERE item_id = ? AND ready = 1 ORDER BY id", (i["id"],)).fetchall()
        items.append({
            **{k: i[k] for k in ("id", "product_id", "slug", "name", "price", "quantity", "paid", "delivery", "member_product", "status",
                                 "trouble", "answers_gone", "ready_at", "delivered_at")},
            "check_place": bool(i["check_place"]), "gift": json.loads(i["gift"]) if i["gift"] else None,
            "gifts": [codes.gift_view(conn, g) for g in gifts], "questions": asked, "answers": questions.shown(asked, given),
            "answers_text": emails.answers_text(conn, i) if given else "",
            "files": [{k: f[k] for k in ("id", "title", "filename", "size", "created_at")} for f in files],
        })  # fmt: skip
    return {
        **_row(conn, o), **{k: o[k] for k in ("subtotal", "discount", "tax", "tax_name", "code", "site", "payment", "invoice_url", "completed_at")},
        "items": items,
        "agreements": [dict(a) for a in conn.execute("SELECT title, body, agreed_at FROM agreements WHERE order_id = ?", (o["id"],))],
        "history": [dict(h) for h in conn.execute("SELECT id, words, by_name, at FROM order_events WHERE order_id = ? ORDER BY id DESC", (o["id"],))],
        "sent": [
            {**dict(m), "app": m["app"] or "webhook"}
            for m in conn.execute(
                "SELECT o.id, o.event, o.status, o.attempts, o.last_error, o.created_at, w.app, w.url FROM outgoing o"
                " JOIN webhooks w ON w.id = o.webhook_id WHERE o.about = ? OR o.about IN (SELECT id FROM order_items WHERE order_id = ?)"
                " ORDER BY o.id DESC",
                (o["id"], o["id"]),
            )
        ],
    }  # fmt: skip


@router.get("/orders/{order_id}", summary="One order, with what they told you")
def read_order(order_id: str, conn: Db, who: ReadKey) -> dict[str, Any]:
    o = orders.get(conn, order_id)
    if any(i["answers"] for i in orders.items_of(conn, order_id)):
        with transaction(conn):  # private details: who's looked is kept
            audit.record(conn, who, "order", order_id, "answers seen")
    return full(conn, o)


class RefundIn(Strict):
    items: list[str] = []
    """Which items. None named: all of them."""


@router.post("/orders/{order_id}/refund", summary="Give the money back, for some items or all")
def refund(order_id: str, body: RefundIn, request: Request, conn: Db, main: MainDb, who: WriteKey) -> dict[str, Any]:
    if not who.is_owner and not store(conn).users_refund:
        raise ProblemError(403, "owners-only", "Only owners can refund", "Ask an owner of this account.")
    orders.refund(at_of(request, conn, main), orders.get(conn, order_id), body.items, who)
    return full(conn, orders.get(conn, order_id))


@router.post("/orders/{order_id}/link", status_code=204, summary="Email the buyer a new link")
def send_link(order_id: str, request: Request, conn: Db, main: MainDb, who: WriteKey) -> Response:
    o = orders.get(conn, order_id)
    if not o["paid_at"] or not o["email"]:
        raise ProblemError(409, "no-buyer", "There's nobody to send it to")
    orders.fresh_link(at_of(request, conn, main), o)
    with transaction(conn):
        orders.note(conn, order_id, "Emailed the buyer a new link", who)
    return Response(status_code=204)


@router.post("/orders/{order_id}/forget", summary="Delete who the buyer was and what they told you")
def forget(order_id: str, request: Request, conn: Db, who: OwnerKey) -> dict[str, Any]:
    """The amounts stay, for the books."""
    o = orders.get(conn, order_id)
    if any(i["status"] in orders.OPEN for i in orders.items_of(conn, order_id)) and o["status"] == "paid":
        raise ProblemError(
            409, "not-finished", "This order isn't finished", "Send what's waiting, or refund it, first."
        )
    orders.forget(conn, place_of(request), order_id)
    with transaction(conn):
        orders.note(conn, order_id, "Deleted the buyer's details", who)
    return full(conn, orders.get(conn, order_id))


class InvoiceIn(Strict):
    invoice_url: Annotated[str, Field(max_length=1000, pattern=r"^(https://\S+)?$")]


@router.put("/orders/{order_id}/invoice", status_code=204, summary="Link an order's invoice")
def link_invoice(order_id: str, body: InvoiceIn, conn: Db, _: WriteKey) -> Response:
    """For an accounting app that makes it later, rather than in answer to the sale."""
    with transaction(conn):
        orders.get(conn, order_id)
        conn.execute("UPDATE orders SET invoice_url = ? WHERE id = ?", (body.invoice_url, order_id))
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# One item: its file, and how it's going


def _answers(conn: sqlite3.Connection, item_id: str) -> dict[str, Any]:
    return sealed.unseal(conn, orders.item(conn, item_id)["answers"]) or {}


@router.get("/items/{item_id}", summary="One ordered item, with the buyer's answers")
def read_item(item_id: str, request: Request, conn: Db, who: ReadKey) -> dict[str, Any]:
    """For whatever makes it."""
    i = orders.item(conn, item_id)
    o = orders.get(conn, i["order_id"])
    with transaction(conn):
        audit.record(conn, who, "order", o["id"], "answers seen")
    return {
        "order": {"id": o["id"], "number": o["number"]}, "person": {"email": o["email"], "name": o["name"]},
        "item": orders.item_data(i, o["currency"]), "status": i["status"],
        "answers": orders.for_apps(place_of(request).app_url, item_id, _answers(conn, item_id)),
    }  # fmt: skip


@router.get("/items/{item_id}/pictures/{key}", summary="A picture the buyer sent, just as they sent it")
def read_picture(item_id: str, key: str, conn: Db, _: ReadKey) -> Response:
    answer = _answers(conn, item_id).get(key)
    found = given.content(conn, answer["picture"]) if isinstance(answer, dict) and answer.get("picture") else None
    if found is None:
        raise not_found("Picture", key)
    about, data = found
    return Response(data, media_type=about["type"], headers={
        "Cache-Control": "no-store", "Content-Disposition": storage.disposition(about["name"], True), "X-Content-Type-Options": "nosniff",
    })  # fmt: skip


@router.post("/items/{item_id}/files", status_code=201, summary="Send the finished file")
def send_file(
    item_id: str, request: Request, conn: Db, main: MainDb, who: WriteKey, file: Annotated[UploadFile, File()], wait: bool = False,
) -> JSONResponse:  # fmt: skip
    """Up to 50 MB. The buyer is told it's ready, once; sending it again replaces the file quietly.
    With `wait`, it's only added: send it with POST /items/{id}/deliver."""
    i = orders.item(conn, item_id)
    orders.refuse_closed(conn, i)
    file_id = orders.add_file(at_of(request, conn, main), place_of(request), i, file.filename or "file", file.file.read(orders.MOST_FILE + 1))  # fmt: skip
    status = i["status"]
    with transaction(conn):
        orders.note(conn, i["order_id"], f"Added a file to {i['name']}", who)
        if not wait:
            status = orders.deliver(
                at_of(request, conn, main), item_id, None if i["status"] in ("ready", "delivered") else who
            )
    return JSONResponse({"item_id": item_id, "file_id": file_id, "status": status}, 201)


@router.delete("/items/{item_id}/files/{file_id}", status_code=204, summary="Take a file off an item")
def remove_file(item_id: str, file_id: str, request: Request, conn: Db, _: WriteKey) -> Response:
    f = conn.execute("SELECT * FROM files WHERE id = ? AND item_id = ?", (file_id, item_id)).fetchone()
    if f is None:
        raise not_found("File", file_id)
    with transaction(conn):
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    storage.delete(conn, place_of(request), storage.Stored(f["storage"], f["key"]))
    return Response(status_code=204)


@router.get("/items/{item_id}/files/{file_id}", summary="Download an item's file (staff)")
def item_file(item_id: str, file_id: str, request: Request, conn: Db, _: ReadKey) -> Response:
    from ..store import path_base

    f = conn.execute("SELECT * FROM files WHERE id = ? AND item_id = ?", (file_id, item_id)).fetchone()
    if f is None:
        raise not_found("File", file_id)
    base = path_base(request.app.state.settings, place_of(request))
    return RedirectResponse(storage.link(conn, f, base), 303, headers={"Cache-Control": "no-store"})


@router.post("/items/{item_id}/deliver", summary="It's done: tell the buyer")
def deliver(item_id: str, request: Request, conn: Db, main: MainDb, who: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        status = orders.deliver(at_of(request, conn, main), item_id, who)
    return {"item_id": item_id, "status": status}


class ProgressIn(Strict):
    status: Literal["started", "failed"]
    reason: Annotated[str, Field(max_length=500)] = ""


@router.post("/items/{item_id}/status", summary="How making it is going")
def progress(item_id: str, body: ProgressIn, conn: Db, who: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        orders.progress(conn, item_id, body.status, body.reason, who)
    return {"item_id": item_id, "status": orders.item(conn, item_id)["status"]}


class AnswersIn(Strict):
    answers: dict[str, str]
    """As the form has them: a place as its words, a time that isn't known as {key}_unknown."""


@router.put("/items/{item_id}/answers", summary="Put an answer right, before work starts")
def put_answers(
    item_id: str, body: AnswersIn, request: Request, conn: Db, main: MainDb, who: WriteKey
) -> dict[str, Any]:
    i = orders.item(conn, item_id)
    asked = [questions.Question(**q) for q in json.loads(i["questions"])]
    form = {k: v[:6000] for k, v in body.answers.items() if re.fullmatch(r"[a-z][a-z0-9_]{0,60}", k)}
    answers, wrong, choose = questions.read(request.app.state.settings, conn, asked, form)
    if wrong:
        key, words = next(iter(wrong.items()))
        raise ProblemError(422, "answers", f"{next(q.label for q in asked if q.key == key)}: {words}")
    if choose:
        towns = next(iter(choose.values()))
        said = f"Which one? {', or '.join(p['label'] for p in towns[:4])}" if towns else "That town isn't in the list."
        raise ProblemError(422, "place", said, "Write it just like that, or tick that it's right as it is.")
    with transaction(conn):
        orders.correct(at_of(request, conn, main), item_id, answers, who)
        audit.record(conn, who, "order", i["order_id"], "answers changed")
    return full(conn, orders.get(conn, i["order_id"]))


@router.get("/places", summary="Find a town, with where it is and its time zone")
def find_places(request: Request, _: ReadKey, q: Annotated[str, Field(max_length=100)] = "") -> dict[str, Any]:
    from .. import places

    return {"data": places.find(request.app.state.settings, q)}
