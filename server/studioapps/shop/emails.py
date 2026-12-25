"""The emails buyers and the owner get: plain words, and the same as a simple page with the shop's
logo (its dark version for people who read in dark mode).
"""

from __future__ import annotations

import html
import json
import sqlite3
from typing import TYPE_CHECKING, Any

from . import mailout, money, pictures, questions, sealed

if TYPE_CHECKING:
    from .orders import At

Line = tuple[str, str]


def _page(at: At, title: str, paragraphs: list[str], button: Line | None, rows: list[Line], after: list[str]) -> str:
    from .api.settings import store

    look = store(at.conn)
    e = html.escape
    light, dark = (pictures.one(at.conn, x, at.url) for x in (look.logo, look.logo_dark))
    head = f'<p style="margin:0;font-size:18px;font-weight:600">{e(at.business)}</p>'
    if light:
        head = f'<img class="light" src="{e(light["small"])}" alt="{e(at.business)}" height="40" style="height:40px;width:auto;border:0">'
        if dark:
            head += f'<img class="dark" src="{e(dark["small"])}" alt="{e(at.business)}" height="40" style="height:40px;width:auto;border:0;display:none">'
    accent = look.accent or "#2d5f8a"
    body = "".join(f'<p style="margin:0 0 16px">{e(p).replace(chr(10), "<br>")}</p>' for p in paragraphs)
    if rows:
        body += '<table role="presentation" width="100%" style="border-collapse:collapse;margin:0 0 20px">' + "".join(
            f'<tr><td class="line" style="padding:9px 12px 9px 0;border-bottom:1px solid #e2ddd2">{e(a)}</td>'
            f'<td class="line" style="padding:9px 0;border-bottom:1px solid #e2ddd2;text-align:right;white-space:nowrap">{e(b)}</td></tr>'
            for a, b in rows
        ) + "</table>"  # fmt: skip
    if button:
        body += (
            f'<p style="margin:24px 0"><a href="{e(button[1])}" style="display:inline-block;background:{e(accent)};color:{on_colour(accent)};'
            f'padding:12px 22px;border-radius:8px;font-weight:600;text-decoration:none">{e(button[0])}</a></p>'
        )
    body += "".join(f'<p class="quiet" style="margin:0 0 12px;color:#6b6457;font-size:14px">{e(p)}</p>' for p in after)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '<meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark"><style>'
        "@media (prefers-color-scheme: dark){.bg{background:#121a29!important}.card{background:#1b2638!important;color:#e9eef8!important}"
        f".quiet{{color:#a9b4c8!important}}.line{{border-color:#33415a!important}}{'.light{display:none!important}.dark{display:inline-block!important}' if dark else ''}}}"
        f'</style><title>{e(title)}</title></head><body class="bg" style="margin:0;background:#f1ece2">'
        '<table role="presentation" width="100%"><tr><td align="center" style="padding:24px 12px">'
        '<table role="presentation" width="100%" style="max-width:560px"><tr><td class="card" style="background:#fff;color:#2f2a22;border-radius:12px;'
        'padding:28px;font:16px/1.55 -apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif">'
        f'<div style="margin:0 0 22px">{head}</div><h1 style="font-size:21px;line-height:1.3;margin:0 0 16px">{e(title)}</h1>{body}'
        "</td></tr></table></td></tr></table></body></html>"
    )


def on_colour(colour: str) -> str:
    """Black or white, whichever reads better on a colour."""
    r, g, b = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    lum = sum(
        w * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
        for w, c in ((0.2126, r), (0.7152, g), (0.0722, b))
    )
    return "#ffffff" if 1.05 / (lum + 0.05) >= (lum + 0.05) / 0.05 else "#111111"


def _send(
    at: At, to: str, subject: str, title: str, paragraphs: list[str], button: Line | None = None,
    rows: list[Line] | None = None, after: list[str] | None = None, reply_to: str = "",
) -> None:  # fmt: skip
    if not to:
        return
    text = "\n\n".join(paragraphs)
    if rows:
        text += "\n\n" + "\n".join(f"{a}  {b}".rstrip() for a, b in rows)
    if button:
        text += f"\n\n{button[0]}:\n{button[1]}"
    for line in after or []:
        text += f"\n\n{line}"
    page = _page(at, title, paragraphs, button, rows or [], after or [])
    mailout.queue(at.conn, to, subject, f"{text}\n\n{at.business}\n", reply_to, page)


def _hello(name: str) -> str:
    return f"Hello {name.split()[0]}," if name.strip() else "Hello,"


def _support(at: At) -> str:
    from .api.settings import store

    return store(at.conn).support_email


# ---------------------------------------------------------------------------
# To the buyer


def next_words(i: sqlite3.Row) -> str:
    """What happens next with something they've bought."""
    if i["gift"]:
        return "The gift card is on your order page, ready to print or send."
    said = str(i["delivery_note"]).strip()
    usual = {
        "download": "Ready to download now.",
        "made": "We're making it now, and we'll email you when it's ready.",
        "access": "We'll open it for you, and it's yours to use.",
        "arranged": "We'll be in touch.",
    }[i["delivery"]]
    return said or usual


def ordered(at: At, order: sqlite3.Row, items: list[sqlite3.Row], link: str) -> None:
    c = order["currency"]
    rows = [(f"{i['name']}{f' × {i["quantity"]}' if i['quantity'] > 1 else ''}", money.words(i["price"] * i["quantity"], c, code=False)) for i in items]  # fmt: skip
    if order["discount"]:
        rows.append((f"Code {order['code']}", f"−{money.words(order['discount'], c, code=False)}"))
    rows.append(("Total", money.words(order["total"], c)))
    if order["tax"]:
        rows.append((f"Includes {order['tax_name']}", money.words(order["tax"], c, code=False)))
    coming = [f"{i['name']}: {next_words(i)}" for i in items]
    _send(
        at, order["email"], f"Your order {order['number']} from {at.business}", f"Thank you for order {order['number']}",
        [_hello(order["name"]), "Thank you. Here's what you ordered, and what happens next.", *coming],
        ("See your order", link), rows,
        ["The link works for 30 days. After that, open it and ask for a new one."], _support(at),
    )  # fmt: skip


def ready_words(at: At, order: sqlite3.Row, i: sqlite3.Row, link: str) -> dict[str, Any]:
    """The "it's ready" email, for Inbox or for Shop to send."""
    return {
        "to": {"email": order["email"], "name": order["name"]},
        "subject": f"Your {i['name']} is ready",
        "message": f"{_hello(order['name'])}\n\nYour {i['name']} is ready to download. The link works for 30 days.",
        "button": {"label": "Open your order", "url": link},
        "reply_to_order": f"{at.app_url}orders/{order['id']}",
    }


def ready(at: At, order: sqlite3.Row, i: sqlite3.Row, link: str) -> None:
    w = ready_words(at, order, i, link)
    _send(at, order["email"], w["subject"], w["subject"], w["message"].split("\n\n"), (w["button"]["label"], link),
          after=["After that, open it and ask for a new one."], reply_to=_support(at))  # fmt: skip


def new_link(at: At, order: sqlite3.Row, link: str) -> None:
    _send(at, order["email"], f"Your link to order {order['number']}", "Here's your new link",
          [_hello(order["name"]), "This opens your order, with anything there is to download. The old link has stopped working."],
          ("Open your order", link), after=["It works for 30 days."], reply_to=_support(at))  # fmt: skip


# ---------------------------------------------------------------------------
# To the owner


def tell_owner(at: At, order: sqlite3.Row, items: list[sqlite3.Row]) -> None:
    from .api.settings import store

    to = store(at.conn).notify_email
    if not to:
        return
    waiting = [i for i in items if i["status"] == "waiting"]
    checks = " A place needs checking." if any(i["check_place"] for i in items) else ""
    what = "Nothing for you to do." if not waiting else f"To do: {', '.join(i['name'] for i in waiting)}.{checks}"
    _send(at, to, f"New order {order['number']}: {money.words(order['total'], order['currency'])}", f"New order {order['number']}",
          [f"{order['name'] or order['email']} has ordered.", what], ("Open the order", f"{at.app_url}orders/{order['id']}"),
          [(i["name"], str(i["quantity"])) for i in items],
          ["What they told you isn't in this email, to keep it private."], order["email"])  # fmt: skip


def answers_text(conn: sqlite3.Connection, i: sqlite3.Row) -> str:
    """An item's answers as plain lines, to copy."""
    shown = questions.shown(json.loads(i["questions"]), sealed.unseal(conn, i["answers"]))
    return "\n".join(f"{a['label']}: {a['words']}" for a in shown)
