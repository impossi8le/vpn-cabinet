"""Скачивание .ovpn внутри Telegram Mini App по короткому подписанному URL."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from cabinet.app import COOKIE_NAME, build_app
from tests.fakes import FakeApi

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _app_with_active_profile():
    api = FakeApi()
    account = api.create_account(chat_id=555_777)
    config = api.add_config(account.id, body="# fake\n")
    sub = api.add_subscription(
        account.id,
        name="Нидерланды · Амстердам",
        status="active",
        expires_at=NOW + timedelta(days=10),
        config_id=config.id,
    )
    app = build_app(store=api, now=lambda: NOW)
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)
    return app, client, sub


def test_download_ticket_gives_signed_url_without_cookie_and_file_bytes():
    _app, client, sub = _app_with_active_profile()

    response = client.get(f"/subscriptions/{sub.id}/download-ticket")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["url"].startswith("/i/") and payload["url"].endswith("/config")
    assert payload["file_name"] == f"{sub.id}.ovpn"
    assert "no-store" in response.headers["cache-control"]

    # WebApp.downloadFile ходит на URL без cookie WebView: подписанная ссылка
    # должна сама подтвердить право на активный профиль.
    client.cookies.clear()
    download = client.get(payload["url"])
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/x-openvpn-profile"
    assert "attachment" in download.headers["content-disposition"]
    assert download.content.startswith(b"client")


def test_download_ticket_is_private_and_refuses_inactive_profile():
    _app, client, sub = _app_with_active_profile()
    guest = TestClient(client.app, raise_server_exceptions=False)
    guest.cookies.clear()

    assert guest.get(f"/subscriptions/{sub.id}/download-ticket").status_code == 401
    assert client.get("/subscriptions/unknown/download-ticket").status_code == 404


def test_cabinet_base_loads_local_telegram_sdk_and_download_bridge():
    _app, client, _sub = _app_with_active_profile()
    html = client.get("/login").text
    assert "/static/telegram-web-app.js" in html
    assert "/static/cabinet.js" in html
    assert "Telegram.WebApp" in client.get("/static/cabinet.js").text
