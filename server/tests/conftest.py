from __future__ import annotations

import io
import json
import smtplib
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studioapps.shop import tenancy
from studioapps.shop.app import create_app
from studioapps.shop.auth import create_key, parse_scopes
from studioapps.shop.config import Place, Settings
from studioapps.shop.db import connect, transaction


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:  # runs startup (migrations)
        yield test_client


def default_account(settings: Settings) -> Place:
    existing = tenancy.places(settings)
    if existing:
        return existing[0]
    main = connect(settings.database_path)
    try:
        account_id = tenancy.create(settings, main, "Test account", None)
    finally:
        main.close()
    return tenancy.place(settings, account_id)


@pytest.fixture
def make_key(settings: Settings, client: TestClient) -> Callable[[str], dict[str, str]]:
    def make(scopes: str = "read write") -> dict[str, str]:
        where = default_account(settings)
        conn = connect(settings.database_path)
        with transaction(conn):
            key = create_key(conn, where.account_id, "test", parse_scopes(scopes))
        conn.close()
        return {"Authorization": f"Bearer {key.token}"}

    return make


@pytest.fixture
def auth(make_key: Callable[[str], dict[str, str]]) -> dict[str, str]:
    return make_key("read write send")


def picture(width: int = 1200, height: int = 800, colour: str = "#7aa7d8") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def product(client: TestClient, auth: dict[str, str]) -> Callable[..., dict[str, Any]]:
    """A product on sale."""

    def make(name: str = "Natal Report", price: int = 7900, **extra: Any) -> dict[str, Any]:
        r = client.post("/api/v1/products", json={"name": name, "price": price}, headers=auth)
        assert r.status_code == 201, r.text
        r = client.patch(f"/api/v1/products/{r.json()['id']}", json={"status": "live", **extra}, headers=auth)
        assert r.status_code == 200, r.text
        result: dict[str, Any] = r.json()
        return result

    return make


def upload(client: TestClient, auth: dict[str, str], name: str = "guide.pdf", data: bytes = b"%PDF-1") -> str:
    r = client.post("/api/v1/files/uploads", json={"filename": name, "size": len(data)}, headers=auth)
    assert r.status_code == 201, r.text
    start = r.json()
    assert client.put(f"/api/v1{start['url']}", content=data, headers=auth).status_code == 204
    done = client.post(f"/api/v1/files/uploads/{start['id']}/complete", headers=auth)
    assert done.status_code == 200, done.text
    return str(done.json()["id"])


def account_db(settings: Settings) -> sqlite3.Connection:
    return connect(default_account(settings).database_path)


def outbox(settings: Settings) -> list[dict[str, Any]]:
    """Emails queued, oldest first."""
    conn = account_db(settings)
    try:
        return [json.loads(r["message"]) for r in conn.execute("SELECT message FROM mail_queue ORDER BY rowid")]
    finally:
        conn.close()


def login(client: TestClient, email: str = "owner@example.com", password: str = "correct horse battery") -> str:
    """Set up the install through the API and return the CSRF token (cookie kept by client)."""
    response = client.post(
        "/api/v1/auth/setup",
        json={"name": "Owner", "email": email, "password": password, "account": "Acme"},
    )
    assert response.status_code == 200, response.text
    token: str = response.json()["csrf_token"]
    return token


class FakeSMTP:
    sent: ClassVar[list[Any]] = []

    def __init__(self, host: str, port: int, timeout: int = 0) -> None:
        self.host = host

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def starttls(self, **_: Any) -> None:
        return None

    def login(self, user: str, password: str) -> None:
        if password != "secret":
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    def send_message(self, message: Any) -> None:
        FakeSMTP.sent.append(message)


@pytest.fixture
def fake_smtp() -> Any:
    FakeSMTP.sent = []
    with mock.patch("smtplib.SMTP", FakeSMTP):
        yield FakeSMTP
