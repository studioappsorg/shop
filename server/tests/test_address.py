"""The shop on a name of the business's own (address.py; StudioHub's app addresses)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.shop import address, tenancy
from studioapps.shop.config import Settings
from studioapps.shop.db import connect
from studioapps.shop.store import home_url

from .hubkit import API, IDS, person, provision, signed, visitor
from .hubkit import _fresh as _fresh
from .hubkit import app as app
from .hubkit import behind as behind

HOST = "shop.swanriveryoga.com"
AREA = "/shop/store"


def tell(app: TestClient, status: str, host: str = HOST) -> Any:
    listed = [{"name": "shop", "host": host, "status": status, "detail": "", "record": None}] if host else []
    r = app.put("/_studio/accounts/acme/addresses", json={"addresses": listed}, headers=signed())
    assert r.status_code == 200, r.text
    return r.json()


def where(behind: Settings) -> Any:
    return tenancy.place(behind, IDS["acme"])


def test_declared_to_the_hub(app: TestClient) -> None:
    declared = app.get("/_studio/manifest").json()["addresses"]
    assert declared == [{"name": "shop", "summary": "The shop's pages", "root": "/store/", "paths": []}]


def test_links_use_the_name_once_its_live(app: TestClient, behind: Settings) -> None:
    provision(app)
    assert home_url(behind, where(behind)).endswith(AREA)
    assert tell(app, "waiting")["status"] == "waiting"
    assert home_url(behind, where(behind)).endswith(AREA)  # not until it works
    tell(app, "live")
    assert home_url(behind, where(behind)) == f"https://{HOST}"
    assert home_url(behind, where(behind), own=False).endswith(AREA)  # payment webhooks stay put
    # Taken away: back to the hub's address.
    assert tell(app, "", host="")["host"] == ""
    assert home_url(behind, where(behind)).endswith(AREA)


def test_on_its_own_name_its_slash_is_the_shop(app: TestClient) -> None:
    provision(app)
    tell(app, "certificate")
    page = app.get(f"{AREA}/redeem", headers={**visitor(), "X-Studio-Address": HOST})
    assert page.status_code == 200
    assert 'action="/redeem"' in page.text and f'action="{AREA}/redeem"' not in page.text


def test_the_old_address_goes_on_to_the_name(app: TestClient) -> None:
    provision(app)
    tell(app, "certificate")
    assert app.get(f"{AREA}/redeem", headers=visitor(), follow_redirects=False).status_code == 200  # not yet
    tell(app, "live")
    r = app.get(f"{AREA}/order/abc?x=1", headers=visitor(), follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == f"https://{HOST}/order/abc?x=1"
    home = app.get(f"{AREA}/", headers=visitor(), follow_redirects=False)
    assert home.headers["location"] == f"https://{HOST}/"
    # Changes (a webhook, a form) aren't sent on.
    assert app.post(f"{AREA}/redeem", headers=visitor(), data={"code": "x"}, follow_redirects=False).status_code != 308


def test_choosing_a_name_asks_the_hub(app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    provision(app)
    asked: list[tuple[str, str, Any]] = []

    def hub(settings: Settings, method: str, account: str, path: str, body: Any = None) -> Any:
        asked.append((method, path, body))
        if method == "DELETE":
            return {}
        return {"host": HOST, "status": "waiting", "detail": "Waiting for the DNS record",
                "record": {"type": "A", "name": HOST, "value": "203.0.113.10"}}  # fmt: skip

    monkeypatch.setattr(address, "_hub", hub)
    r = app.put(f"{API}/settings/address", json={"host": HOST}, headers=person())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "waiting" and r.json()["record"]["value"] == "203.0.113.10"
    assert r.json()["url"].endswith(AREA) and r.json()["can_choose"]
    assert asked[0] == ("PUT", "/shop", {"host": HOST})
    assert app.post(f"{API}/settings/address/check", headers=person()).json()["status"] == "waiting"
    assert app.put(f"{API}/settings/address", json={"host": HOST}, headers=person(role="user")).status_code == 403
    gone = app.delete(f"{API}/settings/address", headers=person())
    assert gone.json()["host"] == "" and asked[-1][0] == "DELETE"


def test_an_older_hub(app: TestClient, behind: Settings) -> None:
    provision(app)
    conn = connect(where(behind).database_path)
    try:
        with pytest.raises(address.HubError) as failed:
            address.choose(behind, conn, "acme", HOST)
        assert failed.value.status in (409, 502)
    finally:
        conn.close()
