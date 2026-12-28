"""Быстрый вход по одноразовой ссылке из бота (handoff) и Android-мост.

Проверяется весь путь, ради которого ссылка существует:

- GET `/h/<ticket>` (и `/a/<ticket>`) только смотрит билет через `preview` и не
  погашает его: ссылку заранее открывают превью-боты Telegram. Погашение —
  единственный POST формы подтверждения; для Android билет обменивает само
  приложение через `vpnapp://handoff?ticket=...`.
- POST `/h/<ticket>` вызывает `redeem` с аудиторией `web`, а личность берёт
  только из ответа бота (`chat_id`, `account_id`). Успех повторяет обычный
  вход из Telegram: cookie сессии, шаг воронки `signed_in`, 303 на
  `/subscriptions`. Без полей ответа или на любом отказе сессии нет.
- Отказы — это экраны, а не 500: истёкший/использованный билет — 410,
  недоступность бота — 503. Билет не попадает в журнал.
- `assetlinks.json` и `robots.txt` — публичная часть контракта с Android.

Подставной HTTP повторяет клиентский API бота для handoff; транспорт `httpx`
подменён, сеть не открывается. Зависимости кабинета — те же `FakeApi` и
`FakeMailSender`, что и в соседних тестах.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from cabinet.app import (
    COOKIE_NAME,
    HANDOFF_BOT_UNREACHABLE,
    HANDOFF_FAILED,
    HANDOFF_INVALID,
    VISITOR_COOKIE,
    build_app,
)
from cabinet.bot_client import (
    BotError,
    BotUnreachable,
    TelegramAuthClient,
)
from cabinet.mail_sender import MailSender
from tests import markup
from tests.fakes import STATUS_ACTIVE, FakeApi, FakeMailSender

BASE = "http://127.0.0.1:9"
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
CHAT_ID = 987_654_321
SUB_NAME = "Нидерланды · Роттердам"
FINGERPRINT = (
    "3C:23:F6:0A:A7:54:EF:59:89:C7:0F:76:A2:25:1E:CF:"
    "7C:0F:AA:D5:C1:2F:13:19:B5:4F:88:11:97:36:AA:90"
)

# Пути API бота записаны строками, а не константами клиента: подставной API
# обязан повторять контракт, а не то, что клиент сам про себя думает.
_PREVIEW_PATH = "/api/v1/auth/handoff/preview"
_REDEEM_PATH = "/api/v1/auth/handoff/redeem"


class FakeHandoffBot:
    """Подставной публичный API бота: preview и redeem одноразовых билетов."""

    def __init__(self, api: FakeApi) -> None:
        self.api = api
        self.tickets: dict[str, dict[str, Any]] = {}
        self.preview_calls: list[dict[str, Any]] = []
        self.redeem_calls: list[dict[str, Any]] = []
        self.fail_with: Exception | None = None
        self.preview_error: tuple[str, int] | None = None
        self.redeem_error: tuple[str, int] | None = None
        self.malformed_redeem: dict[str, Any] | None = None

    def issue(
        self,
        ticket: str,
        *,
        audience: str,
        chat_id: int = CHAT_ID,
        account_id: int | None,
    ) -> None:
        self.tickets[ticket] = {
            "audience": audience,
            "chat_id": chat_id,
            "account_id": account_id,
            "used": False,
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.fail_with is not None:
            raise self.fail_with

        path = request.url.path
        if request.method == "GET" and path == _PREVIEW_PATH:
            call = {
                "ticket": request.url.params.get("ticket"),
                "audience": request.url.params.get("audience"),
            }
            self.preview_calls.append(call)
            if self.preview_error is not None:
                return self._error(*self.preview_error)
            state = self.tickets.get(call["ticket"] or "")
            if state is not None and state["audience"] == call["audience"] and not state["used"]:
                return httpx.Response(
                    200,
                    json={
                        "valid": True,
                        "expires_at": (NOW + timedelta(seconds=120)).isoformat(),
                    },
                )
            return httpx.Response(200, json={"valid": False})

        if request.method == "POST" and path == _REDEEM_PATH:
            body = json.loads(request.content) if request.content else {}
            self.redeem_calls.append(body)
            if self.redeem_error is not None:
                return self._error(*self.redeem_error)
            if self.malformed_redeem is not None:
                return httpx.Response(200, json=self.malformed_redeem)
            state = self.tickets.get(body.get("ticket"))
            if state is None or state["audience"] != body.get("audience") or state["used"]:
                return self._error("handoff_invalid", 410)
            state["used"] = True
            return httpx.Response(
                200,
                json={
                    "status": "confirmed",
                    "chat_id": state["chat_id"],
                    "account_id": state["account_id"],
                },
            )

        return self._error("not_found", 404)

    @staticmethod
    def _error(code: str, status: int) -> httpx.Response:
        return httpx.Response(
            status, json={"error": {"code": code, "message": "отказ", "retryable": False}}
        )


def _client(bot: FakeHandoffBot, store: object | None = None) -> TestClient:
    transport = httpx.MockTransport(bot.handler)
    app = build_app(
        store=store if store is not None else bot.api,  # type: ignore[arg-type]
        mail_sender=MailSender(sender="cabinet@example.com", transport=FakeMailSender()),
        now=lambda: NOW,
        telegram_auth=TelegramAuthClient(
            base_url=BASE,
            client=httpx.Client(base_url=BASE, transport=transport),
        ),
    )
    return TestClient(app, raise_server_exceptions=False)


def _account(api: FakeApi) -> int:
    account = api.create_account(chat_id=CHAT_ID)
    api.add_subscription(
        account.id, name=SUB_NAME, status=STATUS_ACTIVE, expires_at=NOW + timedelta(days=10)
    )
    return account.id


def _web_ticket(bot: FakeHandoffBot, api: FakeApi, ticket: str = "web-ticket-1") -> int:
    account_id = _account(api)
    bot.issue(ticket, audience="web", account_id=account_id)
    return account_id


def _assert_private_headers(response: httpx.Response) -> None:
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-robots-tag"] == "noindex, nofollow"


# --- GET /h: только предпросмотр и кнопка, без погашения --------------------


def test_get_web_handoff_previews_without_redeeming_and_shows_one_post_form() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "web-ticket-1"
    _web_ticket(bot, api, ticket)
    client = _client(bot)

    response = client.get(f"/h/{ticket}", follow_redirects=False)

    assert response.status_code == 200
    assert bot.preview_calls == [{"ticket": ticket, "audience": "web"}]
    assert bot.redeem_calls == []
    assert COOKIE_NAME not in response.cookies
    assert VISITOR_COOKIE not in response.cookies
    _assert_private_headers(response)
    # Ровно одна форма, и она POST на тот же билет с подписью-действием.
    forms = markup.forms(response.text)
    assert len(forms) == 1
    assert forms[0]["method"] == "post"
    assert forms[0]["action"] == f"/h/{ticket}"
    assert "Войти в кабинет" in response.text

    # GET можно повторять сколько угодно — билет всё ещё жив для POST.
    again = client.get(f"/h/{ticket}", follow_redirects=False)
    assert again.status_code == 200
    assert bot.redeem_calls == []
    assert len(bot.preview_calls) == 2


def test_post_web_handoff_redeems_signs_in_and_redirects_with_303() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "web-ticket-1"
    account_id = _web_ticket(bot, api, ticket)
    client = _client(bot)

    response = client.post(f"/h/{ticket}", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/subscriptions"
    assert bot.redeem_calls == [{"ticket": ticket, "audience": "web"}]
    _assert_private_headers(response)
    token = response.cookies.get(COOKIE_NAME)
    assert token
    # Токен сессии — от аккаунта, которого назвал бот; не от догадки по ссылке.
    assert client.app.state.sessions.resolve(token).account_id == account_id  # type: ignore[attr-defined]
    assert response.cookies.get(VISITOR_COOKIE)
    assert api.events == [
        {
            "account_id": account_id,
            "visitor": response.cookies.get(VISITOR_COOKIE),
            "step": "signed_in",
            "order_id": None,
        }
    ]

    subscriptions = client.get("/subscriptions")
    assert subscriptions.status_code == 200
    assert SUB_NAME in subscriptions.text


def test_post_web_handoff_is_one_time_and_a_second_post_gets_gone() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "web-ticket-1"
    _web_ticket(bot, api, ticket)
    client = _client(bot)

    first = client.post(f"/h/{ticket}", follow_redirects=False)
    assert first.status_code == 303

    client.cookies.clear()
    second = client.post(f"/h/{ticket}", follow_redirects=False)

    assert second.status_code == 410
    assert HANDOFF_INVALID in second.text
    assert COOKIE_NAME not in second.cookies
    assert "set-cookie" not in second.headers
    _assert_private_headers(second)
    assert bot.redeem_calls == [
        {"ticket": ticket, "audience": "web"},
        {"ticket": ticket, "audience": "web"},
    ]


# --- Отказы: 410 / 503, без сессии и без утечки билета ----------------------


def test_get_web_handoff_for_unknown_ticket_is_gone_without_redeem() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    _account(api)
    client = _client(bot)

    response = client.get("/h/never-issued", follow_redirects=False)

    assert response.status_code == 410
    assert HANDOFF_INVALID in response.text
    assert bot.preview_calls == [{"ticket": "never-issued", "audience": "web"}]
    assert bot.redeem_calls == []
    assert COOKIE_NAME not in response.cookies
    assert "set-cookie" not in response.headers
    assert "<form" not in response.text
    _assert_private_headers(response)


def test_post_web_handoff_invalid_ticket_is_gone_and_sets_no_cookie() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    _account(api)
    client = _client(bot)

    response = client.post("/h/never-issued", follow_redirects=False)

    assert response.status_code == 410
    assert HANDOFF_INVALID in response.text
    assert bot.redeem_calls == [{"ticket": "never-issued", "audience": "web"}]
    assert COOKIE_NAME not in response.cookies
    assert VISITOR_COOKIE not in response.cookies
    assert "set-cookie" not in response.headers
    _assert_private_headers(response)


def test_web_handoff_preview_error_handoff_invalid_is_the_same_gone_screen() -> None:
    """Если бот всё же отвечает на preview отказом `handoff_invalid`, это 410, не 500."""
    api = FakeApi()
    bot = FakeHandoffBot(api)
    _account(api)
    bot.preview_error = ("handoff_invalid", 410)
    client = _client(bot)

    response = client.get("/h/whatever", follow_redirects=False)

    assert response.status_code == 410
    assert HANDOFF_INVALID in response.text
    assert bot.redeem_calls == []
    assert COOKIE_NAME not in response.cookies
    _assert_private_headers(response)


def test_web_handoff_bot_outage_on_preview_and_redeem_is_503_without_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "secret-ticket-value-123"
    _web_ticket(bot, api, ticket)
    client = _client(bot)
    caplog.set_level(logging.WARNING)
    bot.fail_with = httpx.ConnectError("бот не отвечает")

    preview = client.get(f"/h/{ticket}", follow_redirects=False)
    redeem = client.post(f"/h/{ticket}", follow_redirects=False)

    for response in (preview, redeem):
        assert response.status_code == 503
        assert HANDOFF_BOT_UNREACHABLE in response.text
        assert COOKIE_NAME not in response.cookies
        assert VISITOR_COOKIE not in response.cookies
        assert ticket not in response.text
        _assert_private_headers(response)
    # Ни один журнал кабинета не должен содержать значение билета.
    assert ticket not in caplog.text


def test_successful_preview_does_not_log_the_ticket(caplog: pytest.LogCaptureFixture) -> None:
    """httpx на INFO печатает URL целиком — значение `ticket` из него вычищается.

    Без фильтра журнал httpx содержал бы предъявительский билет, а он даёт войти,
    пока живой. Проверяем именно INFO-строку запроса, а не только WARNING.
    """
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "secret-ticket-in-url-123"
    _web_ticket(bot, api, ticket)
    client = _client(bot)

    with caplog.at_level(logging.INFO, logger="httpx"):
        response = client.get(f"/h/{ticket}", follow_redirects=False)

    assert response.status_code == 200
    assert ticket not in caplog.text
    assert bot.preview_calls == [{"ticket": ticket, "audience": "web"}]


def test_web_handoff_confirmation_without_account_id_does_not_sign_in() -> None:
    """`confirmed` без `account_id` — расхождение контракта, а не повод угадывать."""
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "web-ticket-1"
    _web_ticket(bot, api, ticket)
    bot.malformed_redeem = {"status": "confirmed", "chat_id": CHAT_ID}
    client = _client(bot)

    response = client.post(f"/h/{ticket}", follow_redirects=False)

    assert response.status_code == 502
    assert HANDOFF_FAILED in response.text
    assert COOKIE_NAME not in response.cookies
    assert "set-cookie" not in response.headers
    assert api.events == []
    _assert_private_headers(response)


class _AccountReadsFail:
    """Хранилище, у которого чтение аккаунта после redeem обрывается сбоем бота."""

    def __init__(self, api: FakeApi) -> None:
        self._api = api
        self.fail = False

    def find_by_id(self, account_id: int):
        if self.fail:
            raise BotUnreachable("аккаунт не прочитать: бот не отвечает")
        return self._api.find_by_id(account_id)

    def subscriptions_for(self, account_id: int):
        return self._api.subscriptions_for(account_id)


def test_web_handoff_outage_after_redeem_is_503_without_session() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "web-ticket-1"
    _web_ticket(bot, api, ticket)
    store = _AccountReadsFail(api)
    store.fail = True
    client = _client(bot, store=store)

    response = client.post(f"/h/{ticket}", follow_redirects=False)

    assert response.status_code == 503
    assert HANDOFF_BOT_UNREACHABLE in response.text
    assert COOKIE_NAME not in response.cookies
    assert "set-cookie" not in response.headers
    _assert_private_headers(response)


# --- GET /a: мост в Android, тот же безопасный GET --------------------------


def test_get_android_handoff_renders_the_vpnapp_deep_link_without_redeeming() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "android-ticket-1"
    _account(api)
    bot.issue(ticket, audience="android", account_id=None)
    client = _client(bot)

    response = client.get(f"/a/{ticket}", follow_redirects=False)

    assert response.status_code == 200
    assert bot.preview_calls == [{"ticket": ticket, "audience": "android"}]
    assert bot.redeem_calls == []
    assert COOKIE_NAME not in response.cookies
    assert "set-cookie" not in response.headers
    _assert_private_headers(response)
    assert f"vpnapp://handoff?ticket={ticket}" in response.text
    assert markup.link(response.text, "Открыть приложение") == (f"vpnapp://handoff?ticket={ticket}")
    # Короткая инструкция: если приложения нет, его нужно установить из бота.
    assert "Если приложение не установлено" in response.text
    assert "из бота" in response.text


def test_get_android_handoff_rejects_a_web_ticket_and_renders_no_deep_link() -> None:
    """Чужая аудитория — не живой билет: веб-билет на /a даёт 410 без ссылки."""
    api = FakeApi()
    bot = FakeHandoffBot(api)
    _web_ticket(bot, api, ticket="web-ticket-1")
    client = _client(bot)

    response = client.get("/a/web-ticket-1", follow_redirects=False)

    assert response.status_code == 410
    assert HANDOFF_INVALID in response.text
    assert "vpnapp://handoff" not in response.text
    assert "Открыть приложение" not in response.text
    assert bot.preview_calls == [{"ticket": "web-ticket-1", "audience": "android"}]
    assert bot.redeem_calls == []
    assert COOKIE_NAME not in response.cookies
    _assert_private_headers(response)

    # И наоборот: android-билет не открывает веб-подтверждение.
    bot.issue("android-ticket-1", audience="android", account_id=None)
    web = client.get("/h/android-ticket-1", follow_redirects=False)
    assert web.status_code == 410
    assert "<form" not in web.text
    assert bot.redeem_calls == []


def test_handoff_links_and_form_action_url_encode_the_ticket() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    app_ticket = "a+b=c &d"
    web_ticket = "w+f=g &h"
    app_encoded = quote(app_ticket, safe="")
    web_encoded = quote(web_ticket, safe="")
    assert app_encoded != app_ticket and web_encoded != web_ticket
    account_id = _account(api)
    bot.issue(app_ticket, audience="android", account_id=account_id)
    bot.issue(web_ticket, audience="web", account_id=account_id)
    client = _client(bot)

    app_page = client.get(f"/a/{app_encoded}", follow_redirects=False)
    web_page = client.get(f"/h/{web_encoded}", follow_redirects=False)

    assert app_page.status_code == 200
    assert f"vpnapp://handoff?ticket={app_encoded}" in app_page.text
    assert web_page.status_code == 200
    assert f'action="/h/{web_encoded}"' in web_page.text

    redeemed = client.post(f"/h/{web_encoded}", follow_redirects=False)
    assert redeemed.status_code == 303
    assert bot.redeem_calls[-1] == {"ticket": web_ticket, "audience": "web"}


# --- Клиент бота: пути, параметры и разбор ответа ---------------------------


def test_handoff_auth_client_sends_the_contract_requests_and_parses_results() -> None:
    api = FakeApi()
    bot = FakeHandoffBot(api)
    ticket = "client-ticket-1"
    account_id = _account(api)
    bot.issue(ticket, audience="web", account_id=account_id)
    auth = TelegramAuthClient(
        base_url=BASE,
        client=httpx.Client(base_url=BASE, transport=httpx.MockTransport(bot.handler)),
    )

    preview = auth.preview_handoff(ticket)

    assert preview.valid is True
    assert preview.expires_at == NOW + timedelta(seconds=120)
    assert bot.preview_calls[-1] == {"ticket": ticket, "audience": "web"}
    assert bot.redeem_calls == []

    redeemed = auth.redeem_handoff(ticket, audience="web")

    assert redeemed.status == "confirmed"
    assert redeemed.chat_id == CHAT_ID
    assert redeemed.account_id == account_id
    assert bot.redeem_calls[-1] == {"ticket": ticket, "audience": "web"}

    with pytest.raises(BotError) as excinfo:
        auth.redeem_handoff(ticket, audience="web")
    assert excinfo.value.code == "handoff_invalid"
    assert excinfo.value.status == 410


# --- Публичные файлы для Android и поисковиков ------------------------------


def test_assetlinks_json_is_public_and_exact() -> None:
    api = FakeApi()
    client = _client(FakeHandoffBot(api))

    response = client.get("/.well-known/assetlinks.json")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == [
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": "com.impossi8le.vpnapp",
                "sha256_cert_fingerprints": [FINGERPRINT],
            },
        }
    ]
    assert "set-cookie" not in response.headers


def test_robots_disallows_handoff_paths_and_keeps_existing_rules() -> None:
    api = FakeApi()
    client = _client(FakeHandoffBot(api))

    response = client.get("/robots.txt")

    assert response.status_code == 200
    rules = response.text.splitlines()
    for rule in (
        "Disallow: /h/",
        "Disallow: /a/",
        "Disallow: /subscriptions",
        "Disallow: /connect",
        "Disallow: /go",
        "Disallow: /i/",
        "Sitemap: https://utilio.cc/sitemap.xml",
    ):
        assert rule in rules
    # Страницы входа закрыты meta noindex, поэтому краулеру нужно их видеть.
    assert "Disallow: /login" not in rules
