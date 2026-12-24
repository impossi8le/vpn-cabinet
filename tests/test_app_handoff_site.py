"""Быстрый вход «сайт → приложение» и API-билет «приложение → сайт»."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from cabinet.app import COOKIE_NAME, build_app
from tests.fakes import FakeApi

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
MAIL = "user@example.com"


def _setup(*, with_chat: bool = True, with_profile: bool = True):
    api = FakeApi()
    account = api.create_account(
        chat_id=555 if with_chat else None,
        mail=MAIL,
        mail_verified_at=NOW,
    )
    if with_profile:
        config = api.add_config(account.id, body="# fake .ovpn\n")
        api.add_subscription(
            account.id,
            name="Основное",
            status="active",
            expires_at=NOW + timedelta(days=30),
            config_id=config.id,
        )
    calls = []

    def fake_issue(account_id: int, audience: str = "android"):
        calls.append((account_id, audience))
        return {
            "url": f"https://utilio.cc/{'a' if audience == 'android' else 'h'}/ticket-1",
            "audience": audience,
            "expires_at": "2026-12-24T12:02:00Z",
        }

    api.issue_handoff = fake_issue
    app = build_app(store=api, now=lambda: NOW)
    return api, app, account, calls


def _signed_client(app, account_id: int) -> TestClient:
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account_id).token)
    return client


def test_connect_shows_app_login_form_only_for_linked_account() -> None:
    _api, app_linked, acc, _calls = _setup(with_chat=True)
    linked = _signed_client(app_linked, acc.id)
    html = linked.get("/connect").text
    assert 'action="/connect/open-app"' in html
    assert "Открыть в приложении — вход уже выполнен" in html

    _api2, app_email_only, acc2, _calls = _setup(with_chat=False)
    email_only = _signed_client(app_email_only, acc2.id)
    html2 = email_only.get("/connect").text
    assert 'action="/connect/open-app"' not in html2
    assert "после привязки Telegram" in html2


def test_open_app_redirects_to_fresh_android_ticket() -> None:
    _api, app, acc, calls = _setup()
    client = _signed_client(app, acc.id)

    response = client.post(
        "/connect/open-app",
        headers={"Origin": "http://testserver"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "https://utilio.cc/a/ticket-1"
    assert response.headers["cache-control"] == "no-store"
    assert calls == [(acc.id, "android")]


def test_open_app_guest_redirects_to_login() -> None:
    _api, app, _acc, _calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post("/connect/open-app", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_open_app_rejects_foreign_origin_without_issuing_ticket() -> None:
    _api, app, acc, calls = _setup()
    client = _signed_client(app, acc.id)

    response = client.post(
        "/connect/open-app",
        headers={"Origin": "https://evil.example"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert calls == []


def test_open_app_email_only_returns_clear_refusal() -> None:
    _api, app, acc, calls = _setup(with_chat=False)
    client = _signed_client(app, acc.id)

    response = client.post("/connect/open-app", follow_redirects=False)

    assert response.status_code == 409
    assert "привязки Telegram" in response.text
    assert calls == []


def test_api_handoff_issue_requires_bearer_and_returns_web_url() -> None:
    _api, app, acc, calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)
    token = app.state.sessions.sign_in(acc.id).token
    headers = {"Authorization": f"Bearer {token}"}

    no_auth = client.post("/api/v1/auth/handoff/issue", json={"audience": "web"})
    assert no_auth.status_code == 401

    response = client.post("/api/v1/auth/handoff/issue", json={"audience": "web"}, headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["url"] == "https://utilio.cc/h/ticket-1"
    assert body["audience"] == "web"
    assert calls == [(acc.id, "web")]


def test_api_handoff_issue_refuses_email_only_account() -> None:
    _api, app, acc, calls = _setup(with_chat=False)
    client = TestClient(app, raise_server_exceptions=False)
    token = app.state.sessions.sign_in(acc.id).token

    response = client.post(
        "/api/v1/auth/handoff/issue",
        json={"audience": "web"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "telegram_required"
    assert calls == []
