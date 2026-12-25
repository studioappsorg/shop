"""What Shop tells other apps about."""

from __future__ import annotations

from typing import Any

_PERSON = {"email": "sam@example.com", "name": "Sam Lee"}
_ORDER = {"id": "ord_01KEXAMPLE0000000000000000", "number": 1042, "total": "79.00", "discount": "0.00", "tax": "7.18", "tax_name": "GST",
          "currency": "AUD", "refunded": "0.00", "paid_with": "stripe", "payment": "pi_123", "paid_at": "2026-12-25T13:43:00.000Z", "test": False}  # fmt: skip
_ITEM = {"id": "itm_01KEXAMPLE0000000000000000", "product": {"id": "prd_01KEXAMPLE0000000000000000", "slug": "natal-report", "name": "Natal Report"},
         "quantity": 1, "price": "79.00", "paid": "79.00", "delivery": "made", "gift": False}  # fmt: skip
_SHORT = {"id": _ORDER["id"], "number": 1042}

EVENTS: dict[str, tuple[str, bool, dict[str, Any]]] = {
    # name: (in words, shown in the hub's feed, an example)
    "sale.paid": ("{person.name} bought something for {order.total} {order.currency}", True, {"order": _ORDER, "person": _PERSON, "items": [_ITEM]}),
    "sale.refunded": ("{person.name} was refunded {amount} {order.currency}", True, {"order": _ORDER, "person": _PERSON, "items": [_ITEM], "amount": "79.00"}),
    "item.ordered": ("{item.product.name} was ordered, to be made", False, {"order": _SHORT, "person": _PERSON, "item": _ITEM,
                     "deliver_to": "https://shop.example.com/api/v1/items/itm_01KEXAMPLE0000000000000000/files",
                     "status_to": "https://shop.example.com/api/v1/items/itm_01KEXAMPLE0000000000000000/status"}),
    "item.ready": ("{item.product.name} is ready for {person.name}", False, {"order": _SHORT, "person": _PERSON, "item": _ITEM,
                   "to": _PERSON, "subject": "Your Natal Report is ready", "message": "It's ready to download."}),
    "item.delivered": ("{person.name} was sent {item.product.name}", True, {"order": _SHORT, "person": _PERSON, "item": _ITEM}),
    "product.changed": ("{product.name} was changed", False, {"product": {"id": "prd_01KEXAMPLE0000000000000000", "slug": "natal-report", "name": "Natal Report"}}),
    "product.removed": ("{product.name} is no longer on sale", False, {"product": {"id": "prd_01KEXAMPLE0000000000000000", "slug": "natal-report", "name": "Natal Report"}}),
}  # fmt: skip

FOR_APP: dict[str, list[str]] = {
    "ledger": ["sale.paid", "sale.refunded"],
    "members": ["sale.paid", "sale.refunded"],
    "reports": ["item.ordered", "sale.refunded"],
    "inbox": ["item.ready"],
}
"""What each kind of app is told, when a webhook is added for it."""
