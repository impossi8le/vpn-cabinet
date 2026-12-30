"""Быстрое подключение: /connect, HTML-мост и одноразовый токен импорта."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from cabinet.app import COOKIE_NAME, build_app
from cabinet.mail_sender import MailSender
from tests.fakes import FakeApi, FakeMailSender

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
MAIL = "user@example.com"


def _client(fake_api: FakeApi, clock: list[datetime]) -> TestClient:
    app = build_app(
        store=fake_api,
        mail_sender=MailSender(sender="cabinet@example.com", transport=FakeMailSender()),
        now=lambda: clock[0],
    )
    client = TestClient(app, raise_server_exceptions=False)
    client.app_state = app.state  # type: ignore[attr-defined]
    return client


def _setup(*, active: bool = True) -> tuple[TestClient, FakeApi, list[datetime], int]:
    api = FakeApi()
    account = api.create_account(mail=MAIL, mail_verified_at=NOW)
    if active:
        config = api.add_config(account.id, body="# fake .ovpn\nclient\n")
        api.add_subscription(
            account.id,
            status="active",
            expires_at=NOW + timedelta(days=30),
            config_id=config.id,
        )
    clock = [NOW]
    client = _client(api, clock)
    token = client.app_state.sessions.sign_in(account.id).token
    client.cookies.set(COOKIE_NAME, token)
    return client, api, clock, account.id


def _import_token(html: str) -> str:
    match = re.search(r'openvpn://import-profile/https://utilio\.cc/i/([^"/]+)/config', html)
    assert match, "в HTML нет ссылки openvpn://import-profile/"
    return match.group(1)


def test_connect_requires_login() -> None:
    api = FakeApi()
    client = _client(api, [NOW])
    response = client.get("/connect", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_connect_without_subscription_offers_trial() -> None:
    client, _api, _clock, _id = _setup(active=False)
    response = client.get("/connect")
    assert response.status_code == 200
    assert "Активной подписки пока нет" in response.text
    assert "/buy/confirm?days=7&amp;devices=1&amp;free=1" in response.text
    assert "openvpn://import-profile/" not in response.text


def test_connect_with_active_subscription_shows_import_and_qr() -> None:
    client, _api, _clock, _id = _setup()
    response = client.get("/connect")
    html = response.text
    assert response.status_code == 200
    assert "Подключить VPN" in html
    assert "Открыть в OpenVPN Connect" in html
    assert "openvpn://import-profile/https://utilio.cc/i/" in html
    assert "devtab-android" in html and "devtab-ios" in html
    assert "devtab-windows" in html and "devtab-macos" in html
    assert "connect-qr" in html and "<svg" in html
    assert "Скачать .ovpn" in html
    _import_token(html)


def test_connect_import_token_serves_ovpn_without_cookie() -> None:
    client, _api, _clock, _id = _setup()
    token = _import_token(client.get("/connect").text)
    response = client.get(f"/i/{token}/config", follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-openvpn-profile")
    assert b"client" in response.content
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"


def test_connect_import_bridge_has_openvpn_deep_link() -> None:
    client, _api, _clock, _id = _setup()
    token = _import_token(client.get("/connect").text)
    response = client.get(f"/i/{token}")
    assert response.status_code == 200
    assert "Открыть в OpenVPN Connect" in response.text
    assert f"openvpn://import-profile/https://utilio.cc/i/{token}/config" in response.text
    assert "Скачать .ovpn" in response.text
    assert "не пересылайте" in response.text.lower()


def test_connect_import_token_is_rejected_when_tampered() -> None:
    client, _api, _clock, _id = _setup()
    token = _import_token(client.get("/connect").text)
    tampered = token[:-1] + ("0" if token[-1] != "0" else "1")
    response = client.get(f"/i/{tampered}/config")
    assert response.status_code == 410
    assert "Ссылка устарела" in response.text


def test_connect_import_token_expires() -> None:
    client, _api, clock, _id = _setup()
    token = _import_token(client.get("/connect").text)
    clock[0] = NOW + timedelta(minutes=31)
    response = client.get(f"/i/{token}/config")
    assert response.status_code == 410


def test_subscriptions_page_links_to_connect() -> None:
    client, _api, _clock, _id = _setup()
    html = client.get("/subscriptions").text
    assert 'href="/connect"' in html
    assert "Как подключить" in html


def test_connect_hides_import_for_expired_subscription() -> None:
    api = FakeApi()
    account = api.create_account(mail=MAIL, mail_verified_at=NOW)
    config = api.add_config(account.id, body="# fake .ovpn\n")
    api.add_subscription(
        account.id,
        status="expired",
        expires_at=NOW - timedelta(days=1),
        config_id=config.id,
    )
    client = _client(api, [NOW])
    token = client.app_state.sessions.sign_in(account.id).token
    client.cookies.set(COOKIE_NAME, token)
    html = client.get("/connect").text
    assert "Активной подписки пока нет" in html
    assert "openvpn://import-profile/" not in html


def test_go_bridge_accepts_our_utilio_download_host() -> None:
    client = _client(FakeApi(), [NOW])
    target = "https://utilio.cc/openvpn-download/uk1/d/token/file.ovpn"
    response = client.get("/go", params={"u": target})
    assert response.status_code == 200
    assert "Открыть в OpenVPN Connect" in response.text
    assert "openvpn://import-profile/" + target in response.text


def test_go_bridge_rewrites_legacy_ddlink_url_to_utilio() -> None:
    client = _client(FakeApi(), [NOW])
    legacy = "https://ddlink.work.gd/openvpn-download/uk1/d/token/file.ovpn"
    expected = "https://utilio.cc/openvpn-download/uk1/d/token/file.ovpn"
    response = client.get("/go", params={"u": legacy})
    assert response.status_code == 200
    assert "openvpn://import-profile/" + expected in response.text
    assert "openvpn://import-profile/" + legacy not in response.text


def test_go_bridge_rejects_non_download_path_on_utilio() -> None:
    client = _client(FakeApi(), [NOW])
    response = client.get("/go", params={"u": "https://utilio.cc/media/tmp-import/x/file.ovpn"})
    assert response.status_code == 400
    assert "openvpn://import-profile/" not in response.text


def test_go_bridge_rejects_foreign_host() -> None:
    client = _client(FakeApi(), [NOW])
    response = client.get("/go", params={"u": "https://evil.example/file.ovpn"})
    assert response.status_code == 400
    assert "openvpn://import-profile/" not in response.text


def test_go_bridge_rejects_utilio_lookalike_host() -> None:
    client = _client(FakeApi(), [NOW])
    response = client.get("/go", params={"u": "https://utilio.cc.evil.example/openvpn-download/uk1/d/token/file.ovpn"})
    assert response.status_code == 400
    assert "openvpn://import-profile/" not in response.text
