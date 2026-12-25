"""What StudioHub's automations can ask Shop to do (contract 2 actions, design §6.2).

shop.item_done      an item in an order is done (someone's been given their access, say)
shop.link_invoice   an order's tax invoice, for the buyer's order page
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Annotated, Any

from pydantic import BaseModel, Field

from . import orders
from .auth import Principal
from .config import Place
from .errors import ProblemError
from .schemas import Strict


class Item(Strict):
    item_id: Annotated[str, Field(min_length=1, max_length=60)]


class Invoice(Strict):
    order_id: Annotated[str, Field(min_length=1, max_length=60)]
    invoice_url: Annotated[str, Field(max_length=1000, pattern=r"^https://\S+$")]


def done(conn: sqlite3.Connection, where: Place, who: Principal, given: Item) -> dict[str, Any]:
    i = orders.item(conn, given.item_id)
    orders.refuse_closed(conn, i)
    if i["status"] == "delivered":
        return {"item_id": i["id"], "done": False}
    if i["delivery"] not in ("access", "arranged"):
        raise ProblemError(422, "needs-file", "That item needs a file before it can be sent")
    orders.opened(conn, i["id"], f"automation: {who.name}")
    return {"item_id": i["id"], "done": True}


def link(conn: sqlite3.Connection, where: Place, who: Principal, given: Invoice) -> dict[str, Any]:
    orders.get(conn, given.order_id)
    conn.execute("UPDATE orders SET invoice_url = ? WHERE id = ?", (given.invoice_url, given.order_id))
    return {"order_id": given.order_id}


ACTIONS: dict[str, tuple[type[BaseModel], Callable[..., dict[str, Any]]]] = {
    "shop.item_done": (Item, done),
    "shop.link_invoice": (Invoice, link),
}


def _declare(action: str, name: str, model: type[BaseModel], returns: list[str]) -> dict[str, Any]:
    schema = model.model_json_schema()
    return {
        "id": action, "name": name, "returns": returns,
        "input": {"type": "object", "required": schema.get("required", []), "additionalProperties": False,
                  "properties": {k: {x: y for x, y in v.items() if x != "title"} for k, v in schema["properties"].items()}},
    }  # fmt: skip


MANIFEST_ACTIONS: list[dict[str, Any]] = [
    _declare("shop.item_done", "Mark an ordered item as done", Item, ["item_id", "done"]),
    _declare("shop.link_invoice", "Put an invoice on an order", Invoice, ["order_id"]),
]
