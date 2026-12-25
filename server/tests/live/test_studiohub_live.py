"""Shop behind a real StudioHub and a real Caddy 2.10: the gateway signs people in and names the
account, the hub's job runner provisions the account and pushes people with signed calls, someone
buys something, and a script with an API key gets in, with nobody signed in to the hub, and forged
headers never arrive.

Needs a Python with StudioHub installed (STUDIOHUB_PYTHON, e.g. the venv of a studio_hub checkout's
server/) and a Caddy 2.10+ binary (SHOP_CADDY); skipped otherwise:

    STUDIOHUB_PYTHON=../studio_hub/.venv/bin/python SHOP_CADDY=$(which caddy) pytest tests/live

With PLAYWRIGHT_CHROMIUM (a Chromium or Chrome binary) it also opens Shop in a browser.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

HUB_PYTHON = os.environ.get("STUDIOHUB_PYTHON", "")
CADDY = os.environ.get("SHOP_CADDY", "")
pytestmark = pytest.mark.skipif(not (HUB_PYTHON and CADDY), reason="needs STUDIOHUB_PYTHON and SHOP_CADDY")

WEB = Path(__file__).resolve().parents[3] / "web" / "dist"
OWNER = {
    "business_name": "Acme Clinic",
    "username": "acme-clinic",
    "name": "Ada Owner",
    "email": "ada@example.com",
    "password": "correct horse battery",
}
PAGE = {"Accept": "text/html"}
FORGED = {"X-Studio-User": "usr_FORGED", "X-Studio-Role": "owner", "X-Studio-Account": "someone-else"}
"""Headers a browser might send to pretend; Caddy drops them, and the hub sends the real ones."""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait(url: str) -> None:
    for _ in range(150):
        try:
            httpx.get(url, timeout=0.5)
            return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError(f"{url} never came up")


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    from studioapps.shop.hub import MANIFEST

    tmp = tmp_path_factory.mktemp("live")
    hub_port, app_port, gate_port = _free_port(), _free_port(), _free_port()
    gate = f"http://127.0.0.1:{gate_port}"
    hub_env = {**os.environ, "STUDIOHUB_DATA_DIR": str(tmp / "hub"), "STUDIOHUB_BASE_URL": gate}
    hub_cli = [HUB_PYTHON, "-m", "studiohub.cli"]
    procs = [subprocess.Popen([*hub_cli, "serve", "--port", str(hub_port)], env=hub_env, stderr=subprocess.DEVNULL)]
    try:
        _wait(f"http://127.0.0.1:{hub_port}/_hub/health")
        httpx.post(f"http://127.0.0.1:{hub_port}/_hub/setup", json=OWNER).raise_for_status()
        manifest = tmp / "manifest.json"
        manifest.write_text(json.dumps(MANIFEST))
        credential = tmp / "credential"
        subprocess.run(
            [*hub_cli, "register-app", "--manifest", str(manifest), "--upstream", f"http://127.0.0.1:{app_port}",
             "--all", "--credential-file", str(credential)],
            env=hub_env, check=True, capture_output=True,
        )  # fmt: skip
        app_env = {
            **os.environ,
            "STUDIO_HUB": "on",
            "STUDIO_BASE_PATH": "/shop",
            "STUDIO_GATEWAY_IPS": "127.0.0.1",
            "STUDIO_HUB_URL": f"http://127.0.0.1:{hub_port}",
            "STUDIO_APP_CREDENTIAL": credential.read_text().strip(),
            "SHOP_BASE_URL": f"{gate}/shop",
            "SHOP_DATA_DIR": str(tmp / "hub" / "accounts"),
            "SHOP_WEB_DIR": str(WEB),
        }
        procs.append(
            subprocess.Popen(
                [sys.executable, "-m", "studioapps.shop.cli", "serve", "--port", str(app_port)],
                env=app_env,
                stderr=subprocess.DEVNULL,
            )
        )
        _wait(f"http://127.0.0.1:{app_port}/_studio/health")
        generated = subprocess.run(
            [*hub_cli, "caddyfile", "--site", f":{gate_port}", "--hub", f"127.0.0.1:{hub_port}"],
            env=hub_env, check=True, capture_output=True, text=True,
        ).stdout  # fmt: skip
        caddyfile = tmp / "Caddyfile"
        caddyfile.write_text("{\n\tadmin off\n}\n" + generated)
        procs.append(
            subprocess.Popen(
                [CADDY, "run", "--config", str(caddyfile), "--adapter", "caddyfile"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        _wait(f"{gate}/_hub/health")
        yield {"gate": gate, "data": tmp / "hub" / "accounts", "app": f"http://127.0.0.1:{app_port}",
               "hub": f"http://127.0.0.1:{hub_port}"}  # fmt: skip
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            proc.wait(timeout=10)


def _signed_in(gate: str) -> tuple[httpx.Client, str]:
    client = httpx.Client(base_url=gate, follow_redirects=False)
    response = client.post("/_hub/login", json={"email": OWNER["email"], "password": OWNER["password"]})
    response.raise_for_status()
    return client, str(response.json()["csrf_token"])


def _until(check: Any, what: str) -> None:
    # The hub's jobs run in the background; a busy CI runner can take a while to get to them.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.2)
    raise AssertionError(what)


def test_the_hub_provisions_the_account(stack: dict[str, Any]) -> None:
    """The hub's job runner calls /_studio/…/provision, signed with its key: the account's
    database appears in its folder, and the logins database in the app's own."""
    database = stack["data"] / "acme-clinic" / "shop" / "shop.db"
    _until(database.exists, "the hub never provisioned the account")
    assert (stack["data"] / "_apps" / "shop" / "shop.db").is_file()


def test_signed_in_through_the_gateway(stack: dict[str, Any]) -> None:
    owner, csrf = _signed_in(stack["gate"])
    change = {"X-CSRF-Token": csrf}
    me = owner.get("/_hub/session").json()["user"]
    owner.put(f"/_hub/users/{me['id']}/apps/shop", json={"role": "owner"}, headers=change).raise_for_status()

    status = owner.get("/shop/api/v1/auth/status", headers=FORGED).json()
    assert status["hub"] and not status["setup_required"]
    session = status["user"]
    assert session["user"]["email"] == OWNER["email"] and session["csrf_token"] == csrf
    assert session["account"]["role"] == "owner" and session["account"]["name"] == "acme-clinic"

    page = owner.get("/shop/products", headers=PAGE)
    assert page.status_code == 200 and '<script src="/_hub/bar.js" defer></script>' in page.text
    assert page.headers["x-frame-options"] == "SAMEORIGIN"

    body = {"name": "Mug", "price": 0}
    assert owner.post("/shop/api/v1/products", json=body).status_code == 403  # no security token
    made = owner.post("/shop/api/v1/products", json=body, headers=change)
    assert made.status_code == 201, made.text
    live = owner.patch(f"/shop/api/v1/products/{made.json()['id']}", json={"status": "live"}, headers=change)
    assert live.status_code == 200, live.text

    # Signing in and people are the hub's.
    assert owner.post("/shop/api/v1/auth/logout", headers=change).status_code == 409


def test_buying_and_scripts_get_through(stack: dict[str, Any]) -> None:
    """Someone who isn't signed in to anything buys something free, start to finish."""
    owner, csrf = _signed_in(stack["gate"])
    shop = f"{stack['gate']}/shop/store"
    assert owner.get("/shop/api/v1/settings/store").json()["url"] == shop
    buyer = httpx.Client(base_url=stack["gate"], follow_redirects=True)
    assert "Mug" in buyer.get("/shop/store/", headers={**PAGE, **FORGED}).text
    assert buyer.get("/shop/store/static/store.css").status_code == 200
    assert buyer.post("/shop/store/stripe/webhook", content=b"{}").status_code == 400  # it arrives; it isn't Stripe
    cart = buyer.post("/shop/store/add", data={"product": "mug"})
    found = re.search(r"/shop/store/checkout/[^\"]+", cart.text)
    assert found, cart.text
    you = buyer.get(found.group(0))
    pay = buyer.post(str(you.url), data={"email": "jane@example.com", "name": "Jane Smith"})
    assert "Mug" in pay.text and str(pay.url).endswith("/pay"), pay.text
    done = buyer.post(str(pay.url), data={"total": "0", "with": "free"})
    assert "Thank you" in done.text, done.text

    key = owner.post(
        "/shop/api/v1/api-keys", json={"name": "script", "scopes": ["read"]}, headers={"X-CSRF-Token": csrf}
    )
    assert key.status_code == 201, key.text
    anon = httpx.Client(base_url=stack["gate"], follow_redirects=False)
    listed = anon.get("/shop/api/v1/orders", headers={"Authorization": f"Bearer {key.json()['token']}"})
    assert listed.status_code == 200 and listed.json()["data"][0]["email"] == "jane@example.com"

    # The team's pages and API are not public.
    assert anon.get("/shop/products", headers=PAGE).status_code == 302
    assert anon.get("/shop/api/v1/orders").status_code == 401


def test_the_hubs_own_calls_are_never_reachable_through_the_gateway(stack: dict[str, Any]) -> None:
    anon = httpx.Client(base_url=stack["gate"])
    assert anon.get("/shop/_studio/manifest").status_code == 404


def test_home_figures(stack: dict[str, Any]) -> None:
    """StudioHub's Home asks for the account's figures with a signed call and shows them."""
    owner, _ = _signed_in(stack["gate"])

    def shown() -> bool:
        home = owner.get("/_hub/me/home").json()
        return "Orders to do" in json.dumps(home)

    _until(shown, f"Shop's figures never reached Home: {owner.get('/_hub/me/home').text[:500]}")


def test_the_business_name_comes_from_the_hub(stack: dict[str, Any]) -> None:
    """Set once in StudioHub's Business settings, it reaches Shop and is read-only there."""
    owner, csrf = _signed_in(stack["gate"])
    change = {"X-CSRF-Token": csrf}
    owner.put(
        "/_hub/account/settings/profile", json={"business_name": "Acme Clinic"}, headers=change
    ).raise_for_status()
    owner.put("/_hub/account/settings/regional", json={"time_zone": "Australia/Sydney", "date_format": "dmy"},
              headers=change).raise_for_status()  # fmt: skip

    def arrived() -> bool:
        name = owner.get("/shop/api/v1/auth/status").json()["user"]["account"]["name"]
        zone = owner.get("/shop/api/v1/settings").json()["general"]["timezone"]
        return bool(name == "Acme Clinic" and zone == "Australia/Sydney")

    _until(arrived, "the hub's business settings never reached Shop")
    refused = owner.patch("/shop/api/v1/accounts/current", json={"name": "Mine"}, headers=change)
    assert refused.status_code == 409, refused.text


def test_the_hubs_activity(stack: dict[str, Any]) -> None:
    """What was bought above is in the hub's activity feed."""
    owner, _ = _signed_in(stack["gate"])
    _until(
        lambda: "Jane Smith bought something" in owner.get("/_hub/me/home").text,
        f"Shop's events never reached the hub: {owner.get('/_hub/me/home').text[:800]}",
    )


def test_search_in_the_hub(stack: dict[str, Any]) -> None:
    owner, _ = _signed_in(stack["gate"])
    found = owner.get("/_hub/me/search", params={"q": "Jane Smith"}).json()
    results = [r for g in found["groups"] if g["app"] == "shop" for r in g["results"]]
    assert results and "Jane Smith" in json.dumps(results), found
    assert results[0]["link"].startswith("/shop/orders/ord_")


@pytest.mark.skipif(not os.environ.get("PLAYWRIGHT_CHROMIUM"), reason="needs PLAYWRIGHT_CHROMIUM")
def test_in_a_browser(stack: dict[str, Any], tmp_path: Path) -> None:
    """Signed in through the hub, Shop loads with StudioHub's bar and no Log out of its own;
    its links keep the base path. No script errors."""
    from playwright.sync_api import sync_playwright

    shots = Path(os.environ.get("SHOP_SHOTS", str(tmp_path)))
    shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ["PLAYWRIGHT_CHROMIUM"])
        errors: list[str] = []
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        signed = context.request.post(
            f"{stack['gate']}/_hub/login", data={"email": OWNER["email"], "password": OWNER["password"]}
        )
        assert signed.ok, signed.text()
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{stack['gate']}/shop/orders?tab=all")
        page.wait_for_selector(".app-bar")
        page.wait_for_selector("#studiohub-bar")
        assert page.get_by_text("Log out").count() == 0  # the hub signs people out
        page.get_by_text("Jane Smith").first.click()
        page.wait_for_load_state("networkidle")
        assert page.url.startswith(f"{stack['gate']}/shop/orders/")  # in-app links keep the base path
        page.screenshot(path=str(shots / "hub-person.png"))
        page.goto(f"{stack['gate']}/shop/users")
        page.wait_for_load_state("networkidle")
        assert page.get_by_text("Add someone").count() == 0  # people are added in StudioHub
        page.screenshot(path=str(shots / "hub-users.png"))
        page.goto(f"{stack['gate']}/shop/settings")
        page.get_by_role("button", name="Business").click()
        page.get_by_text("Change in StudioHub").first.wait_for()
        page.screenshot(path=str(shots / "hub-settings.png"))
        browser.close()
    assert errors == []
