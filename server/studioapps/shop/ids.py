"""Prefixed, time-sortable identifiers such as `mem_01JD0Q5V8Z3K2M4N6P7R8S9T0V` (studioapps.common.ids)."""

from __future__ import annotations

from typing import Final

from studioapps.common import ids

PREFIXES: Final = {
    "account": "acc",
    "user": "usr",
    "api_key": "key",
    "audit": "aud",
    "event": "evt",
    "product": "prd",
    "picture": "pic",
    "section": "sec",
    "set": "set",
    "file": "fil",
    "cart_item": "cit",
    "order": "ord",
    "order_item": "itm",
    "order_event": "oev",
    "discount": "dsc",
    "gift": "gft",
    "site": "sit",
    "webhook": "whk",
    "service_token": "svc",
}


def new_id(kind: str) -> str:
    return ids.new_id(PREFIXES[kind])


def has_prefix(value: str, kind: str) -> bool:
    return ids.has_prefix(value, PREFIXES[kind])
