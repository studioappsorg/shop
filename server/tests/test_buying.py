"""From looking to delivered, with a pretend Stripe and PayPal."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from studioapps.shop import billing, orders, paypal, places
from studioapps.shop.config import Settings
from studioapps.shop.questions import BIRTH

from . import pretend
from .conftest import account_db, default_account, outbox, upload

SAM = {
    "name": "Sam", "birth_date": "1985-03-14", "birth_time": "06:42", "birth_place": "Fremantle WA, AU", "focus": "Work",
}  # fmt: skip


@pytest.fixture
def stripe(settings: Settings, client: TestClient) -> Iterator[pretend.Stripe]:
    default_account(settings)
    pretend.connect(settings)
    fake = pretend.Stripe()
    billing.transport = httpx.MockTransport(fake)
    yield fake
    billing.transport = None


@pytest.fixture
def pp(settings: Settings, client: TestClient) -> Iterator[pretend.PayPal]:
    default_account(settings)
    pretend.connect(settings)
    fake = pretend.PayPal()
    paypal.transport = httpx.MockTransport(fake)
    yield fake
    paypal.transport = None


def step(client: TestClient, where: str) -> str:
    """Follow a redirect to its page's path."""
    return re.sub(r"^https?://[^/]+", "", where)


def fill(client: TestClient, answers: dict[str, str] = SAM, email: str = "sam@example.com") -> str:
    """From the cart to the last page, answering everything. Returns the checkout's path."""
    page = client.get("/store/cart").text
    start = re.search(r'href="(/store/checkout/[^"]+)"', page)
    assert start, page
    path = start.group(1)
    at = step(client, client.get(path, follow_redirects=False).headers["location"])
    for _ in range(12):
        if at.endswith("/pay"):
            return path
        data = {"email": email, "name": "Sam Lee"} if at.endswith("/you") else answers
        r = client.post(at, data=data, follow_redirects=False)
        assert r.status_code == 303, r.text
        at = step(client, r.headers["location"])
    raise AssertionError(at)


def pay(client: TestClient, path: str, how: str = "stripe", **more: str) -> httpx.Response:
    page = client.get(f"{path}/pay").text
    total = re.search(r'name="total" value="(\d+)"', page)
    assert total, page
    ticks = {name: "1" for name in re.findall(r'name="(agree_\d+)"', page)}
    return client.post(
        f"{path}/pay", data={"total": total.group(1), "with": how, **ticks, **more}, follow_redirects=False
    )


def latest(client: TestClient, auth: dict[str, str]) -> dict[str, Any]:
    found = client.get("/api/v1/orders", headers=auth).json()["data"][0]
    result: dict[str, Any] = client.get(f"/api/v1/orders/{found['id']}", headers=auth).json()
    return result


def buyers_link(settings: Settings, to: str = "sam@example.com") -> str:
    mail = [m for m in outbox(settings) if m["to"] == to][-1]
    found = re.search(r"http://localhost:8080(/store/order/\S+)", mail["text"])
    assert found, mail["text"]
    return found.group(1)


def test_two_reports_with_different_birth_details_in_one_order(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, settings: Settings
) -> None:
    product(delivery="made", questions=BIRTH)
    for _ in range(2):
        assert client.post("/store/add", data={"product": "natal-report"}).status_code == 200
    path = re.search(r"/store/checkout/[^\"]+", client.get("/store/cart").text)
    assert path
    checkout = path.group(0)
    first = step(client, client.get(checkout, follow_redirects=False).headers["location"])
    second = step(client, client.post(first, data=SAM, follow_redirects=False).headers["location"])
    alex = {**SAM, "name": "Alex", "birth_time": "", "birth_time_unknown": "1", "birth_place": "Perth, Scotland, GB"}
    you = step(client, client.post(second, data=alex, follow_redirects=False).headers["location"])
    assert you.endswith("/you")
    client.post(you, data={"email": "Sam@Example.com", "name": "Sam Lee"})
    page = client.get(f"{checkout}/pay").text
    assert "Natal Report 1" in page and "Natal Report 2" in page and "Not known" in page and "Europe/London" in page
    r = pay(client, checkout)
    assert r.headers["location"].startswith("https://checkout.stripe.com/")
    session = stripe.pay(r.headers["location"])
    assert session["amount_total"] == 15800 and session["form"]["customer_email"] == "sam@example.com"
    assert pretend.stripe_says(client, "checkout.session.completed", session) == 204
    assert pretend.stripe_says(client, "checkout.session.completed", session) == 204  # told twice
    assert pretend.stripe_says(client, "checkout.session.completed", session, "evt_2") == 204  # and again
    all_orders = client.get("/api/v1/orders", headers=auth).json()
    assert all_orders["count"] == 1
    order = latest(client, auth)
    assert (order["number"], order["status"], order["total"]) == (1001, "paid", 15800)
    a, b = (dict((x["key"], x["value"]) for x in i["answers"]) for i in order["items"])
    assert a["birth_time"] == {"known": True, "time": "06:42"} and a["birth_place"]["time_zone"] == "Australia/Perth"
    assert b["birth_time"] == {"known": False, "time": None} and b["birth_place"]["region"] == "Scotland"
    assert len([m for m in outbox(settings) if m["to"] == "sam@example.com"]) == 1
    assert "0 items" in client.get("/store/").text  # the cart's done with


def test_answers_are_sealed_and_go_in_time(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, settings: Settings
) -> None:
    product(delivery="made", questions=BIRTH)
    client.post("/store/add", data={"product": "natal-report"})
    session = stripe.pay(pay(client, fill(client)).headers["location"])
    pretend.stripe_says(client, "checkout.session.completed", session)
    raw = b"".join(p.read_bytes() for p in default_account(settings).folder.glob("shop.db*"))
    assert b"1985-03-14" not in raw and b"Fremantle" not in raw
    item = latest(client, auth)["items"][0]
    client.post(f"/api/v1/items/{item['id']}/files", files={"file": ("natal.pdf", b"%PDF-9")}, headers=auth)
    conn = account_db(settings)
    assert orders.tidy(conn) == 0
    conn.execute("UPDATE order_items SET delivered_at = '2026-01-01T00:00:00.000Z'")
    assert orders.tidy(conn) == 1
    conn.close()
    item = latest(client, auth)["items"][0]
    assert item["answers"] == [] and item["answers_gone"]


def test_a_report_made_by_hand_and_refunded(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, settings: Settings
) -> None:
    product(delivery="made", questions=BIRTH)
    client.post("/store/add", data={"product": "natal-report"})
    pretend.stripe_says(client, "checkout.session.completed", stripe.pay(pay(client, fill(client)).headers["location"]))
    assert client.get("/api/v1/dashboard", headers=auth).json()["figures"]["to_do"] == 1
    order = latest(client, auth)
    item = order["items"][0]
    link = buyers_link(settings)
    assert "Download" not in client.get(link).text
    assert client.post(f"/api/v1/items/{item['id']}/deliver", headers=auth).status_code == 409  # no file yet
    r = client.post(f"/api/v1/items/{item['id']}/files", files={"file": ("natal.pdf", b"%PDF-9")}, headers=auth)
    assert r.json()["status"] == "delivered"
    emails = [m for m in outbox(settings) if m["to"] == "sam@example.com"]
    assert emails[-1]["subject"] == "Your Natal Report is ready"
    # Sending a corrected file replaces it, and tells nobody.
    client.post(f"/api/v1/items/{item['id']}/files", files={"file": ("natal.pdf", b"%PDF-10")}, headers=auth)
    assert len([m for m in outbox(settings) if m["to"] == "sam@example.com"]) == len(emails)
    page = client.get(buyers_link(settings)).text
    file = re.search(r'href="(/store/order/[^"]+/file/[^"]+)"', page)
    assert file and client.get(file.group(1)).content == b"%PDF-10"
    assert latest(client, auth)["status"] == "completed"
    r = client.post(f"/api/v1/orders/{order['id']}/refund", json={}, headers=auth)
    assert r.json()["status"] == "refunded" and stripe.refunds[0]["amount"] == "7900"
    assert client.get(file.group(1)).status_code == 404
    # Stripe saying so afterwards changes nothing.
    pretend.stripe_says(
        client, "charge.refunded", {"payment_intent": order["payment"], "amount_refunded": 7900}, "evt_9"
    )
    assert latest(client, auth)["refunded"] == 7900


def test_coming_back_first_is_enough(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe
) -> None:
    file_id = upload(client, auth)
    product("Guide", 2000, delivery="download", files=[file_id])
    client.post("/store/add", data={"product": "guide"})
    r = pay(client, fill(client))
    session = stripe.sessions[r.headers["location"].rpartition("/")[2]]
    back = step(client, session["form"]["success_url"])
    assert "waiting to hear" in client.get(back).text  # being there proves nothing
    stripe.pay(r.headers["location"])
    page = client.get(back).text  # straight to the order, in the browser that paid
    assert "Thank you" in page and "Download guide.pdf" in page
    assert latest(client, auth)["status"] == "completed"


def test_a_wrong_amount_or_signature_pays_for_nothing(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe
) -> None:
    product("Mug", 1500)
    client.post("/store/add", data={"product": "mug"})
    session = stripe.pay(pay(client, fill(client)).headers["location"])
    assert pretend.stripe_says(client, "checkout.session.completed", session, secret="whsec_wrong") == 400
    pretend.stripe_says(client, "checkout.session.completed", {**session, "amount_total": 1})
    assert client.get("/api/v1/orders", headers=auth).json()["count"] == 0


def test_paypal(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], pp: pretend.PayPal, settings: Settings
) -> None:
    product("Mug", 1500)
    product("Tea", 900)
    client.post("/store/add", data={"product": "mug", "quantity": "2"})
    client.post("/store/add", data={"product": "tea"})
    path = fill(client)
    r = pay(client, path, "paypal")
    pp.agree(r.headers["location"])
    order = pp.orders[r.headers["location"].rpartition("token=")[2]]
    assert order["purchase_units"][0]["amount"] == {"currency_code": "AUD", "value": "39.00"}
    back = step(client, order["back"]["return_url"])
    assert "Thank you" in client.get(back).text
    client.get(back)
    said = {"id": f"CAP{order['id']}", "supplementary_data": {"related_ids": {"order_id": order["id"]}}}
    assert pretend.paypal_says(client, "PAYMENT.CAPTURE.COMPLETED", said) == 204
    assert pretend.paypal_says(client, "PAYMENT.CAPTURE.COMPLETED", said, sig="bad") == 400
    assert pp.captures == 1 and client.get("/api/v1/orders", headers=auth).json()["count"] == 1
    bought = latest(client, auth)
    tea = next(i for i in bought["items"] if i["name"] == "Tea")
    r2 = client.post(f"/api/v1/orders/{bought['id']}/refund", json={"items": [tea["id"]]}, headers=auth).json()
    assert pp.refunds == [{"amount": {"currency_code": "AUD", "value": "9.00"}}]
    assert r2["status"] == "paid" and [i["status"] for i in r2["items"]] == ["waiting", "refunded"]


def test_paypal_refuses(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], pp: pretend.PayPal
) -> None:
    product("Mug", 1500)
    client.post("/store/add", data={"product": "mug"})
    r = pay(client, fill(client), "paypal")
    pp.agree(r.headers["location"])
    pp.refuse = "INSTRUMENT_DECLINED"
    back = step(client, next(iter(pp.orders.values()))["back"]["return_url"])
    assert "You haven&#39;t been charged" in client.get(back).text


def test_what_changes_while_they_shop(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe
) -> None:
    mug, tea = product("Mug", 1500), product("Tea", 900)
    client.post("/store/add", data={"product": "mug"})
    client.post("/store/add", data={"product": "tea"})
    path = fill(client)
    client.patch(f"/api/v1/products/{mug['id']}", json={"price": 1800}, headers=auth)
    r = client.post(f"{path}/pay", data={"total": "2400", "with": "stripe"})
    assert r.status_code == 409 and "The total has changed" in r.text and "It was $15" in r.text
    client.patch(f"/api/v1/products/{tea['id']}", json={"status": "sold_out"}, headers=auth)
    assert "Tea" not in client.get(f"{path}/pay").text
    assert client.post("/store/add", data={"product": "tea"}).status_code == 409


def test_terms_have_to_be_agreed_to_and_are_kept(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe
) -> None:
    shared = client.post("/api/v1/sections", json={"title": "Terms", "content": {"body": "No refunds on *made* reports."}, "agree": True}, headers=auth).json()  # fmt: skip
    p = product("Report", 5000, sections=[{"shared_id": shared["id"]}, {"section": {"title": "Blank"}}])
    assert [s["title"] for s in p["sections"]] == ["Terms", "Blank"]
    client.post("/store/add", data={"product": "report"})
    path = fill(client)
    r = client.post(f"{path}/pay", data={"total": "5000", "with": "stripe"})
    assert r.status_code == 422 and "Tick the box" in r.text
    session = stripe.pay(pay(client, path).headers["location"])
    client.put(f"/api/v1/sections/{shared['id']}", json={"title": "Terms", "content": {"body": "New words."}, "agree": True}, headers=auth)  # fmt: skip
    pretend.stripe_says(client, "checkout.session.completed", session)
    assert latest(client, auth)["agreements"][0]["body"] == "No refunds on *made* reports."


def test_a_town_that_isnt_clear(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe
) -> None:
    product(delivery="made", questions=BIRTH)
    client.post("/store/add", data={"product": "natal-report"})
    path = re.search(r"/store/checkout/[^\"]+", client.get("/store/cart").text)
    assert path
    at = step(client, client.get(path.group(0), follow_redirects=False).headers["location"])
    r = client.post(at, data={**SAM, "birth_place": "Perth"})
    assert r.status_code == 422 and "Which one is it?" in r.text and "Perth WA, AU" in r.text
    r = client.post(at, data={**SAM, "birth_place": "Nowhereville Creek"})
    assert "couldn't find that town" in r.text
    r = client.post(at, data={**SAM, "birth_place": "Nowhereville Creek", "birth_place_as_typed": "Nowhereville Creek"}, follow_redirects=False)  # fmt: skip
    assert r.status_code == 303
    client.post(step(client, r.headers["location"]), data={"email": "sam@example.com", "name": "Sam"})
    pretend.stripe_says(
        client, "checkout.session.completed", stripe.pay(pay(client, path.group(0)).headers["location"])
    )
    order = latest(client, auth)
    item = order["items"][0]
    assert item["check_place"]
    form = {**SAM, "birth_place": "Fremantle"}
    fixed = client.put(f"/api/v1/items/{item['id']}/answers", json={"answers": form}, headers=auth)
    assert fixed.status_code == 200, fixed.text
    assert not fixed.json()["items"][0]["check_place"]


def test_discount_codes(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe
) -> None:
    mug, _tea = product("Mug", 1500), product("Tea", 999)
    made = client.post("/api/v1/discounts", json={"code": "summer 20", "value": 20, "products": [mug["id"]], "max_uses": 1}, headers=auth)  # fmt: skip
    assert made.json()["code"] == "SUMMER20"
    client.post("/store/add", data={"product": "mug"})
    client.post("/store/add", data={"product": "tea"})
    path = fill(client)
    assert "know that code" in client.post(f"{path}/code", data={"code": "NOPE"}).text
    assert "−$3" in client.post(f"{path}/code", data={"code": "summer20"}).text
    r = pay(client, path)
    session = stripe.pay(r.headers["location"])
    assert session["amount_total"] == 2199
    pretend.stripe_says(client, "checkout.session.completed", session)
    order = latest(client, auth)
    assert order["discount"] == 300 and sum(i["paid"] for i in order["items"]) == 2199
    client.post("/store/add", data={"product": "mug"})
    assert "used up" in client.post(f"{fill(client)}/code", data={"code": "SUMMER20"}).text


def test_a_gift_bought_and_used_by_someone_else(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, settings: Settings
) -> None:
    product(delivery="made", questions=BIRTH, giftable=True)
    client.post("/store/add", data={"product": "natal-report"})
    gift = {"for": "gift", "gift_to": "Alex", "gift_message": "Happy birthday"}
    session = stripe.pay(pay(client, fill(client, gift)).headers["location"])
    pretend.stripe_says(client, "checkout.session.completed", session)
    assert latest(client, auth)["status"] == "completed"  # nothing to make until it's used
    page = client.get(buyers_link(settings)).text
    card = re.search(r'href="(/store/order/[^"]+/gift/[^"]+)"', page)
    assert card
    shown = client.get(card.group(1)).text
    code = re.search(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", shown)
    assert code and "Happy birthday" in shown and "$" not in shown.split("<main")[1].split("</main")[0]
    client.cookies.clear()
    r = client.post("/store/redeem", data={"code": code.group(0).lower().replace("-", " ")}, follow_redirects=False)
    at = step(client, client.get(step(client, r.headers["location"]), follow_redirects=False).headers["location"])
    you = step(client, client.post(at, data=SAM, follow_redirects=False).headers["location"])
    client.post(you, data={"email": "alex@example.com", "name": "Alex"})
    checkout = you.removesuffix("/you")
    done = client.post(f"{checkout}/pay", data={"total": "0", "with": "free"})
    assert done.status_code == 200 and "Thank you" in done.text
    second = latest(client, auth)
    assert second["total"] == 0 and second["email"] == "alex@example.com" and second["items"][0]["status"] == "waiting"
    assert "used already" in client.post("/store/redeem", data={"code": code.group(0)}).text


def test_links_run_out_and_can_be_asked_for_again(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, settings: Settings
) -> None:
    product("Guide", 2000, delivery="download", files=[upload(client, auth)])
    client.post("/store/add", data={"product": "guide"})
    pretend.stripe_says(client, "checkout.session.completed", stripe.pay(pay(client, fill(client)).headers["location"]))
    link = buyers_link(settings)
    conn = account_db(settings)
    conn.execute("UPDATE order_links SET expires_at = '2026-01-01T00:00:00.000Z'")
    conn.close()
    assert "This link has run out" in client.get(link).text
    assert "We&#39;ve emailed you a new one" in client.post(f"{link}/link").text or "emailed you a new one" in client.post(f"{link}/link").text  # fmt: skip
    assert "Download guide.pdf" in client.get(buyers_link(settings)).text


def test_forgetting_a_buyer(
    client: TestClient, auth: dict[str, str], product: Callable[..., Any], stripe: pretend.Stripe, settings: Settings
) -> None:
    product("Guide", 2000, delivery="download", files=[upload(client, auth)])
    client.post("/store/add", data={"product": "guide"})
    pretend.stripe_says(client, "checkout.session.completed", stripe.pay(pay(client, fill(client)).headers["location"]))
    link, order = buyers_link(settings), latest(client, auth)
    gone = client.post(f"/api/v1/orders/{order['id']}/forget", headers=auth).json()
    assert gone["email"] == "" and gone["total"] == 2000 and "sam@" not in str(gone)
    assert client.get(link).status_code == 404


def test_places(settings: Settings, client: TestClient) -> None:
    assert places.find(settings, "perth")[0]["label"] == "Perth WA, AU"
    assert places.find(settings, "trenton nj")[0]["label"] == "Trenton NJ, US"
    assert places.find(settings, "sao paulo")[0]["time_zone"] == "America/Sao_Paulo"
    assert places.find(settings, "New York")[0]["country"] == "US"
    assert places.find(settings, "x") == []
    assert client.get("/api/v1/health").status_code == 200
