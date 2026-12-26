"""Personalised products: what buyers choose, type and send, before it goes in the cart."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.shop import cart, given, orders
from studioapps.shop.config import Settings
from studioapps.shop.questions import BIRTH, SETS

from . import pretend
from .conftest import account_db, default_account, picture
from .test_buying import SAM, fill, latest, pay
from .test_buying import stripe as stripe

SHIRT = [q for s in SETS if s["id"] in ("colour_size", "own_picture") for q in s["content"]]
SITE = "https://stars.example.com"


@pytest.fixture
def shirt(product: Callable[..., Any]) -> dict[str, Any]:
    result: dict[str, Any] = product("T-shirt", 3500, delivery="arranged", questions=SHIRT)
    return result


def add(client: TestClient, colour: str = "Black", size: str = "L", **more: Any) -> Any:
    data = {"product": "t-shirt", "colour": colour, "size": size, **more}
    return client.post("/store/add", data=data, files={"picture": ("us.png", picture(), "image/png")})


def test_the_ready_made_sets_work(client: TestClient, auth: dict[str, str], product: Callable[..., Any]) -> None:
    for s in SETS:
        made = product(s["name"], 100, questions=s["content"])
        assert made["personal"] and client.get(f"/store/p/{made['slug']}").status_code == 200


def test_a_shirt_with_their_picture(
    client: TestClient,
    auth: dict[str, str],
    shirt: dict[str, Any],
    stripe: pretend.Stripe,
    settings: Settings,
) -> None:
    page = client.get("/store/p/t-shirt").text
    assert 'type="radio" name="size" value="2XL"' in page and 'type="file"' in page and "How many" in page
    assert "Black · L · us.png" in add(client).text
    assert add(client, size="M").status_code == 200
    raw = b"".join(p.read_bytes() for p in (default_account(settings).folder / "given").iterdir())
    assert b"us.png" not in raw and b"\x89PNG" not in raw
    cart_page = client.get("/store/cart").text
    token = re.search(r"/store/checkout/([^/\"]+)", cart_page)
    assert token
    seen = client.get(f"/store/api/carts/{token.group(1)}?lines=true").json()
    assert [(i["about"], i["counted"]) for i in seen["items"]] == [("Black · L", True), ("Black · M", True)]
    # A website that hasn't been updated sees one line, as before.
    assert [i["quantity"] for i in client.get(f"/store/api/carts/{token.group(1)}").json()["items"]] == [2]
    line = seen["items"][0]["line"]
    r = client.put(f"/store/api/carts/{token.group(1)}/items?lines=true", json={"product": "t-shirt", "line": line, "quantity": 3})  # fmt: skip
    assert [i["quantity"] for i in r.json()["items"]] == [3, 1] and r.json()["total"] == 14000
    pretend.stripe_says(client, "checkout.session.completed", stripe.pay(pay(client, fill(client)).headers["location"]))
    first = latest(client, auth)["items"][0]
    assert first["quantity"] == 3 and "Colour" in first["answers_text"] and "us.png" in first["answers_text"]
    got = client.get(f"/api/v1/items/{first['id']}/pictures/picture", headers=auth)
    assert got.content == picture() and got.headers["content-type"] == "image/png"
    told = client.get(f"/api/v1/items/{first['id']}", headers=auth).json()["answers"]["picture"]
    assert told["url"].endswith(f"/api/v1/items/{first['id']}/pictures/picture") and "picture" not in told
    # Forgetting the buyer deletes it.
    order = latest(client, auth)
    for i in order["items"]:
        client.post(f"/api/v1/items/{i['id']}/deliver", headers=auth)
    assert client.post(f"/api/v1/orders/{order['id']}/forget", headers=auth).status_code == 200
    assert not list((default_account(settings).folder / "given").iterdir())


def test_the_same_again_joins_the_first(client: TestClient, product: Callable[..., Any]) -> None:
    product("Mug", 1500, delivery="arranged", questions=SHIRT[:2], most=3)
    for _ in range(2):
        client.post("/store/add", data={"product": "mug", "colour": "Navy", "size": "S"})
    page = client.get("/store/cart").text
    assert page.count("Navy · S") == 1 and 'value="2"' in page
    r = client.post("/store/add", data={"product": "mug", "colour": "White", "size": "S", "quantity": "2"})
    assert r.status_code == 409 and "3 of these" in r.text


def test_a_picture_is_kept_when_something_else_is_missing(client: TestClient, shirt: dict[str, Any]) -> None:
    r = add(client, colour="")
    assert r.status_code == 422 and "Choose one." in r.text and "We have us.png" in r.text
    kept = re.search(r'type="hidden" name="picture" value="([^"]+)"', r.text)
    assert kept and client.get(f"/store/given/{kept.group(1)}").content == picture()
    data = {"product": "t-shirt", "colour": "White", "size": "S", "picture": kept.group(1)}
    # As a browser sends it: the box for another picture is there too, empty.
    parts = [(k, (None, v)) for k, v in data.items()] + [("picture", ("", b"", "application/octet-stream"))]
    assert "White · S · us.png" in client.post("/store/add", files=parts).text  # type: ignore[arg-type]
    r = client.post("/store/add", data={**data, "picture": ""}, files={"picture": ("a.png", b"<svg/>", "image/png")})
    assert r.status_code == 422 and "We can&#39;t use that file" in r.text
    assert client.get("/store/given/nothing").status_code == 404


def test_changing_and_removing_one(client: TestClient, product: Callable[..., Any]) -> None:
    product(delivery="made", questions=BIRTH)
    for name in ("Sam", "Alex"):
        client.post("/store/add", data={"product": "natal-report", **SAM, "name": name})
    page = client.get("/store/cart").text
    assert 'type="number"' not in page  # another report is another person's
    change = re.findall(r'href="(/store/checkout/[^"]+\?back=cart)"', page)
    form = client.get(change[1]).text
    assert 'value="Alex"' in form and "sh-steps" not in form
    r = client.post(change[1].partition("?")[0], data={**SAM, "name": "Alexandra", "back": "cart"})
    assert "Alexandra" in r.text and "Your cart" in r.text
    line = re.findall(r'name="line" value="([^"]+)"', r.text)
    r = client.post("/store/cart", data={"product": "natal-report", "line": line[0], "quantity": "0"})
    assert "Alexandra" in r.text and "Sam ·" not in r.text


def test_from_a_website_and_back(client: TestClient, auth: dict[str, str], product: Callable[..., Any]) -> None:
    product(delivery="made", questions=BIRTH)
    r = client.put("/api/v1/sites", json={"url": SITE, "name": "Stars", "look": {}}, headers=auth)
    assert r.status_code < 300, r.text
    theirs = client.post("/store/api/carts", json={"items": []}).json()["id"]
    back = f"{SITE}/shop#n0nce"
    ask = {"site": SITE, "back": back, "cart": theirs}
    # A link from anywhere else can't put someone in another person's cart.
    client.get("/store/p/natal-report", params=ask, headers={"referer": "https://evil.example.com/"})
    assert client.cookies.get("shop_cart") is None
    page = client.get("/store/p/natal-report", params=ask, headers={"referer": f"{SITE}/shop"})
    assert client.cookies.get("shop_cart") == theirs and "Date of birth" in page.text and "sh-pics" not in page.text
    r = client.post("/store/add", data={"product": "natal-report", **SAM, "back": back}, follow_redirects=False)
    assert r.headers["location"] == f"{SITE}/shop#n0nce.{theirs}"
    r = client.post("/store/add", data={"product": "natal-report", **SAM, "back": "https://evil.example.com/"}, follow_redirects=False)  # fmt: skip
    assert r.headers["location"] == "/store/cart"
    seen = client.get(f"/store/api/carts/{theirs}?lines=true").json()["items"]
    assert [i["about"] for i in seen] == ["Sam", "Sam"]  # no birth details on the website


def test_what_was_typed_goes_after_a_week_and_is_asked_again(
    client: TestClient, shirt: dict[str, Any], settings: Settings
) -> None:
    add(client)
    conn = account_db(settings)
    cart.tidy(conn)
    assert given.tidy(conn, -5) == 0
    conn.execute("UPDATE cart_items SET answered_at = '2026-01-01T00:00:00.000Z'")
    cart.tidy(conn)
    assert orders.tidy(conn) == 0 and given.tidy(conn, -5) == 1
    conn.close()
    page = client.get("/store/cart").text
    assert "ask for its details at the checkout" in page
    path = re.search(r'href="(/store/checkout/[^"/]+)"', page)
    assert path and "/item/" in client.get(path.group(1), follow_redirects=False).headers["location"]
