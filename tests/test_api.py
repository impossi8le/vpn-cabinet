"""Публичный JSON API мобильного приложения: почта и смена региона.

Тесты идут через настоящий HTTP-клиент, а не через список маршрутов: ручка,
которая зарегистрирована, но падает, здесь красная. Зависимости подставные —
ни сети, ни базы, как и в остальных тестах кабинета.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from cabinet.app import build_app
from cabinet.mail_sender import MailSender
from tests.fakes import FakeApi, FakeMailSender

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
MAIL = "user@example.com"
LINKED_MAIL = "linked@example.com"


@pytest.fixture
def fake_mail() -> FakeMailSender:
    return FakeMailSender()


@pytest.fixture
def client(fake_api: FakeApi, fake_mail: FakeMailSender) -> TestClient:
    app = build_app(
        store=fake_api,
        mail_sender=MailSender(sender="cabinet@example.com", transport=fake_mail),
        now=lambda: NOW,
    )
    return TestClient(app, raise_server_exceptions=False)


def _code(fake_mail: FakeMailSender, mail: str = MAIL) -> str:
    body = fake_mail.sent_to(mail)[-1]["body"]
    return "".join(ch for ch in body if ch.isdigit())[:6]


def _login(client: TestClient, fake_mail: FakeMailSender, mail: str = MAIL) -> dict:
    assert client.post("/api/v1/auth/email/request", json={"mail": mail}).status_code == 202
    response = client.post(
        "/api/v1/auth/email/verify",
        json={"mail": mail, "code": _code(fake_mail, mail)},
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def linked_account(fake_api: FakeApi, now: datetime):
    """Аккаунт с Telegram и почтой: регион меняется только у такого."""
    return fake_api.create_account(
        chat_id=123_456_789,
        mail=LINKED_MAIL,
        mail_verified_at=now,
    )


def test_request_code_returns_202_and_sends_letter(
    client: TestClient, fake_mail: FakeMailSender
) -> None:
    response = client.post("/api/v1/auth/email/request", json={"mail": MAIL})

    assert response.status_code == 202
    assert response.json()["status"] == "sent"
    assert len(fake_mail.sent_to(MAIL)) == 1


def test_empty_mail_is_bad_request(client: TestClient) -> None:
    response = client.post("/api/v1/auth/email/request", json={"mail": "  "})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_request"


def test_wrong_code_is_401_and_names_code(client: TestClient, fake_mail: FakeMailSender) -> None:
    client.post("/api/v1/auth/email/request", json={"mail": MAIL})

    response = client.post(
        "/api/v1/auth/email/verify",
        json={"mail": MAIL, "code": "000000"},
    )

    assert response.status_code == 401
    body = response.json()
    assert body["error"]["code"] == "invalid_code"
    assert body["error"]["attempts_left"] >= 0


def test_verify_returns_token_and_account(client: TestClient, fake_mail: FakeMailSender) -> None:
    body = _login(client, fake_mail)

    assert body["token"]
    assert body["account"]["mail"] == MAIL
    assert body["account"]["chat_id"] is None


def test_me_requires_bearer_and_reads_the_account(
    client: TestClient, fake_mail: FakeMailSender
) -> None:
    token = _login(client, fake_mail)["token"]

    assert client.get("/api/v1/me").status_code == 401
    response = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json()["account"]["mail"] == MAIL


def test_regions_are_read_and_requested_with_bearer(
    client: TestClient, fake_mail: FakeMailSender, linked_account
) -> None:
    token = _login(client, fake_mail, LINKED_MAIL)["token"]
    headers = {"Authorization": f"Bearer {token}"}

    options = client.get("/api/v1/regions", headers=headers)
    assert options.status_code == 200
    assert options.json()["targets"][0]["target"] == "GE_CLUSTER"

    created = client.post(
        "/api/v1/regions",
        json={"target": "GE_CLUSTER", "profile_id": 17},
        headers=headers,
    )
    assert created.status_code == 200
    request_id = created.json()["request_id"]
    assert request_id

    status = client.get(f"/api/v1/regions/{request_id}", headers=headers)
    assert status.status_code == 200
    assert status.json()["status"] == "queued"


def test_regions_for_email_only_account_is_telegram_required(
    client: TestClient, fake_mail: FakeMailSender
) -> None:
    token = _login(client, fake_mail)["token"]

    response = client.get(
        "/api/v1/regions",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "telegram_required"


def test_regions_without_token_is_401(client: TestClient) -> None:
    assert client.get("/api/v1/regions").status_code == 401
    assert client.post("/api/v1/regions", json={"target": "GE_CLUSTER"}).status_code == 401


def test_logout_revokes_the_token(client: TestClient, fake_mail: FakeMailSender) -> None:
    token = _login(client, fake_mail)["token"]
    headers = {"Authorization": f"Bearer {token}"}

    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/v1/me", headers=headers).status_code == 401
