"""Страница настройки маршрутов и входы в неё из кабинета и публичного сайта."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from cabinet.app import COOKIE_NAME, build_app
from tests.fakes import FakeApi

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
MAIL = "user@example.com"
EDITOR_URL = "https://t.me/ConfigurateYourOVPN_bot"


def _client(*, active: bool = True, history: bool = False) -> TestClient:
    """Клиент с вошедшим аккаунтом; активная подписка — по умолчанию."""
    api = FakeApi()
    account = api.create_account(mail=MAIL, mail_verified_at=NOW)
    if active:
        config = api.add_config(account.id, body="# fake .ovpn\n")
        api.add_subscription(
            account.id,
            name="Основное",
            status="active",
            expires_at=NOW + timedelta(days=30),
            config_id=config.id,
        )
    if history:
        api.add_subscription(
            account.id,
            name="Истёкшее",
            status="expired",
            expires_at=NOW - timedelta(days=1),
        )
    app = build_app(store=api, now=lambda: NOW)
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)
    return client


def test_routes_redirects_guest_to_login() -> None:
    """Без сессии сайта страница закрыта, как соседние экраны кабинета."""
    api = FakeApi()
    client = TestClient(build_app(store=api, now=lambda: NOW), raise_server_exceptions=False)

    response = client.get("/routes", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_routes_shows_title_editor_link_and_honest_telegram_note() -> None:
    """Вошедший видит заголовок, активный профиль, кнопку редактора и оговорку про Telegram."""
    response = _client().get("/routes")

    assert response.status_code == 200
    html = response.text
    assert "Настройка маршрутов" in html
    assert "Основное" in html
    assert f'href="{EDITOR_URL}"' in html
    assert "Открыть редактор маршрутов" in html
    assert "Telegram" in html and "Mini App" in html
    assert "Нужен Telegram" in html
    assert "сессия utilio.cc в редактор не передаётся" in html
    assert "Все российские сервисы" in html
    assert 'href="/subscriptions"' in html
    assert 'href="/connect"' in html


def test_routes_lists_only_active_profiles() -> None:
    """Истёкшая подписка не выдаётся за активный профиль для настройки."""
    client = _client(active=True, history=True)

    html = client.get("/routes").text

    assert "Основное" in html
    assert "Истёкшее" not in html


def test_routes_empty_state_offers_trial_and_connect() -> None:
    """Без активного профиля вместо редактора — понятный следующий шаг."""
    html = _client(active=False).get("/routes").text

    assert "Сначала получите VPN-профиль" in html
    assert 'href="/buy"' in html
    assert "Начать 7 дней бесплатно" in html
    assert 'href="/connect"' in html
    assert EDITOR_URL not in html


def test_subscriptions_links_to_routes_bound_to_active_profile() -> None:
    """Маршруты открываются с id профиля: видно, к какому подключению они относятся."""
    html = _client().get("/subscriptions").text

    assert 'href="/routes/edit?profile=1"' in html
    assert "🧩 Настроить маршруты" in html
    assert 'href="/connect?profile=1"' in html
    assert 'href="/subscriptions/1/config"' in html


@pytest.mark.parametrize("active", [True, False])
def test_connect_has_routes_card_in_both_states(active: bool) -> None:
    """Карточка маршрутов не зависит от наличия активного профиля на /connect."""
    html = _client(active=active).get("/connect").text

    if active:
        assert 'href="/routes/edit?profile=1"' in html
    else:
        assert 'href="/routes"' in html
    assert "🧩 Настроить маршруты" in html
    assert "банки, Госуслуги, локальные сервисы" in html


def test_how_to_has_routes_section_and_link() -> None:
    """Публичная инструкция объясняет маршруты и ведёт в кабинет на /routes."""
    api = FakeApi()
    client = TestClient(build_app(store=api, now=lambda: NOW), raise_server_exceptions=False)

    response = client.get("/how-to")

    assert response.status_code == 200
    html = response.text
    assert "Как настроить маршруты" in html
    assert 'href="/routes"' in html
    assert "через VPN" in html and "напрямую" in html
    assert "банки" in html and "Госуслуги" in html


def test_connect_selects_requested_profile_and_binds_routes_to_it() -> None:
    api = FakeApi()
    account = api.create_account(mail=MAIL, mail_verified_at=NOW)
    ids = []
    for name, days in (("Первый", 10), ("Второй", 40)):
        config = api.add_config(account.id, body=f"# {name}\n")
        sub = api.add_subscription(
            account.id,
            name=name,
            status="active",
            expires_at=NOW + timedelta(days=days),
            config_id=config.id,
        )
        ids.append(sub.id)
    app = build_app(store=api, now=lambda: NOW)
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)

    html = client.get(f"/connect?profile={ids[1]}").text
    assert f'<option value="{ids[0]}">' in html
    assert f'<option value="{ids[1]}" selected>' in html
    assert 'Выберите профиль' not in html  # заголовок селекта в шаблоне другой
    assert f'href="/routes/edit?profile={ids[1]}"' in html
    assert f'href="/subscriptions/{ids[1]}/config"' in html
    assert f'href="/routes/edit?profile={ids[0]}"' not in html


def test_connect_unknown_profile_falls_back_to_default_active() -> None:
    api = FakeApi()
    account = api.create_account(mail=MAIL, mail_verified_at=NOW)
    for name, days in (("Первый", 10), ("Второй", 40)):
        config = api.add_config(account.id, body=f"# {name}\n")
        api.add_subscription(
            account.id, name=name, status="active",
            expires_at=NOW + timedelta(days=days), config_id=config.id,
        )
    app = build_app(store=api, now=lambda: NOW)
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)
    html = client.get("/connect?profile=missing").text
    assert "Первый" in html and "Первый" in html.split('class="money-v"', 1)[1]


def test_robots_disallows_routes() -> None:
    """Служебный экран кабинета не отдаём поисковикам."""
    api = FakeApi()
    client = TestClient(build_app(store=api, now=lambda: NOW), raise_server_exceptions=False)

    assert "Disallow: /routes" in client.get("/robots.txt").text
