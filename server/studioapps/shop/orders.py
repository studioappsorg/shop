"""Orders: from paying to delivered, and back again if it's refunded.

An order is made as someone sets out to pay, with its own copy of what each thing is called and
costs and of the words they agreed to. Nothing happens until Stripe or PayPal says it's paid, and
then it happens once, however many times they say so: downloads are ready straight away, things made
to order wait for their file, and other apps are told.

Each item goes its own way, because one order can hold a download and a report:

    waiting -> making -> ready -> delivered        (refunded from any of them)

"Ready" is made and stored, with the email to the buyer on its way through Inbox.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import secrets
import sqlite3
from dataclasses import dataclass
from typing import Any

from . import cart as carts
from . import codes, emails, events, given, money, questions, sealed, storage, when
from .accounts import token_hash
from .audit import actor_name
from .auth import Principal
from .config import Place as Folder
from .config import Settings
from .db import connect, now, transaction
from .errors import ProblemError, not_found
from .ids import new_id
from .worker import JOBS, Job

log = logging.getLogger("shop.orders")

LINK_DAYS = 30
MOST_FILE = 50 << 20
OPEN = ("waiting", "making", "ready")


@dataclass
class At:
    """Where an order belongs: the shop's database, its name, its pages' address and the app's."""

    conn: sqlite3.Connection
    business: str
    url: str
    app_url: str = ""


def get(conn: sqlite3.Connection, order_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise not_found("Order", order_id)
    return row


def items_of(conn: sqlite3.Connection, order_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()


def item(conn: sqlite3.Connection, item_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT i.* FROM order_items i JOIN orders o ON o.id = i.order_id WHERE i.id = ? AND o.paid_at IS NOT NULL",
        (item_id,),
    ).fetchone()
    if row is None:
        raise not_found("Order item", item_id)
    return row


def note(conn: sqlite3.Connection, order_id: str, words: str, who: Principal | None = None) -> None:
    conn.execute(
        "INSERT INTO order_events (id, order_id, words, by_name, at) VALUES (?, ?, ?, ?, ?)",
        (new_id("order_event"), order_id, words, actor_name(who) if who else "", now()),
    )


# ---------------------------------------------------------------------------
# Setting out to pay


def start(conn: sqlite3.Connection, cart: sqlite3.Row, provider: str, agreed: list[dict[str, str]]) -> sqlite3.Row:
    """Call inside a transaction, once everything's been answered. The order to be paid for."""
    t = carts.totals(conn, cart)
    if not t["lines"]:
        raise ProblemError(409, "empty", "Your cart is empty")
    order_id = new_id("order")
    gift = t["gift"]
    conn.execute(
        "INSERT INTO orders (id, cart_id, site, email, name, subtotal, discount, total, tax, tax_name, currency, code,"
        " provider, test, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (order_id, cart["id"], cart["site"], cart["email"], cart["name"], t["subtotal"], t["discount"], t["total"], t["tax"],
         t["tax_name"], t["currency"], t["code"], provider, int(gift is not None and gift["source"] == "test"), now()),
    )  # fmt: skip
    if gift is not None:  # it pays for its own product, and nothing else
        given = [0] * len(t["lines"])
        first = next(n for n, r in enumerate(t["lines"]) if r["product_id"] == gift["product_id"] and not r["gift"])
        given[first] = t["discount"]
        paid = [a - g for a, g in zip(t["amounts"], given, strict=True)]
    else:
        paid = money.share(t["total"], t["amounts"])
    for r, line_paid in zip(t["lines"], paid, strict=True):
        answers = carts.answers(conn, r) if not r["gift"] else None
        conn.execute(
            "INSERT INTO order_items (id, order_id, product_id, slug, name, price, quantity, paid, delivery, delivery_note,"
            " member_product, gift, answers, questions, check_place) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (new_id("order_item"), order_id, r["product_id"], r["slug"], r["name"], r["price"], r["quantity"], line_paid,
             r["delivery"], r["delivery_note"], r["member_product"], r["gift"], r["answers"] if answers else "",
             r["questions"] if answers else "[]", int(questions.needs_check(answers or {}))),
        )  # fmt: skip
    for words in agreed:
        conn.execute("INSERT INTO agreements VALUES (?, ?, ?, ?)", (order_id, words["title"], words["body"], now()))
    return get(conn, order_id)


# ---------------------------------------------------------------------------
# Paid


def paid(at: At, order_id: str, payment: str, amount: int, currency: str) -> bool:
    """Call inside a transaction. It's been paid for: once. False if that was known already."""
    conn = at.conn
    order = get(conn, order_id)
    if order["paid_at"] or order["status"] not in ("started", "pending", "failed"):
        return False
    if (amount, currency.upper()) != (order["total"], order["currency"]):
        log.error("Order %s should be %s %s, not %s %s", order_id, order["total"], order["currency"], amount, currency)
        note(conn, order_id, f"The payment was for a different amount: {money.words(amount, currency)}")
        return False
    number = conn.execute("SELECT COALESCE(MAX(number), 1000) + 1 FROM orders").fetchone()[0]
    conn.execute(
        "UPDATE orders SET status = 'paid', number = ?, payment = ?, paid_at = ? WHERE id = ?",
        (number, payment, now(), order_id),
    )
    conn.execute("UPDATE carts SET order_id = ? WHERE id = ?", (order_id, order["cart_id"]))
    conn.execute("DELETE FROM cart_items WHERE cart_id = ?", (order["cart_id"],))
    conn.execute(
        "UPDATE gift_codes SET used_order = ? WHERE code = ? AND used_order IS NULL", (order_id, order["code"])
    )
    how = {"stripe": "by card", "paypal": "with PayPal"}.get(order["provider"], "")
    note(conn, order_id, f"Paid {money.words(order['total'], order['currency'])} {how}".strip() if order["total"] else "Ordered with a code")  # fmt: skip
    order = get(conn, order_id)
    events.emit(conn, "sale.paid", sale(conn, order), f"/orders/{order_id}", about=order_id)
    made_now = []
    for i in items_of(conn, order_id):
        if i["gift"]:
            _give(at, order, i)
        elif i["delivery"] == "download":
            _set(conn, i["id"], "delivered")
            made_now.append(i)
        elif i["delivery"] == "made":
            _ask(at, order, i)
    emails.ordered(at, order, items_of(conn, order_id), make_link(at, order_id))
    emails.tell_owner(at, order, items_of(conn, order_id))
    for i in made_now:
        events.emit(conn, "item.delivered", _about_item(conn, order, i), f"/orders/{order_id}", about=i["id"])
    _finish(conn, order_id)
    return True


def _set(conn: sqlite3.Connection, item_id: str, status: str) -> None:
    moment = {"ready": "ready_at", "delivered": "delivered_at"}.get(status)
    conn.execute("UPDATE order_items SET status = ?, trouble = '' WHERE id = ?", (status, item_id))
    if moment:
        conn.execute(f"UPDATE order_items SET {moment} = ? WHERE id = ?", (now(), item_id))


def _finish(conn: sqlite3.Connection, order_id: str) -> None:
    """An order is completed when nothing in it is waiting."""
    waiting = conn.execute(
        "SELECT 1 FROM order_items WHERE order_id = ? AND status IN ('waiting', 'making', 'ready')", (order_id,)
    ).fetchone()
    if waiting is None:
        conn.execute(
            "UPDATE orders SET status = 'completed', completed_at = COALESCE(completed_at, ?) WHERE id = ? AND status = 'paid'",
            (now(), order_id),
        )
    else:
        conn.execute(
            "UPDATE orders SET status = 'paid', completed_at = NULL WHERE id = ? AND status = 'completed'", (order_id,)
        )


def _give(at: At, order: sqlite3.Row, i: sqlite3.Row) -> None:
    gift = json.loads(i["gift"])
    for _ in range(i["quantity"]):
        codes.make_gift(at.conn, i["product_id"], "gift", i["id"], gift.get("to", ""), gift.get("message", ""))
    _set(at.conn, i["id"], "delivered")


def for_apps(app_url: str, item_id: str, answers: dict[str, Any] | None) -> dict[str, Any]:
    """Answers as other apps get them: a picture has an address, opened with an API key."""
    return {
        k: {**{n: x for n, x in v.items() if n != "picture"}, "url": f"{app_url}api/v1/items/{item_id}/pictures/{k}"}
        if isinstance(v, dict) and "picture" in v
        else v
        for k, v in (answers or {}).items()
    }


def _ask(at: At, order: sqlite3.Row, i: sqlite3.Row) -> None:
    """Something made to order: whatever makes it is told."""
    data = {
        "order": {"id": order["id"], "number": order["number"]},
        "person": {"email": order["email"], "name": order["name"]},
        "item": item_data(i, order["currency"]),
        "deliver_to": f"{at.app_url}api/v1/items/{i['id']}/files",
        "status_to": f"{at.app_url}api/v1/items/{i['id']}/status",
    }
    events.emit(
        at.conn, "item.ordered", data, f"/orders/{order['id']}", about=i["id"],
        answers=for_apps(at.app_url, i["id"], sealed.unseal(at.conn, i["answers"])),
    )  # fmt: skip


# ---------------------------------------------------------------------------
# What other apps are told


def item_data(i: sqlite3.Row, currency: str) -> dict[str, Any]:
    return {
        "id": i["id"], "product": {"id": i["product_id"], "slug": i["slug"], "name": i["name"]}, "quantity": i["quantity"],
        "price": money.figure(i["price"], currency), "paid": money.figure(i["paid"], currency), "delivery": i["delivery"],
        "gift": bool(i["gift"]), **({"member_product": i["member_product"]} if i["member_product"] else {}),
    }  # fmt: skip


def order_data(o: sqlite3.Row) -> dict[str, Any]:
    c = o["currency"]
    return {
        "id": o["id"], "number": o["number"], "total": money.figure(o["total"], c), "discount": money.figure(o["discount"], c),
        "tax": money.figure(o["tax"], c), "tax_name": o["tax_name"], "currency": c, "refunded": money.figure(o["refunded"], c),
        "paid_with": o["provider"], "payment": o["payment"], "paid_at": o["paid_at"], "test": bool(o["test"]),
    }  # fmt: skip


def sale(conn: sqlite3.Connection, o: sqlite3.Row, only: set[str] | None = None) -> dict[str, Any]:
    return {
        "order": order_data(o), "person": {"email": o["email"], "name": o["name"]},
        "items": [item_data(i, o["currency"]) for i in items_of(conn, o["id"]) if only is None or i["id"] in only],
    }  # fmt: skip


def _about_item(conn: sqlite3.Connection, o: sqlite3.Row, i: sqlite3.Row) -> dict[str, Any]:
    return {"order": {"id": o["id"], "number": o["number"]}, "person": {"email": o["email"], "name": o["name"]},
            "item": item_data(i, o["currency"])}  # fmt: skip


# ---------------------------------------------------------------------------
# The buyer's link


def make_link(at: At, order_id: str) -> str:
    """Call inside a transaction. The buyer's page for this order, for 30 days."""
    token = secrets.token_urlsafe(24)
    conn = at.conn
    conn.execute("DELETE FROM order_links WHERE expires_at < ?", (when.utc_in(days=-90),))
    conn.execute("INSERT INTO order_links VALUES (?, ?, ?)", (token_hash(token), order_id, when.utc_in(days=LINK_DAYS)))
    return f"{at.url}/order/{token}"


def by_link(conn: sqlite3.Connection, token: str) -> tuple[sqlite3.Row, bool]:
    """(the order, whether the link still works)"""
    row = conn.execute("SELECT * FROM order_links WHERE token_hash = ?", (token_hash(token),)).fetchone()
    if row is None:
        raise ProblemError(404, "not-found", "Page not found", "Check the link in your email.")
    return get(conn, row["order_id"]), row["expires_at"] > now()


def fresh_link(at: At, order: sqlite3.Row) -> None:
    """The one before stops working, so one that's been passed around doesn't last."""
    with transaction(at.conn):
        at.conn.execute("UPDATE order_links SET expires_at = ? WHERE order_id = ?", (now(), order["id"]))
        emails.new_link(at, order, make_link(at, order["id"]))


def files_for(conn: sqlite3.Connection, order: sqlite3.Row, i: sqlite3.Row) -> list[sqlite3.Row]:
    """What a buyer may download for an item now."""
    if order["status"] not in ("paid", "completed") or i["status"] not in ("ready", "delivered") or i["gift"]:
        return []
    made = conn.execute("SELECT * FROM files WHERE item_id = ? AND ready = 1 ORDER BY id", (i["id"],)).fetchall()
    if i["delivery"] != "download":
        return made
    return (
        made
        + conn.execute(
            "SELECT f.* FROM product_files pf JOIN files f ON f.id = pf.file_id WHERE pf.product_id = ? AND f.ready = 1"
            " ORDER BY pf.position",
            (i["product_id"],),
        ).fetchall()
    )


# ---------------------------------------------------------------------------
# Delivering


def add_file(at: At, folder: Folder, i: sqlite3.Row, filename: str, data: bytes) -> str:
    """Store something made for one order. A file of the same name takes the old one's place."""
    if not data or len(data) > MOST_FILE:
        raise ProblemError(413, "size", "The file must be between 1 byte and 50 MB")
    conn = at.conn
    name = " ".join(filename.replace("/", "_").replace("\\", "_").split())[:200] or "file"
    file_id = new_id("file")
    stored = storage.new_key(conn, folder, file_id)
    storage.put(conn, folder, stored, data)
    with transaction(conn):
        old = conn.execute("SELECT * FROM files WHERE item_id = ? AND filename = ?", (i["id"], name)).fetchall()
        for o in old:
            conn.execute("DELETE FROM files WHERE id = ?", (o["id"],))
        conn.execute(
            "INSERT INTO files (id, title, filename, content_type, size, storage, key, ready, item_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (file_id, name, name, mimetypes.guess_type(name)[0] or "application/octet-stream", len(data), stored.storage,
             stored.key, i["id"], now()),
        )  # fmt: skip
    for o in old:
        storage.delete(conn, folder, storage.Stored(o["storage"], o["key"]))
    return file_id


def refuse_closed(conn: sqlite3.Connection, i: sqlite3.Row) -> sqlite3.Row:
    order = get(conn, i["order_id"])
    if i["status"] == "refunded" or order["status"] in ("refunded", "disputed"):
        raise ProblemError(409, "refunded", "That's been refunded", "Nothing more can be sent for it.")
    return order


def deliver(at: At, item_id: str, who: Principal | None = None) -> str:
    """Call inside a transaction. It's done: tell the buyer. Sending again after it's been delivered
    (a corrected file) tells nobody twice unless a person asks for it. Returns its new status."""
    conn = at.conn
    i = item(conn, item_id)
    order = refuse_closed(conn, i)
    person = who is not None and who.kind == "user"
    if i["status"] == "delivered" and not person:
        return "delivered"
    has_files = bool(conn.execute("SELECT 1 FROM files WHERE item_id = ? AND ready = 1", (item_id,)).fetchone())
    if i["delivery"] == "made" and not has_files:
        raise ProblemError(409, "no-file", "Add the finished file first")
    if not has_files and i["delivery"] in ("arranged", "access"):
        _set(conn, item_id, "delivered")
        note(conn, order["id"], f"{i['name']}: done", who)
        events.emit(conn, "item.delivered", _about_item(conn, order, i), f"/orders/{order['id']}", about=item_id)
        _finish(conn, order["id"])
        return "delivered"
    link = make_link(at, order["id"])
    _set(conn, item_id, "ready")
    note(conn, order["id"], f"{i['name']} is ready", who)
    message = emails.ready_words(at, order, i, link)
    if events.through_inbox(conn, item_id, {**_about_item(conn, order, i), **message}, f"/orders/{order['id']}"):
        return "ready"
    send_ready(at, item_id, link)
    return "delivered"


def send_ready(at: At, item_id: str, link: str = "") -> None:
    """Call inside a transaction. Shop's own email saying it's ready."""
    conn = at.conn
    i = item(conn, item_id)
    order = get(conn, i["order_id"])
    emails.ready(at, order, i, link or make_link(at, order["id"]))
    told(conn, item_id, "")


def told(conn: sqlite3.Connection, item_id: str, how: str = "through Inbox") -> None:
    """Call inside a transaction. The buyer has been emailed."""
    i = item(conn, item_id)
    if i["status"] != "ready":
        return
    order = get(conn, i["order_id"])
    _set(conn, item_id, "delivered")
    note(conn, order["id"], f"Emailed {order['email']} {how}".strip())
    events.emit(conn, "item.delivered", _about_item(conn, order, i), f"/orders/{order['id']}", about=item_id)
    _finish(conn, order["id"])


def opened(conn: sqlite3.Connection, item_id: str, how: str = "Members") -> None:
    """Call inside a transaction. They've been given access to what this item opens."""
    i = item(conn, item_id)
    order = get(conn, i["order_id"])
    _set(conn, item_id, "delivered")
    note(conn, order["id"], f"{i['name']}: opened by {how}")
    events.emit(conn, "item.delivered", _about_item(conn, order, i), f"/orders/{order['id']}", about=item_id)
    _finish(conn, order["id"])


def progress(conn: sqlite3.Connection, item_id: str, status: str, reason: str, who: Principal | None) -> None:
    """Call inside a transaction. Whoever's making it says how it's going."""
    i = item(conn, item_id)
    refuse_closed(conn, i)
    if i["status"] not in ("waiting", "making"):
        raise ProblemError(409, "done", "That's been made already")
    if status == "failed":
        conn.execute("UPDATE order_items SET status = 'waiting', trouble = ? WHERE id = ?", (reason or "It couldn't be made", item_id))  # fmt: skip
        note(conn, i["order_id"], f"{i['name']} couldn't be made: {reason or 'no reason given'}", who)
    else:
        _set(conn, item_id, "making")
        note(conn, i["order_id"], f"{i['name']} is being made", who)


def correct(at: At, item_id: str, answers: dict[str, Any], who: Principal) -> None:
    """Call inside a transaction. The owner puts an answer right, before the work starts."""
    conn = at.conn
    i = item(conn, item_id)
    order = refuse_closed(conn, i)
    if i["status"] != "waiting":
        raise ProblemError(409, "started", "It's being made already", "The answers can't be changed now.")
    conn.execute(
        "UPDATE order_items SET answers = ?, check_place = ? WHERE id = ?",
        (sealed.seal(conn, answers), int(questions.needs_check(answers)), item_id),
    )
    note(conn, order["id"], f"Changed the answers for {i['name']}", who)
    if i["delivery"] == "made":  # what makes it hears the right ones
        conn.execute("UPDATE outgoing SET status = 'skipped' WHERE about = ? AND event = 'item.ordered' AND status = 'waiting'", (item_id,))  # fmt: skip
        _ask(at, order, item(conn, item_id))


# ---------------------------------------------------------------------------
# Money going back


def refund(at: At, order: sqlite3.Row, item_ids: list[str], who: Principal) -> None:
    """Give back what was paid for these items (all of them, if none are named)."""
    from . import billing, paypal

    conn = at.conn
    left = [i for i in items_of(conn, order["id"]) if i["status"] != "refunded"]
    chosen = [i for i in left if not item_ids or i["id"] in item_ids]
    if order["status"] not in ("paid", "completed") or not chosen:
        raise ProblemError(409, "no-refund", "There's nothing left to refund here")
    amount = min(sum(i["paid"] for i in chosen), order["total"] - order["refunded"])
    ids = {i["id"] for i in chosen}
    if amount > 0:
        if not order["payment"]:
            raise ProblemError(
                409, "no-refund", "That can't be refunded here", "Refund it in Stripe or PayPal instead."
            )
        once = f"refund-{order['id']}-{order['refunded'] + amount}"
        if order["provider"] == "paypal":
            paypal.refund(conn, order, amount, once)
        else:
            billing.refund(conn, order, amount, once)
    with transaction(conn):
        _take_back(at, order["id"], ids, order["refunded"] + amount, who)


def _take_back(at: At, order_id: str, ids: set[str], total: int, who: Principal | None) -> None:
    """These items are refunded, and `total` has gone back in all. Whichever says so first (us, or
    Stripe's own report) tells the other apps; the second finds nothing new to say."""
    conn = at.conn
    before = get(conn, order_id)
    for i in items_of(conn, order_id):
        if i["id"] in ids and i["status"] != "refunded":
            _set(conn, i["id"], "refunded")
            conn.execute("UPDATE outgoing SET status = 'skipped' WHERE about = ? AND status = 'waiting'", (i["id"],))
            conn.execute(
                "UPDATE gift_codes SET cancelled_at = ? WHERE from_item = ? AND used_order IS NULL AND cancelled_at IS NULL",
                (now(), i["id"]),
            )
    conn.execute("UPDATE orders SET refunded = ? WHERE id = ?", (max(before["refunded"], total), order_id))
    if all(i["status"] == "refunded" for i in items_of(conn, order_id)):
        conn.execute("UPDATE orders SET status = 'refunded' WHERE id = ?", (order_id,))
    else:
        _finish(conn, order_id)
    back = total - before["refunded"]
    if back <= 0 and before["total"]:
        return
    order = get(conn, order_id)
    words = money.words(back, order["currency"])
    names = ", ".join(i["name"] for i in items_of(conn, order_id) if i["id"] in ids)
    note(conn, order_id, f"Refunded {words}{f' for {names}' if names else ''}", who)
    data = {**sale(conn, order, ids or None), "amount": money.figure(back, order["currency"])}
    events.emit(conn, "sale.refunded", data, f"/orders/{order_id}", about=order_id)


def heard_refund(at: At, order: sqlite3.Row, total: int) -> None:
    """Call inside a transaction. Stripe or PayPal says how much has gone back in all."""
    if total <= order["refunded"]:
        return  # we asked for it, so we know
    ids = {i["id"] for i in items_of(at.conn, order["id"])} if total >= order["total"] else set()
    _take_back(at, order["id"], ids, total, None)


def dispute(at: At, order: sqlite3.Row) -> None:
    if order["status"] in ("paid", "completed"):
        at.conn.execute("UPDATE orders SET status = 'disputed' WHERE id = ?", (order["id"],))
        note(at.conn, order["id"], "The buyer has questioned the payment with their bank or PayPal")


def dispute_won(at: At, order: sqlite3.Row) -> None:
    if order["status"] == "disputed":
        at.conn.execute("UPDATE orders SET status = 'paid' WHERE id = ?", (order["id"],))
        note(at.conn, order["id"], "The payment was settled in your favour")
        _finish(at.conn, order["id"])


# ---------------------------------------------------------------------------
# Forgetting


def forget(conn: sqlite3.Connection, folder: Folder, order_id: str) -> None:
    """Delete who the buyer was and all they told us. The amounts stay, for the books."""
    kept = conn.execute(
        "SELECT f.* FROM files f JOIN order_items i ON i.id = f.item_id WHERE i.order_id = ?", (order_id,)
    ).fetchall()
    sent = {t for i in items_of(conn, order_id) for t in given.tokens(sealed.unseal(conn, i["answers"]))}
    with transaction(conn):
        conn.execute("UPDATE orders SET email = '', name = '' WHERE id = ?", (order_id,))
        conn.execute(
            "UPDATE order_items SET answers = '', answers_gone = ?, gift = CASE gift WHEN '' THEN '' ELSE '{}' END WHERE order_id = ?",
            (now(), order_id),
        )
        conn.execute("DELETE FROM order_links WHERE order_id = ?", (order_id,))
        conn.execute("UPDATE order_events SET words = 'Emailed the buyer' WHERE order_id = ? AND words LIKE 'Emailed %'", (order_id,))  # fmt: skip
        conn.execute("DELETE FROM outgoing WHERE about = ? OR about IN (SELECT id FROM order_items WHERE order_id = ?)", (order_id, order_id))  # fmt: skip
        for f in kept:
            conn.execute("DELETE FROM files WHERE id = ?", (f["id"],))
    for f in kept:
        storage.delete(conn, folder, storage.Stored(f["storage"], f["key"]))
    given.drop(conn, sent)


def tidy(conn: sqlite3.Connection) -> int:
    """Answers go once they've done their work, and orders nobody paid for go altogether."""
    from .api.settings import store

    days = store(conn).keep_days
    with transaction(conn):
        conn.execute(
            "DELETE FROM orders WHERE status IN ('started', 'failed') AND created_at < ?", (when.utc_in(hours=-26),)
        )
        done = conn.execute(
            "UPDATE order_items SET answers = '', answers_gone = ? WHERE answers != ''"
            " AND (delivered_at < ? OR (status = 'refunded' AND order_id IN (SELECT id FROM orders WHERE paid_at < ?)))",
            (now(), when.utc_in(days=-days), when.utc_in(days=-days)),
        ).rowcount
        conn.execute("DELETE FROM heard WHERE at < ?", (when.utc_in(days=-90),))
        conn.execute("DELETE FROM throttle WHERE at < ?", (when.utc_in(days=-1),))
    return done


def run(settings: Settings) -> None:
    from . import pictures

    for where, _ in when.each_account(settings):
        conn = connect(where.database_path)
        try:
            carts.tidy(conn)
            tidy(conn)
            given.tidy(conn)
            pictures.tidy(conn, where, when.utc_in(days=-2))
        except Exception:
            log.exception("Couldn't tidy %s", where.account_id)
        finally:
            conn.close()


JOBS.append(Job("tidy", 3600, run))
