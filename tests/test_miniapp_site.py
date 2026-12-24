"""Telegram Mini App для utilio.cc: страница, initData-вход и cookie сессии."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from cabinet.app import COOKIE_NAME, build_app
from cabinet.bot_client import BotError, BotUnreachable, IssuedSession
from tests.fakes import FakeApi

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
MAIL = "user@example.com"


def _setup():
    api = FakeApi()
    account = api.create_account(chat_id=55501, mail=MAIL, mail_verified_at=NOW)
    calls = []

    def miniapp_login(init_data: str) -> int:
        calls.append(("init", init_data))
        if init_data == "expired":
            raise BotError("init_data_expired", "истёк", status=401)
        if init_data == "no-consent":
            raise BotError("consent_required", "согласие", status=403)
        if init_data == "boom":
            raise BotUnreachable("бот недоступен")
        return account.id

    def create_session(account_id: int) -> IssuedSession:
        calls.append(("session", account_id))
        return IssuedSession(
            token="issued-session-token",
            account_id=account_id,
            expires_at=NOW + timedelta(days=60),
        )

    api.miniapp_login = miniapp_login
    api.create_session_for_account = create_session
    api.issue_handoff = lambda account_id, audience="web": {
        "url": f"https://utilio.cc/{'a' if audience == 'android' else 'h'}/fallback-ticket",
        "audience": audience,
        "expires_at": "2026-12-24T12:02:00Z",
    }
    app = build_app(store=api, now=lambda: NOW)
    return api, app, account, calls


def test_miniapp_page_has_telegram_script_initdata_and_no_indexing():
    _api, app, _account, _calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/miniapp?next=/routes")

    assert response.status_code == 200
    html = response.text
    assert "telegram-web-app.js" in html
    assert "initData" in html and "/miniapp/auth" in html
    assert 'data-next="/routes"' in html
    robots = client.get("/robots.txt").text
    assert "Disallow: /miniapp" in robots


def test_miniapp_page_redirects_signed_in_user_to_safe_target():
    _api, app, account, _calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)

    safe = client.get("/miniapp?next=/routes", follow_redirects=False)
    assert safe.status_code == 303 and safe.headers["location"] == "/routes"

    unsafe = client.get("/miniapp?next=https://evil.example", follow_redirects=False)
    assert unsafe.status_code == 303 and unsafe.headers["location"] == "/subscriptions"


def test_miniapp_auth_verifies_initdata_sets_cookie_and_redirects():
    _api, app, account, calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/miniapp/auth",
        data={"init_data": "valid", "next": "/routes"},
        headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "redirect": "/routes",
        "fallback_url": "https://utilio.cc/h/fallback-ticket",
    }
    assert calls == [("init", "valid"), ("session", account.id)]
    set_cookie = response.headers.get("set-cookie", "")
    assert set_cookie.startswith(f"{COOKIE_NAME}=issued-session-token")
    assert "HttpOnly" in set_cookie
    assert "Max-Age=" in set_cookie
    assert response.headers.get("cache-control") == "no-store"


def test_miniapp_auth_sanitizes_next_and_requires_same_origin():
    _api, _app, _account, calls = _setup()
    client = TestClient(_app, raise_server_exceptions=False)

    bad_origin = client.post(
        "/miniapp/auth",
        data={"init_data": "valid"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403 and calls == []

    safe_next = client.post(
        "/miniapp/auth",
        data={"init_data": "valid", "next": "https://evil.example"},
    )
    assert safe_next.status_code == 200
    assert safe_next.json()["redirect"] == "/subscriptions"


def test_miniapp_auth_returns_clear_errors():
    _api, app, _account, _calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)

    missing = client.post("/miniapp/auth", data={"init_data": ""})
    assert missing.status_code == 400 and missing.json()["ok"] is False

    expired = client.post("/miniapp/auth", data={"init_data": "expired"})
    assert expired.status_code == 401 and "устарел" in expired.json()["message"]

    consent = client.post("/miniapp/auth", data={"init_data": "no-consent"})
    assert consent.status_code == 403 and "/start" in consent.json()["message"]

    down = client.post("/miniapp/auth", data={"init_data": "boom"})
    assert down.status_code == 503 and down.json()["ok"] is False


def test_miniapp_session_check_reports_cookie_state():
    _api, app, account, _calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)

    guest = client.get("/miniapp/session")
    assert guest.status_code == 401 and guest.json() == {"ok": False}

    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)
    signed = client.get("/miniapp/session")
    assert signed.status_code == 200 and signed.json() == {"ok": True}
    assert signed.headers.get("cache-control") == "no-store"


def test_account_back_link_returns_to_cabinet_not_landing():
    """Внутри Mini App «Назад» с /account не должен уводить на лендинг /"."""
    _api, app, account, _calls = _setup()
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)

    html = client.get("/account").text

    assert 'class="back" href="/subscriptions"' in html
    assert 'class="back" href="/"' not in html
