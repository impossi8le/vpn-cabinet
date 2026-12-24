"""Системная светлая тема кабинета и мобильная вёрстка редактора."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from cabinet import render, theme
from cabinet.app import build_app
from cabinet.bot_client import Referral
from tests.fakes import FakeApi

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def test_light_palette_has_all_tokens_and_light_variables():
    assert set(theme.LIGHT_COLORS.__dataclass_fields__) == set(theme.COLORS.__dataclass_fields__)
    variables = theme.light_css_variables()
    for field_name in theme.LIGHT_COLORS.__dataclass_fields__:
        css_name = f"--{field_name.replace('_', '-')}"
        assert variables[css_name] == getattr(theme.LIGHT_COLORS, field_name)
    assert variables["--void"] != theme.css_variables()["--void"]
    assert variables["--bone"] != theme.css_variables()["--bone"]


def test_pages_advertise_system_light_and_dark_and_include_light_palette():
    api = FakeApi()
    client = TestClient(build_app(store=api, now=lambda: NOW), raise_server_exceptions=False)
    for path in ("/login", "/"):
        html = client.get(path).text
        assert 'content="light dark"' in html
        assert "prefers-color-scheme: light" in html
        assert theme.LIGHT_COLORS.void in html
        assert theme.LIGHT_COLORS.bone in html
        assert '[data-theme="light"]' in html
        assert 'data-theme-select' in html
        assert "/static/theme.js?v=" in html
        assert '<option value="system">Система</option>' in html
        assert '<option value="light">Светлая</option>' in html
        assert '<option value="dark">Тёмная</option>' in html
    mini_page = client.get("/miniapp").text
    assert "prefers-color-scheme: light" in mini_page
    assert theme.LIGHT_COLORS.void.lower() in mini_page.lower()
    assert "/static/theme.js?v=" in mini_page
    assert '[data-theme="light"]' in mini_page
    mini = render.render_miniapp()
    assert 'media="(prefers-color-scheme: light)"' in mini
    assert "--card: #ffffff" in mini


def test_routes_overview_uses_mobile_cards_and_editor_form_is_mobile_friendly():
    api = FakeApi()
    account = api.create_account(chat_id=55501, mail="user@example.com", mail_verified_at=NOW)
    config = api.add_config(account.id, body="# sample\n")
    sub = api.add_subscription(
        account.id, name="Нидерланды", status="active",
        expires_at=NOW.replace(year=NOW.year + 1), config_id=config.id,
    )
    api.routes_inspect = lambda account_id, config_id: [{"cidr": "10.0.0.0/8", "source": "vk.com"}]
    app = build_app(store=api, now=lambda: NOW)
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set("cabinet_session", app.state.sessions.sign_in(account.id).token)

    overview = client.get("/routes").text
    assert 'class="routes-profile-row"' in overview
    assert 'class="routes-profile-head"' in overview
    editor = client.get(f"/routes/edit?profile={sub.id}").text
    assert 'class="routes-profile-tabs"' in editor
    assert 'aria-label="Выбор профиля"' in editor
    assert 'autocomplete="off"' in editor
    assert "routes-actions" in editor
    assert "Применить ко всем профилям" in editor
    assert "routes-profile-label" in editor


def test_subscriptions_referral_card_has_share_and_promo_bot_links():
    html = render.render_subscriptions(
        [],
        referral=Referral(referral_code="ABC123", invited_count=2, rub_earned=100),
    )
    assert "📤 Пригласить друга" in html
    assert (
        "https://t.me/share/url?url=https%3A%2F%2Ft.me%2Ffree1vpnbot%3Fstart%3Dref_ABC123"
        in html
    )
    assert 'href="https://t.me/free1vpnbot?start=bonus"' in html
    assert "🏷 Ввести промокод в боте" in html
