"""Публичный JSON API мобильного приложения.

Зачем отдельный модуль. Веб-кабинет отдаёт HTML-формы; мобильному клиенту нужен
тот же вход по почте и та же смена региона, но в JSON и с Bearer-токеном.
Логику не дублируем: здесь только перевод уже существующих сервисов
(`SignInService`, `SessionService`, `AccountStore`) в HTTP-контракт.

Границы те же, что у кабинета: никакого MySQL и никакого второго хранилища
сессий. Токен — тот же, что выдаёт `POST /internal/sessions/for-account`, и он
работает на обеих дверях.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

from cabinet.accounts import Account
from cabinet.auth_mail import AuthMailError, RateLimited
from cabinet.bot_client import BotError, BotUnreachable
from cabinet.sessions import SessionService, SessionView
from cabinet.signin import AccountStore, MailSignInError, SignInError, SignInService

__all__ = ["add_api_routes"]


class _ApiError(Exception):
    """Отказ API в том же формате, что у клиентского API бота."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retryable = retryable
        self.extra = extra or {}


def _error_response(exc: _ApiError) -> JSONResponse:
    error: dict[str, Any] = {
        "code": exc.code,
        "message": exc.message,
        "retryable": exc.retryable,
    }
    error.update(exc.extra)
    return JSONResponse(status_code=exc.status, content={"error": error})


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _account_json(account: Account) -> dict[str, Any]:
    return {
        "id": account.id,
        "chat_id": account.chat_id,
        "mail": account.mail,
        "mail_verified_at": _iso(account.mail_verified_at),
    }


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    parts = header.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def _session_of(request: Request, sessions: SessionService) -> SessionView:
    token = _bearer(request)
    if not token:
        raise _ApiError(401, "unauthorized", "нужен Bearer-токен")
    try:
        view = sessions.resolve(token)
    except BotUnreachable as exc:
        raise _ApiError(503, "bot_unreachable", str(exc), retryable=True) from exc
    except BotError as exc:
        raise _ApiError(
            exc.status or 503,
            exc.code,
            exc.message,
            retryable=exc.retryable,
        ) from exc
    if view is None:
        raise _ApiError(401, "unauthorized", "сессия недействительна")
    return view


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:  # noqa: BLE001 - тело клиента, а не наш код
        raise _ApiError(400, "bad_request", "тело не JSON") from exc
    if not isinstance(body, dict):
        raise _ApiError(400, "bad_request", "тело должно быть объектом")
    return body


def _bot_failure(exc: BotError) -> _ApiError:
    return _ApiError(
        exc.status or 409,
        exc.code,
        exc.message,
        retryable=exc.retryable,
    )


def add_api_routes(
    app: FastAPI,
    *,
    signin: SignInService,
    sessions: SessionService,
    store: AccountStore,
) -> None:
    """Подключить JSON-ручки к приложению.

    Ручки замыкаются на собранные сервисы, как и HTML-роуты: тест подменяет
    зависимости в `build_app`, и API видит ту же подмену.
    """

    @app.exception_handler(_ApiError)
    async def _api_error_handler(_request: Request, exc: _ApiError) -> JSONResponse:
        return _error_response(exc)

    @app.post("/api/v1/auth/email/request")
    async def email_request(request: Request) -> Response:
        body = await _json_body(request)
        mail = str(body.get("mail") or "").strip().lower()
        if not mail:
            raise _ApiError(400, "bad_request", "mail обязателен")
        try:
            signin.request_mail_code(mail)
        except RateLimited as exc:
            raise _ApiError(
                429,
                "rate_limited",
                "слишком часто",
                retryable=True,
                extra={"retry_after": exc.retry_after_seconds},
            ) from exc
        except (SignInError, AuthMailError) as exc:
            raise _ApiError(400, "email_send_failed", "письмо не отправлено") from exc
        return JSONResponse({"status": "sent"}, status_code=202)

    @app.post("/api/v1/auth/email/verify")
    async def email_verify(request: Request) -> Response:
        body = await _json_body(request)
        mail = str(body.get("mail") or "").strip().lower()
        code = str(body.get("code") or "").strip()
        if not mail or not code:
            raise _ApiError(400, "bad_request", "mail и code обязательны")

        try:
            result = signin.sign_in_with_mail(mail, code)
        except MailSignInError as exc:
            raise _ApiError(
                401,
                "invalid_code",
                "код не принят",
                extra={"attempts_left": exc.attempts_left},
            ) from exc
        except BotUnreachable as exc:
            raise _ApiError(503, "bot_unreachable", str(exc), retryable=True) from exc
        except SignInError as exc:
            raise _ApiError(400, "sign_in_failed", "вход не состоялся") from exc

        return JSONResponse(
            {
                "token": result.session.token,
                "expires_at": _iso(result.session.expires_at),
                "created": result.created,
                "account": _account_json(result.account),
            }
        )

    @app.post("/api/v1/auth/logout")
    async def email_logout(request: Request) -> Response:
        sessions.sign_out(_bearer(request))
        return Response(status_code=204)

    @app.post("/api/v1/auth/handoff/issue")
    async def handoff_issue(request: Request) -> Response:
        """Выпустить одноразовый билет из уже авторизованного приложения.

        Нужен для кнопки «Личный кабинет» в Android: приложение с Bearer-сессией
        просит web-билет, открывает `/h/<ticket>` в браузере и входит на сайт
        без кода. Аккаунт берётся из сессии, не из тела; TTL 120 секунд,
        одноразовый, audience проверяется ботом при погашении.
        """
        view = _session_of(request, sessions)
        body = await _json_body(request)
        audience = str(body.get("audience") or "web").strip()
        if audience not in ("android", "web"):
            raise _ApiError(400, "bad_request", "audience должен быть android или web")
        account = store.find_by_id(view.account_id)
        if account is None:
            raise _ApiError(401, "unauthorized", "аккаунт не найден")
        if getattr(account, "chat_id", None) is None:
            raise _ApiError(
                409,
                "telegram_required",
                "быстрый вход по билету доступен после привязки Telegram",
            )
        try:
            data = store.issue_handoff(view.account_id, audience)
        except BotUnreachable as exc:
            raise _ApiError(503, "bot_unreachable", str(exc), retryable=True) from exc
        except BotError as exc:
            raise _bot_failure(exc) from exc
        return JSONResponse(
            {
                "url": data["url"],
                "audience": data["audience"],
                "expires_at": data.get("expires_at"),
            }
        )

    @app.get("/api/v1/me")
    async def me(request: Request) -> Response:
        view = _session_of(request, sessions)
        account = store.find_by_id(view.account_id)
        if account is None:
            raise _ApiError(401, "unauthorized", "аккаунт не найден")
        return JSONResponse({"account": _account_json(account)})

    @app.get("/api/v1/regions")
    async def regions(request: Request) -> Response:
        view = _session_of(request, sessions)
        try:
            data = store.reissue_options(view.account_id)
        except BotUnreachable as exc:
            raise _ApiError(503, "bot_unreachable", str(exc), retryable=True) from exc
        except BotError as exc:
            raise _bot_failure(exc) from exc
        return JSONResponse(jsonable_encoder(data))

    @app.post("/api/v1/regions")
    async def create_region_request(request: Request) -> Response:
        view = _session_of(request, sessions)
        body = await _json_body(request)
        target = str(body.get("target") or "").strip()
        if not target:
            raise _ApiError(400, "bad_request", "target обязателен")
        profile_id = body.get("profile_id")
        if profile_id is not None and not isinstance(profile_id, (int, str)):
            raise _ApiError(400, "bad_request", "profile_id должен быть числом или строкой")

        try:
            data = store.create_reissue(
                view.account_id,
                target=target,
                profile_id=profile_id,
            )
        except BotUnreachable as exc:
            raise _ApiError(503, "bot_unreachable", str(exc), retryable=True) from exc
        except BotError as exc:
            raise _bot_failure(exc) from exc

        request_id = str(data.get("request_id") or "")
        if not request_id:
            raise _ApiError(502, "bot_bad_response", "бот не вернул request_id")
        return JSONResponse({"request_id": request_id})

    @app.get("/api/v1/regions/{request_id}")
    async def region_status(request: Request, request_id: str) -> Response:
        view = _session_of(request, sessions)
        try:
            data = store.reissue_status(view.account_id, request_id)
        except BotUnreachable as exc:
            raise _ApiError(503, "bot_unreachable", str(exc), retryable=True) from exc
        except BotError as exc:
            raise _bot_failure(exc) from exc
        return JSONResponse(jsonable_encoder(data))
