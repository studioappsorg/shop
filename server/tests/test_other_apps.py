"""Webhooks, the apps they're for, and connected websites."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from studioapps.shop import events, jobs
from studioapps.shop.config import Settings
from studioapps.shop.questions import BIRTH

from . import pretend
from .conftest import account_db, outbox, picture
from .test_buying import SAM, fill, latest, pay
from .test_buying import stripe as stripe

SITE = "https://astrologystudio.online"


class Apps:
    """Whatever's at the other end of the webhooks."""

    def __init__(self) -> None:
        self.heard: list[tuple[str, dict[str, Any]]] = []
        self.requests: list[httpx.Request] = []
        self.answers: dict[str, dict[str, Any]] = {}
        self.down: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in self.down:
            return httpx.Response(503)
        self.requests.append(request)
        self.heard.append((host, json.loads(request.read())))
        return httpx.Response(200, json=self.answers.get(host, {}))

    def told(self, host: str) -> list[str]:
        return [m["type"] for h, m in self.heard if h == host]


@pytest.fixture
def others() -> Iterator[Apps]:
    apps = Apps()
    events.transport = httpx.MockTransport(apps)
    yield apps
    events.transport = None


def hook(client: TestClient, auth: dict[str, str], app: str, **more: Any) -> dict[str, Any]:
    r = client.post("/api/v1/webhooks", json={"app": app, "url": f"https://{app or 'mine'}.example.com/in", **more}, headers=auth)  # fmt: skip
    assert r.status_code == 201, r.text
    result: dict[str, Any] = r.json()
    return result


def buy(client: TestClient, stripe: pretend.Stripe, slug: str, answers: dict[str, str] = SAM) -> None:
    client.post("/store/add", data={"product": slug, **answers})
    session = stripe.pay(pay(client, fill(client)).headers["location"])
    assert pretend.stripe_says(client, "checkout.session.completed", session, session["id"]) == 204


def test_a_report_sale_from_start_to_finish(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, others: Apps,
    settings: Settings,
) -> None:  # fmt: skip
    product(delivery="made", questions=BIRTH)
    made = hook(client, auth, "ledger")
    hook(client, auth, "reports", answers=True)
    hook(client, auth, "inbox")
    others.answers["ledger.example.com"] = {"invoice_url": "https://ledger.example.com/i/abc"}
    others.answers["reports.example.com"] = {"accepted": True}
    buy(client, stripe, "natal-report")
    events.run(settings)
    # Ledger is told of the sale, and says where the invoice is. It isn't given the birth details.
    assert others.told("ledger.example.com") == ["sale.paid"]
    sale = next(m for h, m in others.heard if h == "ledger.example.com")
    assert sale["data"]["order"]["total"] == "79.00" and "1985" not in json.dumps(sale)
    assert latest(client, auth)["invoice_url"] == "https://ledger.example.com/i/abc"
    # Its signature checks out.
    request = next(r for r in others.requests if r.url.host == "ledger.example.com")
    t, v1 = (p.partition("=")[2] for p in request.headers["x-studio-signature"].split(","))
    assert hmac.new(made["secret"].encode(), f"{t}.".encode() + request.content, hashlib.sha256).hexdigest() == v1
    # The report service gets the answers, and where to send the PDF.
    asked = next(m for h, m in others.heard if h == "reports.example.com")["data"]
    assert asked["answers"]["birth_date"] == "1985-03-14" and asked["answers"]["birth_place"]["latitude"] < -32
    key = client.post("/api/v1/api-keys", json={"name": "Reports", "scopes": ["read", "write"]}, headers=auth)
    assert key.status_code == 201, key.text
    to = asked["deliver_to"].replace("http://localhost:8080", "")
    bearer = {"Authorization": f"Bearer {key.json()['token']}"}
    client.cookies.clear()
    r = client.post(to, files={"file": ("natal.pdf", b"%PDF-1")}, headers=bearer)
    assert r.status_code == 201 and r.json()["status"] == "ready"
    before = len(outbox(settings))
    events.run(settings)
    # Inbox has the email to send, with the buyer's link; Shop doesn't send one too.
    ready = next(m for h, m in others.heard if h == "inbox.example.com")
    assert ready["type"] == "item.ready" and "/store/order/" in json.dumps(ready["data"])
    assert ready["data"]["to"]["email"] == "sam@example.com" and len(outbox(settings)) == before
    assert latest(client, auth)["items"][0]["status"] == "delivered"


def test_when_inbox_doesnt_answer_shop_sends_it(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, others: Apps,
    settings: Settings,
) -> None:  # fmt: skip
    product(delivery="made")
    hook(client, auth, "inbox")
    others.down.add("inbox.example.com")
    buy(client, stripe, "natal-report")
    item = latest(client, auth)["items"][0]["id"]
    client.post(f"/api/v1/items/{item}/files", files={"file": ("n.pdf", b"%PDF-1")}, headers=auth)
    events.run(settings)
    before = len(outbox(settings))
    conn = account_db(settings)
    conn.execute("UPDATE outgoing SET created_at = '2026-12-01T00:00:00.000Z' WHERE event = 'item.ready'")
    conn.close()
    events.run(settings)
    sent = outbox(settings)
    assert len(sent) == before + 1 and "is ready" in sent[-1]["subject"]
    events.run(settings)
    assert len(outbox(settings)) == before + 1
    assert latest(client, auth)["items"][0]["status"] == "delivered"


def test_members_gives_access(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, others: Apps,
    settings: Settings,
) -> None:  # fmt: skip
    product("Course", 10000, delivery="access", member_product="tarot-course")
    hook(client, auth, "members")
    others.down.add("members.example.com")
    buy(client, stripe, "course")
    events.run(settings)
    assert latest(client, auth)["items"][0]["status"] == "waiting"
    message = client.get("/api/v1/messages", headers=auth).json()["data"][0]
    assert message["status"] == "waiting" and "503" in message["last_error"]
    others.down.clear()
    assert client.post(f"/api/v1/messages/{message['id']}/again", headers=auth).status_code == 204
    events.run(settings)
    assert latest(client, auth)["items"][0]["status"] == "delivered"
    assert others.heard[0][1]["data"]["items"][0]["member_product"] == "tarot-course"


def test_any_other_webhook(client: TestClient, auth: dict[str, str]) -> None:
    bad = client.post("/api/v1/webhooks", json={"url": "https://x.example.com", "events": ["nope"]}, headers=auth)
    assert bad.status_code == 422
    made = hook(client, auth, "", events=["sale.paid"])
    assert "secret" not in client.get("/api/v1/webhooks", headers=auth).json()["data"][0]
    assert client.patch(f"/api/v1/webhooks/{made['id']}", json={"active": False}, headers=auth).json()["active"] is False  # fmt: skip
    assert client.delete(f"/api/v1/webhooks/{made['id']}", headers=auth).status_code == 204
    linklocal = client.post("/api/v1/webhooks", json={"url": "http://169.254.169.254/x", "events": ["*"]}, headers=auth)
    assert linklocal.status_code == 422


def connect_site(client: TestClient, auth: dict[str, str], **more: Any) -> dict[str, Any]:
    look = {"css": ":root{--ps-accent:#a50}", "before": '<header class="ps-header">Astrology Studio</header>',
            "after": "<footer>© Astrology Studio</footer>", "attrs": 'data-theme="light"', "icon": "", "home": f"{SITE}/shop/"}  # fmt: skip
    r = client.put("/api/v1/sites", json={"url": f"{SITE}/", "name": "Astrology Studio", "look": look, **more}, headers=auth)  # fmt: skip
    assert r.status_code == 200, r.text
    result: dict[str, Any] = r.json()
    return result


def test_a_connected_website_has_a_cart_and_its_own_look(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe
) -> None:
    product("Mug", 1500)
    draft = client.post("/api/v1/products", json={"name": "Secret", "price": 100}, headers=auth).json()
    connect_site(client, auth)
    client.cookies.clear()
    here, there = {"Origin": SITE}, {"Origin": "https://elsewhere.example"}
    asked = client.options("/store/api/carts", headers={**here, "Access-Control-Request-Method": "POST"})
    assert asked.headers["access-control-allow-origin"] == SITE
    r = client.post("/store/api/carts", json={"items": [{"product": "mug", "quantity": 2}]}, headers=here)
    assert r.status_code == 201 and r.headers["access-control-allow-origin"] == SITE
    cart = r.json()
    assert cart["count"] == 2 and "$30" in cart["total_text"]
    assert "access-control-allow-origin" not in client.get(f"/store/api/carts/{cart['id']}", headers=there).headers
    assert client.post(f"/store/api/carts/{cart['id']}/items", json={"product": draft["id"]}, headers=here).status_code >= 400  # fmt: skip
    cart = client.put(f"/store/api/carts/{cart['id']}/items", json={"product": "mug", "quantity": 1}, headers=here).json()  # fmt: skip
    assert cart["count"] == 1
    prices = client.get("/store/api/products?ids=mug,secret,none", headers=here).json()["data"]
    assert prices == {"mug": {"price": 1500, "price_text": "$15", "available": True}}
    page = client.get(cart["checkout"].replace("http://localhost:8080", "")).text
    assert "Astrology Studio</header>" in page and "--ps-accent:#a50" in page and "© Astrology Studio" in page
    # Sent to a product by the website (without its script), it wears the same look, there and in the cart.
    client.cookies.clear()
    page = client.get(f"/store/p/mug?site={SITE}").text
    assert "Astrology Studio</header>" in page and f'href="{SITE}/shop/"' in page
    assert "Astrology Studio</header>" in client.post("/store/add", data={"product": "mug"}).text
    # Reached any other way, it's in the shop's own look.
    client.cookies.clear()
    assert "Astrology Studio" not in client.get("/store/").text


def test_websites_hear_when_a_product_changes(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], others: Apps, settings: Settings
) -> None:
    site = connect_site(client, auth, hook_url=f"{SITE}/_hooks/shop")
    mug = product("Mug", 1500, summary="Holds tea")
    for price in (1600, 1700):
        client.patch(f"/api/v1/products/{mug['id']}", json={"price": price}, headers=auth)
    events.run(settings)
    assert others.heard == []  # it waits for things to settle
    conn = account_db(settings)
    conn.execute("UPDATE outgoing SET next_attempt_at = '2026-01-01T00:00:00.000Z'")
    conn.close()
    events.run(settings)
    assert [m["type"] for _, m in others.heard] == ["product.changed"]
    assert others.requests[0].headers["x-studio-signature"].startswith("t=") and site["secret"]
    listed = client.get("/api/v1/catalogue", headers=auth).json()
    assert [p["name"] for p in listed["data"]] == ["Mug"] and listed["data"][0]["price"] == 1700
    client.patch(f"/api/v1/products/{mug['id']}", json={"status": "draft"}, headers=auth)
    assert client.get("/api/v1/catalogue", headers=auth).json()["data"] == []


def test_pictures(client: TestClient, auth: dict[str, str], product: Callable[..., Any]) -> None:
    mug = product("Mug", 1500)
    ids = []
    for colour in ("#aa3311", "#1133aa", "#000000"):
        r = client.post("/api/v1/pictures", files={"file": ("m.png", picture(colour=colour))}, headers=auth)
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    wanted = [{"id": ids[0], "alt": "A mug", "dark_id": ids[2]}, {"id": ids[1]}]
    r = client.put(f"/api/v1/products/{mug['id']}/pictures", json={"pictures": wanted}, headers=auth)
    pictures = r.json()["pictures"]
    assert len(pictures) == 2 and (pictures[0]["width"], pictures[0]["height"]) == (1200, 800)
    bad = client.post("/api/v1/pictures", files={"file": ("m.png", b"nope")}, headers=auth)
    assert 400 <= bad.status_code < 500
    page = client.get("/store/p/mug").text
    assert 'alt="A mug"' in page and page.count("<img") >= 2
    src = re.search(r'src="(/store/[^"]+)"', page.split("<main")[1])
    assert src
    shown = client.get(src.group(1))
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/webp"


def test_every_job_runs(client: TestClient, auth: dict[str, str], settings: Settings) -> None:
    for job in jobs.JOBS:
        job.run(settings)
