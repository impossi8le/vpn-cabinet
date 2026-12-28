"""Рендер страниц кабинета: Jinja2 + палитра из `theme`.

Зачем отдельный слой рендера. Экраны — это разметка, но у них есть два
неизменных входа: палитра (её нельзя писать в шаблоне, иначе копия разойдётся с
`VpnColors`) и адреса форм (их вписывает роутер, а не шаблон). Здесь этот вход
собирается один раз, и шаблон получает уже готовый контекст. Роутеру остаётся
назвать экран и данные, а не помнить, какие переменные ждёт каждый шаблон.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from cabinet import pricing, theme
from cabinet.accounts import Account
from cabinet.bot_client import (
    ORDER_CANCELLED,
    ORDER_COMPLETED,
    Balance,
    Order,
    Referral,
    Server,
    TrialEligibility,
)
from cabinet.configs import (
    ConfigError,
    ConfigNotFound,
    ConfigRetired,
    ConfigRevoked,
    DownloadRateLimited,
    SubscriptionInactive,
)
from cabinet.pricing import PriceQuote
from cabinet.regions import (
    human_reissue_error,
    region_keys,
    selectable_countries,
    unavailable_countries,
)
from cabinet.subscriptions import (
    SORT_EXPIRY,
    SORT_LATEST,
    SORT_NAME,
    STATUS_ACTIVE,
    STATUS_BLOCKED,
    STATUS_EXPIRED,
    STATUS_TRIAL,
    STATUS_UNKNOWN,
    SubscriptionView,
    normalize_sort,
    sort_views,
)

__all__ = [
    "BUY_CONFIRM_URL",
    "BUY_DONE_URL",
    "BUY_PAY_URL",
    "BUY_SERVERS_URL",
    "CONFIG_DOWNLOAD_BASE",
    "CONFIG_ERRORS",
    "CONFIG_ERROR_FALLBACK",
    "CSS_FILE",
    "CSS_URL",
    "HANDOFF_APP_PATH",
    "HANDOFF_APP_SCHEME",
    "HANDOFF_WEB_PATH",
    "LINK_MAIL_ACTION",
    "LINK_MAIL_CONFIRM_ACTION",
    "LINK_TELEGRAM_ACTION",
    "LINK_TELEGRAM_VERIFY_ACTION",
    "PAY_BOT_UNREACHABLE_NOTE",
    "PAY_DONE_CANCELLED_NOTE",
    "PAY_DONE_NOT_FOUND_NOTE",
    "PAY_DONE_PAID_NOTE",
    "PAY_DONE_PENDING_NOTE",
    "PAY_DONE_UNREACHABLE_NOTE",
    "PAY_FAILED_NOTE",
    "PAY_INCOMPLETE_NOTE",
    "PAY_ORDER_REJECTED_NOTE",
    "PAY_TELEGRAM_REQUIRED_NOTE",
    "RATE_LIMIT_ERROR",
    "STATIC_DIR",
    "TELEGRAM_ATTEMPTS_EXCEEDED",
    "TELEGRAM_CHECK_LABEL",
    "TELEGRAM_CODE_EXPIRED",
    "TELEGRAM_ENTRY_URL",
    "TELEGRAM_LINK_NOT_READY",
    "TELEGRAM_RESTART_URL",
    "TELEGRAM_STATES",
    "TELEGRAM_VERIFY_ACTION",
    "TEMPLATES_DIR",
    "UNLINK_MAIL_ACTION",
    "UNLINK_TELEGRAM_ACTION",
    "format_reset_date",
    "handoff_app_url",
    "handoff_web_action",
    "render_handoff_app",
    "render_handoff_confirm",
    "render_handoff_error",
    "render_linking",
    "render_login",
    "render_login_telegram",
    "render_miniapp",
    "render_login_waiting",
    "render_routes",
    "render_routes_edit",
    "render_routes_notice",
    "render_routes_result",
    "render_telegram_return",
    "render_buy",
    "trial_refusal_note",
    "render_buy_confirm",
    "render_buy_done",
    "render_buy_pay",
    "render_buy_servers",
    "render_subscriptions",
]

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"

# Имя файла стилей, отдаваемого статикой. Одно на весь кабинет: наборы на
# каждый экран разошлись бы, и правка «прибрать цвет» стала бы правкой в
# нескольких местах.
CSS_FILE = STATIC_DIR / "cabinet.css"
CSS_URL = "/static/cabinet.css?v=20261225d"
THEME_JS_URL = "/static/theme.js?v=20261224c"
CABINET_JS_URL = "/static/cabinet.js?v=20261225a"
TELEGRAM_SDK_URL = "/static/telegram-web-app.js?v=6.0"

# Адрес политики и условий. Ведёт наружу; в шаблоне он обязан быть, потому что
# ссылки на документы стоят до кнопки входа — обещание, что вход не прячет
# условий, а не украшение.
PRIVACY_URL = "/privacy"
TERMS_URL = "/terms"

# Куда ведёт кнопка «Войти через Telegram» на экране входа.
#
# Это НЕ адрес бота. Репозиторий публичный, и настоящий `https://t.me/<bot>`
# здесь стоять не может — как и любого реального домена. Значение ведёт на
# собственный путь входа кабинета, который в бою отвечает переходом на бота
# (флоу `/auth/link` — §2.1 контракта, защита от login-CSRF). Ссылку
# подставляет роутер, назвав `telegram_url`; умолчание нужно только чтобы
# экран рендерился без роутера — в тестах.
TELEGRAM_ENTRY_URL = "/login/telegram"

# Куда уходит код из бота на проверку и куда ведёт «Заново» при исчерпанных
# попытках. Оба адреса подставляет роутер; умолчания нужны, чтобы экран
# рендерился в тестах без него.
TELEGRAM_VERIFY_ACTION = "/login/telegram/verify"
TELEGRAM_RESTART_URL = TELEGRAM_ENTRY_URL

# Быстрый вход по одноразовой ссылке из бота (handoff). Кабинет подтверждает её
# POST-ом на тот же адрес, а Android-мост отдаёт страницу с кнопкой в свою схему.
# Пути вынесены сюда, чтобы роутер и разметка не разошлись при первой правке.
HANDOFF_WEB_PATH = "/h"
HANDOFF_APP_PATH = "/a"
HANDOFF_APP_SCHEME = "vpnapp"

# Подпись кнопки опроса. Кнопка, а не автоопрос: экран обязан работать без
# JavaScript, и кнопка — единственный способ опросить надёжно. Имя вынесено
# константой, потому что на него смотрит и роут (`app.LOGIN_TELEGRAM_CHECK`).
TELEGRAM_CHECK_LABEL = "Проверить вход"

# Тексты неготовых состояний. Вынесены в константы, а не вписаны по месту в
# разметке: их сверяет тест по имени, и так строка живёт в одном месте.
#
# «Ссылка ещё не готова» — не украшение, а честность: клиент показывает ровно
# то же («Ссылка на вход ещё не готова. Нажмите «Войти» заново.»), потому что
# нарисованная кнопка, ведущая в никуда, обещает то, чего сервис не сделал.
TELEGRAM_LINK_NOT_READY = "Ссылка на вход ещё не готова. Нажмите «Войти» заново."
# Истёкший код — это не ошибка ввода человека, а истёкшее окно, и подсказка у
# него своя: начать заново, а не «исправить код».
TELEGRAM_CODE_EXPIRED = "Время входа истекло. Начните вход заново."
# Исчерпанные попытки — то же действие («заново»), но причина другая: не срок,
# а перебор. Свести их в один текст значило бы спрятать, что случилось.
TELEGRAM_ATTEMPTS_EXCEEDED = "Слишком много попыток. Начните вход заново."

# Разметка состояний кода: во что разворачивается отказ бота. Список закрытый и
# назван причинами из клиента (`AuthViewModel`), а не текстом: экран выбирает
# состояние по имени, а текст состояния — уже из этого словаря. Незнакомое
# значение сюда не попадает и трактуется как истёкшее окно: без этого новый
# код ошибки бота показал бы пустой экран.
TELEGRAM_STATES: dict[str, str] = {
    "expired": TELEGRAM_CODE_EXPIRED,
    "attempt_limit_exceeded": TELEGRAM_ATTEMPTS_EXCEEDED,
}

_ENV = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(("html", "xml")),
)


def _base_context() -> dict[str, object]:
    """Общий контекст каждого экрана: палитра, радиусы и адрес стилей.

    `css_vars` отдаются из `theme`, а не переписываются в шаблоне: значения
    палитры живут в одном месте, и тест на `theme` покрывает разом и страницы.
    """
    return {
        "colors": theme.COLORS,
        "radii": theme.RADII,
        "css_vars": theme.css_variables(),
        "light_css_vars": theme.light_css_variables(),
        "css_url": CSS_URL,
        "theme_js_url": THEME_JS_URL,
        "cabinet_js_url": CABINET_JS_URL,
        "telegram_sdk_url": TELEGRAM_SDK_URL,
        "privacy_url": PRIVACY_URL,
        "terms_url": TERMS_URL,
    }


# Текст отказа по лимиту отправки. Число секунд подставляется **отдельной
# меткой отсчёта**, а не текстом: страницу видит человек, и «повторите через
# 60 с» без живого отсчёта он читает как «ждите непонятно сколько» (issue #55).
# Текст один на все экраны с этим отказом — вход и привязка почты, — потому что
# и лимит один (`AuthMail`).
RATE_LIMIT_ERROR = "Слишком часто. Повторите через {seconds} с."


def _rate_limit_message(seconds: int) -> Markup:
    """Отказ по лимиту с живой меткой отсчёта вместо числа.

    Число выносится отдельным элементом (`data-resend-countdown`), и страница
    обновляет **только** его — сама фраза остаётся той же. Так надпись и отсчёт
    не расходятся: разошлись бы, будь число вписано в разметку дважды.
    """
    number = Markup('<b class="mono" data-resend-countdown>{}</b>').format(seconds)
    return Markup(RATE_LIMIT_ERROR).format(seconds=number)


def render_login(
    *,
    mail: str | None = None,
    error: str | None = None,
    retry_after: int | None = None,
    form_action: str = "/login",
    telegram_url: str = TELEGRAM_ENTRY_URL,
) -> str:
    """Экран входа: выбор из двух равноправных путей — почта или Telegram.

    `error` сюда попадает, когда адрес отвергнут (пустой или занят другим
    аккаунтом). Это не опасность — форма просто вернётся с подсказкой, и
    янтарный текст здесь уместнее красного: красный зарезервирован под
    реальную опасность (§7).

    `retry_after` — отказ по лимиту отправки: сколько секунд ждать. Экран
    показывает это число живым отсчётом, а кнопку гасит до его конца (issue
    #55): без числа человек жмёт снова и получает тот же ответ, читая его как
    «зависло». Число приходит с сервера, и сервер же отвечает новым числом на
    повторный запрос — поэтому экран остаётся честным и без JavaScript.

    `telegram_url` — куда ведёт кнопка входа через Telegram. Оба способа —
    выбор, а не один путь с оговоркой: у человека может не быть доступа к
    любому из двух, и тогда спасает второй (§1, §5 спеки).
    """
    template = _ENV.get_template("login.html")
    return template.render(
        **_base_context(),
        mail=mail,
        error=error,
        retry_after=retry_after,
        rate_limit_html=_rate_limit_message(retry_after) if retry_after else None,
        form_action=form_action,
        telegram_url=telegram_url,
    )


def render_login_waiting(
    *,
    mail: str,
    error: str | None = None,
    busy: bool = False,
    retry_after: int | None = None,
    form_action: str = "/login/verify",
    resend_action: str = "/login/resend",
) -> str:
    """Экран ввода кода.

    `busy` показывает «Проверяем…» и блокирует кнопку: второй тап по
    «Подтвердить» не должен запускать вторую проверку того же кода.

    `retry_after` — повторная отправка отвергнута лимитом: сколько секунд
    ждать. Тот же отсчёт и та же честная кнопка, что на экране входа (issue
    #55): у человека есть чем запросить новый код, и он видит, когда это
    снова сработает.
    """
    template = _ENV.get_template("login_waiting.html")
    return template.render(
        **_base_context(),
        mail=mail,
        error=error,
        busy=busy,
        retry_after=retry_after,
        rate_limit_html=_rate_limit_message(retry_after) if retry_after else None,
        form_action=form_action,
        resend_action=resend_action,
    )


def render_login_telegram(
    *,
    telegram_url: str | None = None,
    public_code: str | None = None,
    error: str | None = None,
    error_state: str | None = None,
    busy: bool = False,
    form_action: str = TELEGRAM_VERIFY_ACTION,
    restart_url: str = TELEGRAM_RESTART_URL,
    check_label: str = TELEGRAM_CHECK_LABEL,
) -> str:
    """Экран входа через Telegram: открыть бота, ввести код оттуда, дождаться.

    Отдельный шаблон, а не `login_waiting.html` с другим текстом. Разница не
    только в подписях: здесь код приходит из бота, а не из письма, поэтому есть
    кнопка «Открыть Telegram ещё раз» (клиент, `LoginWaitingScreen.kt`, ведёт ею
    в **бот входа**, а не в почту) и честное состояние «ссылка ещё не готова».
    Ветвление одного шаблона по строкам дало бы ему два лица и разъехалось бы
    при первой правке — так же, как разошлись бы две копии палитры.

    `telegram_url` — ссылка челленджа из `/auth/link` (`deep_link`), куда ведёт
    «Открыть Telegram ещё раз». Пока бот её не вернул, она `None`, и экран
    говорит прямо, что ссылки нет, вместо кнопки в никуда. Это то же честное
    состояние, что в клиенте: «Ссылка на вход ещё не готова.»

    `error_state` — причина отказа по имени из `TELEGRAM_STATES`; текст берётся
    отсюда, а не сочиняется на экране. Незнакомая причина (новый код бота)
    трактуется как истёкшее окно — начать заново, — а пустая страница не
    показывается. Свободный `error` остаётся для прочих отказов входа.

    `busy` — «Проверяем…» и заблокированная кнопка: второй тап не должен слать
    второй запрос тем же кодом (та же ошибка, что уже ловили в клиенте).
    """
    if error is None and error_state is not None:
        error = TELEGRAM_STATES.get(error_state, TELEGRAM_CODE_EXPIRED)
    template = _ENV.get_template("login_telegram.html")
    return template.render(
        **_base_context(),
        telegram_url=telegram_url,
        # `public_code` — код начатого челленджа. Он не секрет: он и так в
        # `deep_link` у человека, и этим полем экран говорит серверу, о каком
        # входе спрашивает. Секрет челленджа сюда не попадает никогда.
        public_code=public_code,
        link_ready=bool(telegram_url),
        link_not_ready=TELEGRAM_LINK_NOT_READY,
        error=error,
        busy=busy,
        form_action=form_action,
        restart_url=restart_url,
        check_label=check_label,
    )


def render_telegram_return(
    *,
    public_code: str,
    nonce: str,
    form_action: str = TELEGRAM_VERIFY_ACTION,
    restart_url: str = TELEGRAM_RESTART_URL,
) -> str:
    """Страница возврата по ссылке из Telegram: кнопка, а не вход на GET.

    Ссылку из сообщения бота открывает не только человек: Telegram строит по
    ней превью и заходит сам. Пока возврат выполнял вход прямо в GET, это
    превью расходовало одноразовый челлендж — человек получал код, а ввод его
    уже ни к чему не приводил (`operation_not_found`). Поэтому GET только
    показывает эту страницу, а вход выполняет POST по нажатию.

    `nonce` — тот же код, что бот прислал в чат. Он живёт в скрытом поле и
    уходит телом POST, а не повторно в адресе.
    """
    template = _ENV.get_template("login_telegram_return.html")
    return template.render(
        **_base_context(),
        public_code=public_code,
        nonce=nonce,
        form_action=form_action,
        restart_url=restart_url,
    )


def handoff_web_action(ticket: str) -> str:
    """Адрес POST-формы подтверждения быстрого входа.

    Билет экранируется как сегмент пути: он предъявительский, и лишние символы
    в адресе разошлись бы с тем, что разберёт роут.
    """
    return f"{HANDOFF_WEB_PATH}/{quote(ticket, safe='')}"


def handoff_app_url(ticket: str) -> str:
    """Ссылка в Android-приложение со схемой `vpnapp://`, несущая тот же билет.

    Схему принимает установленное приложение; если его нет, браузер просто не
    откроет ссылку — страница рядом объясняет, что установить его нужно из бота.
    """
    return f"{HANDOFF_APP_SCHEME}://handoff?ticket={quote(ticket, safe='')}"


def render_handoff_confirm(*, ticket: str, form_action: str | None = None) -> str:
    """Страница подтверждения входа по ссылке из бота.

    GET показывает только кнопку и не расходует билет: ссылку открывают и
    превью-боты. Вход выполняет POST-форма на тот же адрес — единственное
    действие, которое погасит одноразовый билет.
    """
    template = _ENV.get_template("handoff_confirm.html")
    return template.render(
        **_base_context(),
        ticket=ticket,
        form_action=form_action or handoff_web_action(ticket),
    )


def render_handoff_app(*, ticket: str, app_url: str | None = None) -> str:
    """Мост в Android-приложение: кнопка `vpnapp://handoff?ticket=...`.

    Билет остаётся одноразовым и на этой странице: GET его не расходует, а
    приложение обменивает его через тот же API бота.
    """
    template = _ENV.get_template("handoff_app.html")
    return template.render(
        **_base_context(),
        ticket=ticket,
        app_url=app_url or handoff_app_url(ticket),
    )


def render_handoff_error(*, message: str, heading: str = "Ссылка не действует") -> str:
    """Честный экран отказа быстрого входа: без формы и без обещания сессии."""
    template = _ENV.get_template("handoff_error.html")
    return template.render(
        **_base_context(),
        heading=heading,
        message=message,
    )


# Адреса действий связывания. Собирает их роутер, а не шаблон, — здесь только
# значения по умолчанию, чтобы экран можно было отрендерить без роутера (тесты).
LINK_TELEGRAM_ACTION = "/account/link/telegram"
LINK_MAIL_ACTION = "/account/link/mail"
# Приём кода, отправленного на адрес: отдельный шаг привязки почты, а не тот же
# адрес с признаком. Один адрес на «выслать» и «проверить» не различить без
# скрытого поля-признака, и тогда отправку кода нельзя было бы повторить, не
# рискуя заодно проверить его.
LINK_MAIL_CONFIRM_ACTION = "/account/link/mail/confirm"
# Проверка привязки Telegram после подтверждения в боте: отдельный шаг того же
# сценария, что `LINK_TELEGRAM_ACTION`. Начать привязку и проверить её на одном
# адресе не различить без скрытого признака — как и у привязки почты.
LINK_TELEGRAM_VERIFY_ACTION = "/account/link/telegram/verify"
UNLINK_TELEGRAM_ACTION = "/account/unlink/telegram"
UNLINK_MAIL_ACTION = "/account/unlink/mail"

# Скачивание профиля идёт по id подписки: конфиг у подписки один, и адрес с
# отдельным `config_id` позволил бы запрашивать чужие конфиги перебором.
CONFIG_DOWNLOAD_BASE = "/subscriptions"


# --- подписки (W5.2, W5.4) -----------------------------------------------

# Что каждое состояние значит словами. «Истекла» и «заблокирована» — разные
# причины, и человеку за ними нужно разное: срок кончился — это часы, доступ
# закрыт сервисом — это не часы. Один общий текст «доступа нет» заставлял бы
# искать причину, которой на экране нет.
_SUBSCRIPTION_NOTES = {
    STATUS_ACTIVE: "Подписка действует до указанной даты.",
    STATUS_TRIAL: "Пробный период — до указанной даты.",
    STATUS_EXPIRED: "Срок подписки закончился.",
    STATUS_BLOCKED: "Доступ закрыт сервисом — это не связано со сроком.",
    STATUS_UNKNOWN: "Состояние подписки неизвестно. Обновите список чуть позже.",
}


def _pluralize_days(count: int) -> str:
    """«1 день», «2 дня», «5 дней».

    Русское склонение по числу: без него «осталось 1 дней» читается как сбой
    страницы, а не как срок. Исключение 11–14 — форма «дней», хотя последняя
    цифра выглядит подходящей.
    """
    tail = count % 100
    if 11 <= tail <= 14:
        return f"{count} дней"
    last = count % 10
    if last == 1:
        return f"{count} день"
    if 2 <= last <= 4:
        return f"{count} дня"
    return f"{count} дней"


def _end_date_text(view: SubscriptionView) -> str | None:
    """Срок словами или `None`, если он неизвестен.

    «Неизвестен» и «прошёл» — разные состояния, и свести их к прочерку значило
    бы показать истёкшую подписку как подписку без даты."""
    if not view.end_date_is_known or view.end_date is None:
        return None
    return view.end_date.strftime("%d.%m.%Y")


def _subscription_context(
    views: list[SubscriptionView],
    *,
    error: str | None = None,
    config_error: ConfigError | None = None,
    config_error_id: str | None = None,
    sort: str | None = None,
) -> dict[str, object]:
    """Подписки, какими их видит разметка: состояние, тон, пояснение, срок.

    Тон берётся у `theme` по причине `subscription_<status>` — не задаётся
    здесь. Именно поэтому «активна» приходит нейтральной: зелёный в теме
    закреплён за подтверждённой защитой, а срок о защите не говорит ничего.

    `config_error` с `config_error_id` кладут отказ в скачивании на карточку
    ровно той подписки, по которой его нажали. Экран у нас один — карточки, а
    не отдельная страница: человек нажал «Скачать» здесь, и ответ читает здесь
    же, не теряя, к чему он относился.

    `subscriptions_known` отделяет пустоту от неизвестности (issue #49).
    «Подписок нет» — утверждение о **известном** пустом списке (W4.3), и рядом с
    отказом (`error`) оно противоречило бы ему: список при отказе не пуст, а
    неизвестен, и человек прочёл бы «у вас ничего нет» вместо «повторите позже».
    Развилка нужна одна на все экраны, поэтому она здесь, а не в разметке:
    ошибок, после которых список неизвестен, набирается уже три (список не
    получен, бот недоступен, скачивание не состоялось).
    """
    refusal = (
        _config_refusal(config_error) if config_error is not None and config_error_id else None
    )
    ordered = sort_views(views, sort=sort)

    def row_of(view: SubscriptionView) -> dict[str, object]:
        days = view.days_left
        return {
            "id": view.id,
            "name": view.name,
            "file_name": f"{view.id}.ovpn",
            "status_label": view.status_label,
            "note": _SUBSCRIPTION_NOTES.get(view.status, _SUBSCRIPTION_NOTES[STATUS_UNKNOWN]),
            "tone": theme.tone_for(f"subscription_{view.status}").value,
            "end_date": _end_date_text(view),
            "days_left": _pluralize_days(days) if days is not None else None,
            # Предупреждение о близком сроке — отдельная строка, а не смена
            # тона: срок не опасность, и красить его нельзя (§7).
            "expires_soon": view.expires_soon,
            "usable": view.is_usable,
            "download_url": f"{CONFIG_DOWNLOAD_BASE}/{quote(str(view.id), safe='')}/config",
            "connect_url": f"/connect?profile={quote(str(view.id), safe='')}",
            "routes_url": f"/routes/edit?profile={quote(str(view.id), safe='')}",
            # Отказ виден только у своей подписки; у остальных — None.
            "refusal": refusal if view.id == config_error_id else None,
        }

    # Истёкшее уезжает в «Историю»: человек должен найти старую подписку, но не
    # спотыкаться о неё в списке того, чем пользуется сейчас. Заблокированная
    # остаётся: она не истекла, её разбирают, а не архивируют.
    rows = [row_of(view) for view in ordered if view.status != STATUS_EXPIRED]
    history_rows = [row_of(view) for view in ordered if view.status == STATUS_EXPIRED]
    return {
        "rows": rows,
        "history_rows": history_rows,
        "has_subscriptions": bool(ordered),
        "has_history": bool(history_rows),
        "has_current": bool(rows),
        "subscriptions_known": error is None,
        "summary": _subscription_summary(ordered, known=error is None),
        "sort_options": _sort_options(sort),
    }


# Подписи к порядкам списка. Здесь, а не в шаблоне: порядок и его название —
# одно решение, и разъехаться они не должны.
_SORT_LABELS = (
    (SORT_EXPIRY, "По остатку"),
    (SORT_LATEST, "По новизне"),
    (SORT_NAME, "По названию"),
)


def _sort_options(sort: str | None) -> list[dict[str, object]]:
    current = normalize_sort(sort)
    return [
        {"value": value, "label": label, "current": value == current}
        for value, label in _SORT_LABELS
    ]


def _subscription_summary(
    views: list[SubscriptionView], *, known: bool = True
) -> dict[str, object]:
    """Строка состояния наверху экрана: что действует и до какого числа.

    Берётся самая близкая к сроку работающая подписка — независимо от того,
    какой порядок человек выбрал в списке: предупредить нужно о той, которая
    кончится раньше всех, а не о верхней строке.

    Когда список **неизвестен** (`error`), строка молчит: «Подключений пока нет»
    рядом с отказом было бы утверждением о том, чего мы не знаем. Тогда не
    рисуется и вся верхняя карточка — покупать при недоступном боте тоже нельзя.
    """
    if not known or not views:
        # Пустой экран говорит о себе сам — карточкой «Подписок нет» с кнопкой.
        # Вторая строка «Подключений пока нет» над ней была бы тем же самым
        # дважды.
        return {"text": "", "download_url": None}
    usable = [view for view in views if view.is_usable]
    if not usable:
        return {"text": "Действующих подключений нет", "download_url": None}
    soonest = min(
        usable,
        key=lambda view: (
            view.end_date is None,
            view.end_date.timestamp() if view.end_date else 0.0,
            view.id,
        ),
    )
    if soonest.end_date is None or soonest.days_left is None:
        text = "Действует — срок не указан"
    else:
        text = (
            f"Действует до {soonest.end_date.strftime('%d.%m.%Y')}"
            f" · ещё {_pluralize_days(soonest.days_left)}"
        )
    return {
        "text": text,
        "download_url": f"{CONFIG_DOWNLOAD_BASE}/{soonest.id}/config",
    }


def _money_context(
    *,
    balance: Balance | None = None,
    referral: Referral | None = None,
    telegram_required: bool = False,
) -> dict[str, object]:
    """Деньги человека — баланс и рефералка — какими их видит разметка.

    Правило §7 держится тут: ни баланс, ни приглашённые не «достижение» и не
    «опасность». Зелёный в кабинете закреплён за подтверждённой защитой, а
    красный — за необратимым удалением аккаунта; на деньги не годится ни один.
    Поэтому блокам не назначается цвет вовсе — они читаются нейтральным текстом
    (`theme.tone_for` без причины даёт `neutral`).

    `telegram_required` — не «баланс равен нулю», а «баланса здесь нет». У
    аккаунта без Telegram кредит и рефералка живут на стороне бота под `chat_id`,
    которого у нас ещё нет, и рисовать вместо них `0 ₽` значило бы соврать:
    ноль читается как «вам ничего не начислили», тогда как на самом деле сумма
    просто нам неизвестна. Ноль, честно пришедший от бота, показывается — это
    другое состояние, и оно называется числом.
    """
    if telegram_required:
        return {
            "balance": None,
            "balance_text": None,
            "telegram_required": True,
            "balance_tone": theme.tone_for("balance").value,
            "referral": None,
            "referral_code": None,
            "referral_invited": None,
            "referral_earned": None,
        }

    balance_text = _rubles(balance.credit_rub) if balance is not None else None
    return {
        "balance": balance,
        "balance_text": balance_text,
        "telegram_required": False,
        "balance_tone": theme.tone_for("balance").value,
        "referral": referral,
        "referral_code": referral.referral_code if referral is not None else None,
        # Число приглашённых склоняется как «человек»: «приглашено 1 человек»,
        # но «2 человека». Без склонения строка читается машинной.
        "referral_invited": _people(referral.invited_count) if referral is not None else None,
        "referral_earned": _rubles(referral.rub_earned) if referral is not None else None,
    }


def _rubles(amount: int) -> str:
    """Сумма в рублях с разделителем разрядов и знаком валюты.

    Неразрывный пробел между разрядами — не украшение: «1000000 ₽» глазом не
    разбить на разряды, и человек читает не ту сумму. Неразрывный он ещё и
    затем, чтобы сумма не переносилась по строке посередине.
    """
    digits = f"{abs(int(amount)):,}".replace(",", " ")
    sign = "-" if amount < 0 else ""
    return f"{sign}{digits} ₽"


def _people(count: int) -> str:
    """«1 человек», «2 человека», «5 человек» — склонение по числу."""
    tail = count % 100
    if 11 <= tail <= 14:
        return f"{count} человек"
    last = count % 10
    if last == 1:
        return f"{count} человек"
    return f"{count} человека"


def render_subscriptions(
    views: list[SubscriptionView],
    *,
    error: str | None = None,
    config_error: ConfigError | None = None,
    config_error_id: str | None = None,
    notices: str | None = None,
    notices_tone: str = "neutral",
    balance: Balance | None = None,
    referral: Referral | None = None,
    telegram_required: bool = False,
    sort: str | None = SORT_EXPIRY,
) -> str:
    """Экран подписок: срок и состояние каждой, либо честное «подписок нет».

    Пустой список — состояние экрана, а не ошибка (W4.3): человек без подписки
    должен увидеть, что подписок нет, а не пустую страницу или сбой.

    Отказ в конфиге приходит сюда, а не на отдельный экран: `config_error` с
    `config_error_id` показывают причину на карточке нажатой подписки, и человек
    остаётся там, откуда скачивал (W5.4). `error` — про другое: сбой самого
    списка, у которого своей подписки нет.

    `error` гасит карточку «Подписок нет» (issue #49): с отказом на экране список
    не пуст, а **неизвестен**, и утверждать пустоту рядом с отказом нельзя.
    Пустой список без отказа остаётся честным состоянием (W4.3) — развилку
    держит `_subscription_context`.

    `notices_tone` — тон сообщения о действии, уже названный причиной из
    `theme`. Значение по умолчанию нейтральное: незачем подсвечивать то, о чём
    зрителя не просили.

    `balance` и `referral` — деньги человека (W5б, #40): накопленный кредит и
    реферальная программа. Показываются наравне с подписками, потому что в боте
    баланс списывается как скидка при выборе тарифа, и без него человек в
    кабинете увидел бы полную цену, которой в боте не платит. `None` в любом из
    них — «нечего показать», и тогда блок не рисуется; `telegram_required`
    отделяет это состояние от честного нуля текстом, а не значением.
    """
    template = _ENV.get_template("subscriptions.html")
    money_context = _money_context(
        balance=balance,
        referral=referral,
        telegram_required=telegram_required,
    )
    referral_code = money_context.get("referral_code")
    referral_share_url = ""
    if referral_code:
        invite_url = f"https://t.me/free1vpnbot?start=ref_{referral_code}"
        share_text = "Попробуй этот VPN — по моей ссылке скидка 10% на первый месяц"
        referral_share_url = (
            "https://t.me/share/url?url=" + quote(invite_url, safe="")
            + "&text=" + quote(share_text, safe="")
        )
    return template.render(
        **_base_context(),
        error=error,
        notices=notices,
        notices_tone=notices_tone,
        **_subscription_context(
            views,
            error=error,
            config_error=config_error,
            config_error_id=config_error_id,
            sort=sort,
        ),
        **money_context,
        referral_share_url=referral_share_url,
    )


def render_routes(
    views: list[SubscriptionView],
    *,
    error: str | None = None,
) -> str:
    """Экран «Настройка маршрутов»: активные профили и вход в редактор.

    Показываем только действующие подписки: настройка маршрутов имеет смысл
    для работающего профиля. Пустой список без отказа — честное состояние
    «сначала получите профиль», а при ошибке список неизвестен, поэтому
    шаблон не утверждает, что профилей нет.
    """
    active = [
        {
            "id": view.id,
            "name": view.name,
            "file_name": f"{view.id}.ovpn",
            "end_date": _end_date_text(view),
            "download_url": f"{CONFIG_DOWNLOAD_BASE}/{quote(str(view.id), safe='')}/config",
            "connect_url": f"/connect?profile={quote(str(view.id), safe='')}",
            "edit_url": f"/routes/edit?profile={quote(str(view.id), safe='')}",
        }
        for view in sort_views(views)
        if view.is_usable
    ]
    template = _ENV.get_template("routes.html")
    return template.render(
        **_base_context(),
        active_profiles=active,
        error=error,
    )


def render_routes_edit(
    *,
    profiles: list[dict],
    selected: dict,
    routes: list[dict],
    error: str | None = None,
    add_text: str = "",
    remove_text: str = "",
    presets_selected: list[str] | None = None,
    remove_selected: list[str] | None = None,
) -> str:
    """Форма настройки маршрутов выбранного профиля (нативная, без Telegram)."""
    template = _ENV.get_template("routes_edit.html")
    return template.render(
        **_base_context(),
        profiles=profiles,
        selected=selected,
        routes=routes,
        error=error,
        add_text=add_text,
        remove_text=remove_text,
        presets_selected=presets_selected or [],
        remove_selected=remove_selected or [],
    )


def render_routes_result(
    *,
    results: list[dict],
    download_all_url: str | None = None,
    changed_count: int = 0,
    import_uri: str | None = None,
) -> str:
    """Итог правки маршрутов по одному или нескольким профилям."""
    template = _ENV.get_template("routes_result.html")
    return template.render(
        **_base_context(),
        results=results,
        download_all_url=download_all_url,
        changed_count=changed_count,
        import_uri=import_uri,
    )


def render_routes_notice(message: str) -> str:
    """Понятный экран, когда ссылка на готовые файлы истекла/не найдена."""
    template = _ENV.get_template("routes_notice.html")
    return template.render(**_base_context(), message=message)


def render_miniapp(*, next_url: str = "/subscriptions") -> str:
    """Стартовая страница Telegram Mini App: JS получает initData и входит.

    Никаких данных аккаунта в разметке нет — их отдаёт только `/miniapp/auth`
    после проверки подписи initData ботом. `next_url` ограничен роутером
    белым списком путей кабинета.
    """
    return _ENV.get_template("miniapp.html").render(next_url=next_url)


# --- покупка: тариф и число устройств (#36) ------------------------------
#
# Первый шаг покупки — срок и число устройств — на одном экране. Цену на нём не
# считают — её считает `cabinet.pricing`, перенос формулы бота, и рендер лишь
# раскладывает готовые `PriceQuote` по вариантам. Так цена на экране и цена в
# боте остаются одним числом: впиши сюда сумму руками — и человек, вошедший по
# почте, увидел бы не то, что человек в Telegram.

# Срок и число устройств по умолчанию для платной покупки. 30 дней — с него
# начинается покупка в боте; одно устройство — тоже вход бота: комплект это
# уже скидка, и навязывать её на первом экране нельзя.
DEFAULT_BUY_DAYS = 30
DEFAULT_BUY_DEVICES = 1

# Пробный период. Отдельные константы, потому что 7 дней — не тариф из
# `PRICES`: бесплатный путь не должен брать первый платный срок (30 дней).
TRIAL_DAYS = 7
TRIAL_DEVICES = 1

# Сколько дней в «месяце» для цены в месяц. 30, как и в таблице спеки §2:
# 90/180/360 дней дают 133/125/108 ₽ — числа, которые человек видит в боте.
DAYS_PER_MONTH = 30

# Числа устройств, которые вообще предлагаются. Комплект образуют ровно 2 и 3 —
# только на них у `pricing` есть скидка; четвёртый вариант обещал бы несуществующее.
PURCHASE_DEVICES = (1, 2, 3)

# Рекомендуемый срок. Док продающего кабинета (§2) просит выделить **один**
# вариант: выбор из четырёх без подсказки — трение, а глаз идёт к подсказанному.
# Именно 180 дней, как записано в доке.
RECOMMENDED_DAYS = 180
BUY_RECOMMENDED_LABEL = "Рекомендуем"

# Продающий слой: тексты, которые снимают трение (§3, §4, §6 док).
#
# Цвета здесь нет намеренно. Док §5 разбирает это отдельно: у нас цвет несёт
# **состояние** (зелёный — замер, янтарный — процесс, красный — опасность), и
# покрасить кнопку в акцентный цвет значило бы завести второе значение у того
# же средства. Заметность делается размером, весом и положением.
#
# Микрокопия под кнопкой — самый дешёвый пункт списка (§6 п. 1): одна строка, а
# человек перестаёт бояться, что нажатие спишет деньги или попросит карту.
BUY_MICROCOPY = "Без карты на входе. Оплата — после выбора серверов."
SERVERS_MICROCOPY = "Оплата картой через ЮKassa. Автопродления нет."
CONFIRM_MICROCOPY = "Дальше — выбор серверов, оплата последним шагом."
CONFIRM_MONEY_NOTE = "Оплата — следующий шаг. Сейчас вы подтверждаете выбор."

# Гарантия возврата — рядом с кнопкой оплаты (§4 и §6 п. 6 дока). Слова взяты
# **из опубликованных условий** (§3 «Возврат средств») и не переписаны: обещание
# на экране оплаты должно совпадать с документом, с которым человек соглашается.
# Вторая формулировка разошлась бы с первой при первой правке.
PAY_GUARANTEE_TITLE = "Возврат средств"
PAY_GUARANTEE_NOTE = (
    "Если сервис не работает по нашей вине и мы не смогли решить проблему, "
    "напишите в поддержку — вернём деньги за неиспользованный период."
)
PAY_GUARANTEE_LINK_LABEL = "Условия"

# Бесплатный доступ — отдельным блоком и **выше** платных тарифов (§1, §6 п. 2).
# Он ведёт в тот же путь, но с бесплатной парой; право на него проверяет
# следующий экран, и обещать здесь успех нечем.
BUY_FREE_TITLE = f"{TRIAL_DAYS} дней бесплатно"
BUY_FREE_LEAD = f"Пробный период: {TRIAL_DAYS} дней и одно устройство. Карта не нужна."
BUY_FREE_CTA = "Начать бесплатно"
SERVERS_FREE_CTA = "Получить бесплатно"
SERVERS_FREE_MICROCOPY = "Списаний не будет: это бесплатный доступ."
# Отказ по бесплатному доступу: заголовок свой, текст — причина от бота
# (`TRIAL_REASON_TEXTS`), потому что причины разные и человеку нужна его.
PAY_TRIAL_TITLE = "Бесплатный доступ недоступен"

# Проценты комплекта здесь больше не нужны: на экране экономия в рублях (§6 п. 4
# дока), а процент остался в текстах бота. Сама скидка считается в `pricing` —
# кабинет её не повторяет.

# Отдельного текста про триал у платных вариантов больше нет: бесплатный доступ
# назван своим блоком выше тарифов (`BUY_FREE_*`), и вторая надпись про то же
# читалась бы как два разных предложения. Право на триал по-прежнему проверяется
# на шаге подтверждения — и проверка стоит на пути, а не в тексте.


def _pluralize_devices(count: int) -> str:
    """«1 устройство», «2 устройства», «5 устройств» — склонение по числу.

    Без него «2 устройство» читается как сбой страницы. Исключение 11–14 —
    форма «устройств», хотя последняя цифра выглядит подходящей.
    """
    tail = count % 100
    if 11 <= tail <= 14:
        return f"{count} устройств"
    last = count % 10
    if last == 1:
        return f"{count} устройство"
    if 2 <= last <= 4:
        return f"{count} устройства"
    return f"{count} устройств"


def _buy_periods(
    days: int, devices: int, calculator: Callable[..., PriceQuote]
) -> list[dict[str, object]]:
    """Варианты срока: цена из калькулятора, месячная цена и метка триала.

    Цена за период — ответ калькулятора на одно устройство: так её называет бот
    на шаге 1, до выбора числа устройств. Цена в месяц считается из той же суммы
    (целочисленно вниз), а не берётся вторым числом — иначе она разошлась бы с
    ценой за период при правке `PRICES`.
    """
    rows = []
    for period in sorted(pricing.PRICES):
        price = calculator(period, 1).final_price
        rows.append(
            {
                "days": period,
                "label": _pluralize_days(period),
                "price": _rubles(price),
                "per_month": _rubles(price * DAYS_PER_MONTH // period),
                "selected": period == days,
                "recommended": period == RECOMMENDED_DAYS,
                "url": f"/buy?days={period}&devices={devices}",
            }
        )
    return rows


def _buy_devices(
    days: int, devices: int, calculator: Callable[..., PriceQuote]
) -> list[dict[str, object]]:
    """Варианты числа устройств: скидка комплекта и сумма к оплате — из калькулятора.

    Процент скидки приходит из `pricing`, рубли экономии и итог — из ответа
    калькулятора на **выбранный** срок. Так «комплект 2 устройства: −10%» и
    «экономия 28 ₽» — свойства одного расчёта, а не двух чисел, которые могут
    разойтись.
    """
    rows = []
    for count in PURCHASE_DEVICES:
        quote = calculator(days, count)
        rows.append(
            {
                "count": count,
                "label": _pluralize_devices(count),
                # Рубли, а не проценты (§6 п. 4 дока): «−10%» требует счёта, а
                # «экономия 28 ₽» — нет. Сумма приходит из ответа калькулятора,
                # поэтому она не может разойтись со скидкой, которую он применил.
                "saved": _rubles(quote.bundle_discount) if quote.bundle_discount else None,
                "total": _rubles(quote.final_price),
                "selected": count == devices,
                "url": f"/buy?days={days}&devices={count}",
            }
        )
    return rows


def render_buy(
    *,
    days: int = DEFAULT_BUY_DAYS,
    devices: int = DEFAULT_BUY_DEVICES,
    calculator: Callable[..., PriceQuote] = pricing.calculate_price,
) -> str:
    """Экран покупки: срок и число устройств с ценой каждого варианта.

    `calculator` — шов, а не украшение: и роут, и тест зовут одну функцию, и
    подмена калькулятора на подставной доказуемо меняет разметку. Без шва тест
    на «цена считается, а не вписана» проверял бы разметку, а не расчёт.

    `days` и `devices` — выбранная пара. Экран показывает её итог, а варианты
    ведут себя как ссылки: выбор выражается адресом, пересчёт делает сервер, и
    экран работает без JavaScript — как и форма входа.
    """
    return _ENV.get_template("buy.html").render(
        **_base_context(),
        periods=_buy_periods(days, devices, calculator),
        device_options=_buy_devices(days, devices, calculator),
        total=_rubles(calculator(days, devices).final_price),
        # Переход на шаг подтверждения — с той же парой. Без него следующие шаги
        # существовали, а путь обрывался: человек выбирал тариф и дальше мог
        # попасть только зная адрес. Нашёл сквозной прогон.
        confirm_url=f"{BUY_CONFIRM_URL}?days={days}&devices={devices}",
        # Бесплатный доступ — тот же путь с бесплатной парой и признаком `free`.
        # Признак обязателен: на шаге оплаты по нему кабинет пойдёт бесплатным
        # путём, а без него тот же адрес привёл бы к оплате 30 дней за 140 ₽.
        free_url=(f"{BUY_CONFIRM_URL}?days={TRIAL_DAYS}&devices={TRIAL_DEVICES}&free=1"),
        free_title=BUY_FREE_TITLE,
        free_lead=BUY_FREE_LEAD,
        free_cta=BUY_FREE_CTA,
        microcopy=BUY_MICROCOPY,
        recommended_label=BUY_RECOMMENDED_LABEL,
    )


# --- покупка: подтверждение и серверы (#37, шаги 2–3) --------------------
#
# Шаг 2 показывает итог и **честное** право на триал: не оговорку «возможно,
# положен», а ответ бота. Шаг 3 — выбор серверов ровно по числу устройств, и
# это условие завершения, а не лимит (спека §1). Оба экрана работают без
# JavaScript: выбор выражается адресом, как и на первом шаге.

# Адрес шага 3: подтверждение ведёт на выбор серверов с той же парой.
BUY_SERVERS_URL = "/buy/servers"
# Адрес шага 2: с выбора серверов есть возврат к подтверждению.
BUY_CONFIRM_URL = "/buy/confirm"
# Шаг 4: экран оплаты и экран возврата. Оплата идёт по адресу с выбранным
# набором (`?days=&devices=&pick=`), возврат — по номеру заказа (`?order_id=`),
# как его подставит ЮKassa в `return_url`.
BUY_PAY_URL = "/buy/pay"
BUY_DONE_URL = "/buy/done"

# Тексты права на триал на шаге подтверждения. Проверка здесь уже сделана, и
# «доступен» — факт, а не обещание; но и он не значит «выдан»: оформление —
# следующий шаг, поэтому сказано «доступен», а не «получите».
TRIAL_AVAILABLE_NOTE = f"Доступен — {TRIAL_DAYS} дней можно оформить без оплаты."
# Коды причин отказа из бота (`utils/db.py`) — машинные, а не текст для человека.
# На каждый известный код своя формулировка: три причины — три разных объяснения,
# и свести их в одно «триал недоступен» значило бы отнять у человека подсказку,
# что именно мешает. Незнакомый код сюда не попадает и получает запасной текст
# (`TRIAL_UNKNOWN_REASON_NOTE`): показать его сырым — вывалить на экран
# `trial_used_by_chat_id`.
TRIAL_REASON_TEXTS: dict[str, str] = {
    "telegram_required": (
        "Выдаётся по Telegram, а к этому аккаунту он не привязан — проверить право не по чему."
    ),
    "trial_used_by_chat_id": "Этот Telegram уже использовал его раньше.",
    "trial_used_by_mail": "На эту почту его уже выдавали.",
}
# Формулировки причин стоят в **двух** местах: на подтверждении после метки
# «Пробный период.», а на отказе бесплатного пути — после заголовка
# «Бесплатный доступ недоступен.». Поэтому они не повторяют свой предмет:
# «Пробный период. Пробный период доступен» читалось бы как сбой страницы.
# Нашёл живой прогон в браузере.
#
# Незнакомая причина: бот знает причину, которой кабинет не понимает. Честный
# ответ — сказать, что право надо уточнить, а не подставить первое объяснение:
# догадка, выданная за сообщение сервиса, — та же ложь, что нарисованная кнопка.
TRIAL_UNKNOWN_REASON_NOTE = (
    "Право на него неясно: сервис назвал причину, которой кабинет не знает. Уточните в поддержке."
)
# Отдельное состояние: **сбой бота**, а не решение о человеке. Свести их значило
# бы читать недоступность сервиса как «триал вам не положен» — то есть выдавать
# отказ сети за отказ человеку.
TRIAL_UNREACHABLE_NOTE = (
    "Право на пробный период сейчас проверить нельзя: сервис не отвечает. Обновите страницу позже."
)


def trial_refusal_note(reason: str | None) -> str:
    """Причина отказа в бесплатном доступе — человеческим текстом.

    Одна функция на два места: шаг подтверждения показывает эту причину в блоке
    триала, а шаг оплаты — на экране отказа бесплатного пути. Вторая копия
    подстановки разошлась бы при первой правке, и человек прочитал бы на одном
    экране объяснение, а на другом — код.
    """
    return TRIAL_REASON_TEXTS.get(reason or "", TRIAL_UNKNOWN_REASON_NOTE)


def _trial_context(trial: TrialEligibility | None, *, unreachable: bool) -> dict[str, object]:
    """Право на триал, каким его видит разметка: факт, причина или сбой.

    Разведены три состояния, и это не украшение. «Доступен» — проверенный факт;
    «недоступен» — решение о человеке с конкретной причиной; «не проверено» —
    сбой бота, о человеке не говорящий. Слить последние два — и недоступность
    сервиса читалась бы как «вам не положено».

    Тон у всех нейтральный (§7): триал — не подтверждённая защита и не опасность,
    и красить его нечем. Признак `unreachable` нужен разметке, чтобы показать
    отдельное состояние своим текстом, а не тем же «недоступен».
    """
    if unreachable:
        return {
            "trial_state": "unreachable",
            "trial_available": False,
            "trial_note": TRIAL_UNREACHABLE_NOTE,
        }
    if trial is not None and trial.eligible:
        return {
            "trial_state": "available",
            "trial_available": True,
            "trial_note": TRIAL_AVAILABLE_NOTE,
        }
    reason = trial.reason if trial is not None else None
    note = trial_refusal_note(reason)
    return {
        "trial_state": "refused",
        "trial_available": False,
        "trial_note": note,
    }


def render_buy_confirm(
    *,
    days: int = DEFAULT_BUY_DAYS,
    devices: int = DEFAULT_BUY_DEVICES,
    trial: TrialEligibility | None = None,
    trial_unreachable: bool = False,
    free: bool = False,
    calculator: Callable[..., PriceQuote] = pricing.calculate_price,
) -> str:
    """Шаг 2: сводка заказа и честное право на триал.

    Цена берётся **у калькулятора** по паре `days`/`devices`, а не из адреса:
    адрес называет выбор, но не сумму, и принятая из адреса цена позволила бы
    купить за рубль. Тот же шов `calculator`, что у `render_buy`: подмена
    доказывает, что число посчитано, а не вписано.

    `trial` — ответ бота на `trial-eligibility`; `trial_unreachable` — бот не
    ответил. Это **разные** состояния с разными текстами (`_trial_context`):
    сбой сервиса не должен читаться как «триал вам не положен».

    Кнопка подтверждения ведёт на шаг 3 (`?days=&devices=`) — выбор уже выражен
    адресом, и хранить черновик на сервере здесь нечего.
    """
    # На бесплатном пути цены нет: сумма — не «0 ₽», а слово. Калькулятор
    # знает только платные сроки, и TRIAL_DAYS в `PRICES` нет.
    if free:
        total = "Бесплатно"
        money_note = SERVERS_FREE_MICROCOPY
    else:
        total = _rubles(calculator(days, devices).final_price)
        money_note = CONFIRM_MONEY_NOTE
    # Признак бесплатного пути едет дальше — до шага оплаты. Без него тот же
    # адрес привёл бы к оплате: шаг оплаты решает по нему, брать деньги или
    # выдавать по праву на триал.
    suffix = "&free=1" if free else ""
    return _ENV.get_template("buy_confirm.html").render(
        **_base_context(),
        days_label=_pluralize_days(days),
        devices_label=_pluralize_devices(devices),
        total=total,
        money_note=money_note,
        total_url=f"{BUY_SERVERS_URL}?days={days}&devices={devices}{suffix}",
        # Куда идти, когда бесплатного пути не будет: сразу к оплате этого же
        # срока. Серверы человек выберет там же, на шаге оплаты, — гонять его
        # через шаг выбора ради кнопки, которая всё равно откажет, незачем.
        pay_url=f"{BUY_PAY_URL}?days={days}&devices={devices}",
        microcopy=CONFIRM_MICROCOPY,
        back_url=f"/buy?days={days}&devices={devices}",
        **_trial_context(trial, unreachable=trial_unreachable),
    )


def _pluralize_servers(count: int) -> str:
    """«1 сервер», «2 сервера», «5 серверов» — склонение по числу.

    Без него «выбрано 2 сервер» читается как сбой страницы, как и в склонениях
    сроков и устройств. Исключение 11–14 — форма «серверов».
    """
    tail = count % 100
    if 11 <= tail <= 14:
        return f"{count} серверов"
    last = count % 10
    if last == 1:
        return f"{count} сервер"
    if 2 <= last <= 4:
        return f"{count} сервера"
    return f"{count} серверов"


def _order_url(base: str, days: int, devices: int, picks: list[str], *, free: bool = False) -> str:
    """Адрес шага покупки с текущим набором в query.

    Выбор выражается **адресом**, а не скрытым состоянием: так экран работает
    без JavaScript, а набор восстанавливается из ссылки. Один сервер может
    стоять несколько раз (комплект из одинаковых), поэтому повторяется
    параметр `pick`, а не счётчик — порядок и повторы сохраняются.

    Один сборщик на выбор серверов и на оплату: оба адреса несут один и тот же
    набор, и вторая копия формата разошлась бы при первой правке.

    `free` едет в адресе вместе с набором, и это **не** украшение: потеряйся он
    на ссылке «Добавить» — и человек, начавший с бесплатной кнопки, оказался бы
    на экране оплаты за платный срок. Нашёл сквозной прогон бесплатного пути.
    """
    parts = [f"days={days}", f"devices={devices}"]
    parts.extend(f"pick={quote(code)}" for code in picks)
    if free:
        parts.append("free=1")
    return f"{base}?{'&'.join(parts)}"


def _servers_url(days: int, devices: int, picks: list[str], *, free: bool = False) -> str:
    """Адрес выбора серверов — тот же сборщик, что у оплаты (`_order_url`)."""
    return _order_url(BUY_SERVERS_URL, days, devices, picks, free=free)


def render_buy_servers(
    *,
    days: int = DEFAULT_BUY_DAYS,
    devices: int = DEFAULT_BUY_DEVICES,
    servers: list[Server] | None = None,
    picked: list[str] | None = None,
    error: str | None = None,
    free: bool = False,
) -> str:
    """Шаг 3: выбор ровно столько серверов, сколько устройств (спека §1).

    Число выбранных — **условие завершения**, а не лимит: пока выбрано меньше
    `devices`, шаг не закончен. Один и тот же сервер можно выбрать несколько
    раз, поэтому выбор — список кодов с повторами, а не множество.

    Каждый сервер даёт две ссылки («добавить»/«убрать»), и обе — адрес. Ссылки
    собираются здесь, а не в шаблоне: адрес зависит от текущего набора и числа
    устройств, и вторая его копия в разметке разошлась бы при первой правке.

    Пустой список серверов — состояние экрана («серверов нет»), а не отказ:
    бот мог не отдать ни одного, и выдумывать сервер нельзя. `error` — **другой**
    случай: список не получен (бот не ответил). Их нельзя свести — «серверов нет»
    утверждало бы про список, которого кабинет не видел.
    """
    servers = servers or []
    picked = list(picked or [])
    total_picked = len(picked)
    complete = total_picked == devices
    # Признак бесплатного пути едет во **все** ссылки экрана — и в добавление
    # сервера, и в возврат к подтверждению. Потеряется на любой из них — и
    # человек вернётся к оплате того, что взял бесплатно.
    suffix = "&free=1" if free else ""
    rows = []
    for server in servers:
        chosen = picked.count(server.code)
        # Нельзя добавить сверх нужного: добавление остановлено на числе
        # устройств, и лишний сервер в адресе не привёл бы к переполнению.
        can_add = total_picked < devices
        rows.append(
            {
                "code": server.code,
                "name": server.name,
                "chosen": chosen,
                "chosen_label": _pluralize_servers(chosen) if chosen else None,
                "can_add": can_add,
                "can_remove": chosen > 0,
                "add_url": _servers_url(days, devices, [*picked, server.code], free=free),
                # Убираем **одно** вхождение: сервер мог стоять дважды, и снять
                # сразу оба значило бы потерять задуманный комплект.
                "remove_url": _servers_url(
                    days, devices, _without_one(picked, server.code), free=free
                ),
            }
        )
    return _ENV.get_template("buy_servers.html").render(
        **_base_context(),
        days_label=_pluralize_days(days),
        devices_label=_pluralize_devices(devices),
        days=days,
        devices=devices,
        rows=rows,
        error=error,
        has_servers=bool(rows),
        total_picked=total_picked,
        picked_label=_pluralize_servers(total_picked),
        remaining=devices - total_picked,
        complete=complete,
        back_url=f"{BUY_CONFIRM_URL}?days={days}&devices={devices}{suffix}",
        # Ссылка на оплату — только когда набор полон: «Готово» и есть то
        # состояние, в котором шаг 4 достижим. Сам адрес несёт выбранный набор.
        #
        # На бесплатном пути кнопка не обещает оплаты: там не платят. Текст и
        # микрокопия переключаются признаком `free`, а сам признак едет в адрес
        # шага 4 — он решает, брать деньги или выдавать по праву на триал.
        pay_url=_order_url(BUY_PAY_URL, days, devices, picked, free=free),
        pay_label=SERVERS_FREE_CTA if free else "Перейти к оплате",
        pay_microcopy=SERVERS_FREE_MICROCOPY if free else SERVERS_MICROCOPY,
        # Гарантия — рядом с кнопкой оплаты, где решение и принимается (§4 дока).
        # На бесплатном пути её нет: возвращать нечего, и обещание возврата в
        # месте, где денег не берут, читалось бы как условие бесплатности.
        guarantee_title=None if free else PAY_GUARANTEE_TITLE,
        guarantee_note=None if free else PAY_GUARANTEE_NOTE,
        guarantee_link=TERMS_URL,
        guarantee_link_label=PAY_GUARANTEE_LINK_LABEL,
    )


def _without_one(picks: list[str], code: str) -> list[str]:
    """Список без **одного** вхождения `code`.

    Убираем по одному, а не все сразу: сервер мог быть выбран нарочно несколько
    раз (комплект из одинаковых), и снять их все одной ссылкой значило бы
    разрушить выбор, которого человек не просил разрушать.
    """
    result = list(picks)
    if code in result:
        result.remove(code)
    return result


# --- покупка: оплата и возврат (шаг 4, #61) ------------------------------
#
# Два экрана одного шага. «Оплата» — короткий развилочный экран: увести на
# страницу ЮKassa или честно сказать, почему не увезли. «Возврат» — состояние
# **заказа**, и «оплачено» на нём стоит только когда так говорит заказ, а не
# потому что человек вернулся на страницу: возврат подделывается, подтверждение
# приходит вебхуком (спека §3).
#
# Тон у обоих нейтральный (§7): оплата — ни подтверждённая защита, ни опасность,
# и зелёного на этих экранах нет. Тексты вынесены в константы — их сверяет тест
# по имени, и так строка живёт в одном месте.

# Аккаунт без Telegram. Это **граница сервиса**, а не сбой: конфиг выдаётся
# Telegram-аккаунту (`_subscription_rows` бота), и продавать нечего. Сказано, что
# именно делать (привязать Telegram), а не «оплата недоступна» без выхода.
PAY_TELEGRAM_REQUIRED_NOTE = (
    "Оплата доступна аккаунту с привязанным Telegram: конфиг выдаётся "
    "Telegram-аккаунту, и выдать его на одну почту некуда. Привяжите Telegram "
    "и вернитесь к оплате."
)
# Набор серверов не собран. Это не «ошибка оплаты»: до оплаты дело не дошло,
# и человек возвращается ровно на тот шаг, который не закончен.
PAY_INCOMPLETE_NOTE = (
    "Выбор серверов не закончен: серверов должно быть ровно столько, "
    "сколько устройств. Вернитесь к выбору серверов."
)
# Бот не ответил. Отдельное состояние, а не «ошибка оплаты»: причина не в
# человеке и не в оплате, и действие другое — повторить позже.
PAY_BOT_UNREACHABLE_NOTE = (
    "Сервис сейчас не отвечает — оформить заказ не удалось. Повторите чуть позже."
)
# Бот отказал по другой причине (не «нет Telegram»). Общий текст с действием в
# заказе, а не в оплате: к оплате человека ещё не подвели.
PAY_ORDER_REJECTED_NOTE = (
    "Не удалось оформить заказ. Вернитесь к выбору и попробуйте ещё раз; "
    "если не помогает — повторите позже."
)
# Платёж не создан: провайдер не ответил или магазин не настроен. Это **не** то
# же, что недоступность бота, и текст у него свой — иначе «оплата не началась»
# читалось бы как «это вы сделали что-то не так».
PAY_FAILED_NOTE = (
    "Не удалось перейти к оплате. Заказ создан, но страница оплаты не выдана — "
    "попробуйте ещё раз чуть позже."
)

# Тексты экрана возврата. «Оплачено» — факт из заказа, а не догадка: заказ
# говорит `completed`, и только тогда это слово стоит на экране.
PAY_DONE_PAID_NOTE = (
    "Оплата прошла. Конфигурации уже в разделе подписок. Нажмите «Подключить VPN» — "
    "там кнопка «Открыть в OpenVPN Connect» и шаги под ваше устройство. "
    "Если к аккаунту привязана почта, копия приходит письмом."
)
# Пробный период: доступа выдан, но денег не было. «Оплата прошла» здесь —
# неправда, а сумма «0 ₽» рядом с ней читается как сбой: человек ищет списание,
# которого не было. Нашёл живой прогон бесплатного пути.
PAY_DONE_FREE_TITLE = "Доступ выдан"
PAY_DONE_FREE_NOTE = (
    "Пробный период оформлен. Конфигурации уже в разделе подписок. Нажмите «Подключить VPN» — "
    "там кнопка «Открыть в OpenVPN Connect» и шаги под ваше устройство. "
    "Если к аккаунту привязана почта, копия приходит письмом."
)
# Сумма бесплатного заказа: ноль здесь — это «ничего не платили», а не «ноль
# рублей к оплате». Так и сказано, словом.
PAY_DONE_FREE_TOTAL = "Бесплатно"
# Подтверждение приходит вебхуком, и это может занять секунды: «ещё не оплачено»
# и «оплата не прошла» — разные вещи, и экран говорит первое честно, не обещая
# и не пугая.
PAY_DONE_PENDING_NOTE = (
    "Оплата ещё не подтверждена. Подтверждение приходит отдельным сообщением от "
    "платёжного сервиса и может занять несколько секунд — обновите страницу чуть позже."
)
PAY_DONE_CANCELLED_NOTE = "Заказ отменён."
PAY_DONE_NOT_FOUND_NOTE = "Заказ не найден. Возможно, ссылка устарела."
PAY_DONE_UNREACHABLE_NOTE = (
    "Не удалось узнать состояние заказа: сервис не отвечает. Обновите страницу позже."
)


def render_buy_pay(
    *,
    state: str,
    days: int = DEFAULT_BUY_DAYS,
    devices: int = DEFAULT_BUY_DEVICES,
    back_url: str | None = None,
    retry_url: str | None = None,
    buy_url: str = "/buy",
    note: str | None = None,
) -> str:
    """Шаг 4: экран оплаты в состояниях, когда увести на оплату нельзя.

    Успешный путь на этом экране не рисуется вовсе: он **редирект** на страницу
    ЮKassa, и рендерить там нечего. Сюда попадают только отказы, и каждый — своё
    состояние со своим текстом и **своим действием**: «нет Telegram» ведёт
    привязать Telegram, «набор не собран» — назад к серверам, «бот молчит» —
    повторить. Свести их к одному «оплата не удалась» значило бы отнять у
    человека единственную подсказку, что делать.

    `state` — имя состояния (`telegram_required`, `incomplete`, `bot_unreachable`,
    `rejected`, `payment_failed`, `trial_refused`). Разметка берёт по нему текст
    и действие, а не ветвится по сырым строкам на месте.

    `note` — текст для состояний, у которых он **не свой**: отказ в бесплатном
    доступе называет причину, а причину знает бот (`TRIAL_REASON_TEXTS`), и
    подставлять туда общую фразу значило бы скрыть от человека, почему нельзя.
    """
    states: dict[str, dict[str, str | None]] = {
        "telegram_required": {
            "title": "Оплата недоступна",
            "note": PAY_TELEGRAM_REQUIRED_NOTE,
            "action_url": "/account",
            "action_label": "Привязать Telegram",
        },
        "trial_refused": {
            "title": PAY_TRIAL_TITLE,
            "note": note,
            # Действие — выбрать платный тариф, а не вернуться к серверам:
            # бесплатный путь для этого человека закрыт, и возврат к выбору
            # серверов вёл бы его по тому же кругу.
            "action_url": buy_url,
            "action_label": "Выбрать тариф",
        },
        "incomplete": {
            "title": "Выбор не закончен",
            "note": PAY_INCOMPLETE_NOTE,
            "action_url": back_url,
            "action_label": "Выбрать серверы",
        },
        "bot_unreachable": {
            "title": "Сервис не отвечает",
            "note": PAY_BOT_UNREACHABLE_NOTE,
            "action_url": retry_url,
            "action_label": "Повторить",
        },
        "rejected": {
            "title": "Заказ не оформлен",
            "note": PAY_ORDER_REJECTED_NOTE,
            "action_url": back_url,
            "action_label": "Вернуться к выбору",
        },
        "payment_failed": {
            "title": "Оплата не начата",
            "note": PAY_FAILED_NOTE,
            "action_url": retry_url,
            "action_label": "Повторить",
        },
    }
    context = states.get(state, states["payment_failed"])
    return _ENV.get_template("buy_pay.html").render(
        **_base_context(),
        days_label=_pluralize_days(days),
        devices_label=_pluralize_devices(devices),
        state=state,
        title=context["title"],
        note=context["note"],
        action_url=context["action_url"],
        action_label=context["action_label"],
    )


def render_buy_done(
    *,
    order: Order | None = None,
    unreachable: bool = False,
    not_found: bool = False,
    refresh_url: str | None = None,
) -> str:
    """Экран возврата: состояние **заказа**, как его отдаёт бот.

    «Оплачено» стоит здесь только когда заказ говорит `completed`. Заказ ещё
    `pending` — экран честно говорит, что подтверждение не пришло: вебхук может
    дойти через секунды после возврата, и объявлять оплату по возврату значило бы
    выдать подделываемый переход за подтверждение (спека §3).

    Про письмо здесь **не сказано** намеренно: доставка письма — отдельная
    работа, и обещать её, пока её нет, нечем.

    Три состояния разведены: заказ прочитан (`order`), заказ не найден
    (`not_found`) и «состояние неизвестно» (`unreachable` — бот не ответил).
    Свести последние два значило бы прочитать недоступность сервиса как «заказа
    нет».
    """
    if not_found:
        title, note, tone = "Заказ не найден", PAY_DONE_NOT_FOUND_NOTE, "refused"
    elif unreachable:
        title, note, tone = "Состояние неизвестно", PAY_DONE_UNREACHABLE_NOTE, "unreachable"
    elif order is not None and order.status == ORDER_COMPLETED and order.amount_rub == 0:
        # Нулевая сумма — это пробный период, а не «оплатил ноль рублей».
        title, note, tone = PAY_DONE_FREE_TITLE, PAY_DONE_FREE_NOTE, "paid"
    elif order is not None and order.status == ORDER_COMPLETED:
        title, note, tone = "Оплачено", PAY_DONE_PAID_NOTE, "paid"
    elif order is not None and order.status == ORDER_CANCELLED:
        title, note, tone = "Заказ отменён", PAY_DONE_CANCELLED_NOTE, "refused"
    else:
        title, note, tone = "Оплата не подтверждена", PAY_DONE_PENDING_NOTE, "pending"
    happ_links = (
        tuple(dict.fromkeys(c.subscription_url for c in order.configs if c.subscription_url))
        if order and tone == "paid"
        else ()
    )
    if happ_links:
        note = "Скопируйте ссылку и добавьте её в Happ."
    return _ENV.get_template("buy_done.html").render(
        happ_links=happ_links,
        **_base_context(),
        state=tone,
        title=title,
        note=note,
        order_id=order.order_id if order is not None else None,
        days_label=_pluralize_days(order.days) if order is not None and order.days else None,
        devices_label=(
            _pluralize_devices(order.devices) if order is not None and order.devices else None
        ),
        total=_done_total(order) if order is not None else None,
        refresh_url=refresh_url,
    )


def _done_total(order: Order) -> str:
    """Сумма на экране возврата: у бесплатного заказа это слово, а не «0 ₽».

    «0 ₽» рядом с «оплата прошла» противоречит само себе, а рядом с «доступ
    выдан» — выглядит как сбой. Ноль здесь значит «ничего не платили», и это
    сказано словом.
    """
    return PAY_DONE_FREE_TOTAL if order.amount_rub == 0 else _rubles(order.amount_rub)


# --- юридические документы ----------------------------------------------
#
# Тексты перенесены **дословно** из опубликованных документов сервиса (шаблоны
# `legal_terms.html`, `legal_privacy.html`). Экран входа обещает человеку, что,
# нажимая кнопку, он соглашается с условиями, — и обещание выполнимо только если
# эти условия открываются. До этого их не было в кабинете вовсе: ссылки со
# входа вели в 404 (нашла живая проверка).

LEGAL_TEMPLATES = {
    "terms": "legal_terms.html",
    "privacy": "legal_privacy.html",
}


def render_legal(page: str) -> str:
    """Юридический документ кабинета. Слова — исходные, вёрстка — кабинетная."""
    template = LEGAL_TEMPLATES.get(page)
    if template is None:  # pragma: no cover - недостижимо: имена страниц в LEGAL_TEMPLATES
        raise KeyError(f"неизвестный документ: {page}")
    return _ENV.get_template(template).render(**_base_context())


# --- связывание способов входа (W5.3) ------------------------------------

_TELEGRAM_MASK = "••••"


def _mask_telegram(chat_id: int) -> str:
    """Telegram ID маской, кроме последних четырёх цифр.

    Экран видят глазами, и скриншот из него уходит в поддержку. Полный id там
    не нужен: по последним цифрам владелец узнаёт свой аккаунт, а профиль по
    снимку не утекает.
    """
    text = str(chat_id)
    tail = text[-4:] if len(text) > 4 else text
    return f"{_TELEGRAM_MASK} {tail}"


# Как способы называются в разметке. Ключи — те же `mail`/`telegram`, что
# приходят от бота в `remaining_method`: назвать их словами должен экран, а не
# бот, потому что «Telegram» с большой буквы и «почта» строчными — вопрос
# русской подписи, а не контракта.
_UNLINK_METHOD_LABELS = {"telegram": "Telegram", "mail": "почта"}


def _pluralize_configs(count: int) -> str:
    """«1 конфиг», «2 конфига», «5 конфигов».

    Склонение по числу — как у дней подписки: без него «затронуто 1 конфигов»
    читается как сбой страницы. 11–14 — форма «конфигов», хотя последняя цифра
    выглядит подходящей.
    """
    tail = count % 100
    if 11 <= tail <= 14:
        return f"{count} конфигов"
    last = count % 10
    if last == 1:
        return f"{count} конфиг"
    if 2 <= last <= 4:
        return f"{count} конфига"
    return f"{count} конфигов"


def _unlink_note(method: str, preview: object) -> dict[str, object] | None:
    """Последствие отвязки `method` — или `None`, если говорить нечего.

    Ноль затронутых конфигов — это не «ноль конфигов» на экране, а **тишина**:
    предупреждение о том, чего не будет, пугает зря и мешает прочитать то, что
    важно. Поэтому блок про конфиги существует ровно тогда, когда их затронуто
    больше нуля.

    Судьба доступа у двух способов разная, и это не косметика. Конфиги живут на
    `chat_id`, а не на аккаунте: при отвязке почты ключом остаётся Telegram, и
    конфиги достижимы; при отвязке Telegram ключ уходит, а почта его не несёт —
    конфиги остаются в системе, но достать их нечем. Тексты намеренно разные, и
    «останутся» в них честное: где доступ сохраняется — так и сказано, где
    теряется — сказано, что именно потеряется, а не что «конфиги исчезнут».
    """
    configs = int(getattr(preview, "configs_affected", 0) or 0)
    if configs <= 0:
        return None

    remaining = getattr(preview, "remaining_method", None)
    remaining_label = _UNLINK_METHOD_LABELS.get(remaining) if remaining else None

    if method == "mail":
        # Почта конфигов не несёт: их держит Telegram, и его мы не трогаем.
        # Без имени остающегося ключа фразу не строим: «ключ для них — None»
        # было бы хуже молчания, а бот в норме ключ называет (конфиги есть
        # только когда есть `chat_id`, а он и есть остающийся способ).
        outcome = (
            f"Ключ для них — {remaining_label}, и вход по нему остаётся. "
            "Конфиги останутся доступны."
            if remaining_label
            else "Конфиги останутся доступны через второй способ входа."
        )
        key = f"Основным способом входа останется {remaining_label}." if remaining_label else ""
    else:
        # Telegram — держатель конфигов. Уйдёт он — у почты нет `chat_id`,
        # к которому их перепривязать. Обещать «останутся у вас» здесь нельзя:
        # они останутся в системе, но доступа к ним не будет.
        outcome = (
            "Конфиги привязаны к Telegram. После отвязки достать их будет нечем: "
            "у почты нет связи с ними. В системе они останутся, но доступ к ним потеряется."
        )
        key = (
            f"Основным способом входа останется {remaining_label}, "
            "но ключом для конфигов он не станет."
            if remaining_label
            else ""
        )

    return {
        "count": _pluralize_configs(configs),
        "outcome": outcome,
        "key": key,
        # Идущего процесса здесь нет: отвязка ещё не начата, и подтверждённой
        # защиты тоже нет — это состояние. Тон берётся у темы (неизвестная
        # причина не названа, и это её документированное поведение —
        # приглушить, а не покрасить), а не пишется цветом: отвязка с потерей
        # доступа это состояние, а не опасность (§7).
        "tone": theme.tone_for("unlink_consequence").value,
        # Явное подтверждение нужно там, где теряется доступ, и только там.
        # При отвязке почты ключ остаётся — галочка была бы трением без
        # причины; при отвязке Telegram теряется доступ к конфигам, и одного
        # текста над кнопкой мало: его прочитают не все. Для 0 конфигов блок не
        # строится вовсе.
        "needs_confirm": method == "telegram",
    }


def _unlink_notes(previews: dict[str, object] | None) -> dict[str, dict[str, object] | None]:
    """Заметки о последствиях для обоих способов. Без данных — обе пустые.

    `None` в значении значит «показывать нечего» и читается шаблоном как
    отсутствие блока. Отсутствие данных (роутер не собрал preview) сводится к
    тому же: экран не выдумывает последствие, которого не знает.
    """
    previews = previews or {}
    return {
        method: _unlink_note(method, previews[method])
        for method in ("mail", "telegram")
        if method in previews
    }


def render_linking(
    account: Account,
    *,
    error: str | None = None,
    notice: str | None = None,
    notice_tone: str = "neutral",
    mail_pending: str | None = None,
    telegram_link_url: str | None = None,
    telegram_link_code: str | None = None,
    unlink_previews: dict[str, object] | None = None,
    link_telegram_action: str = LINK_TELEGRAM_ACTION,
    link_telegram_verify_action: str = LINK_TELEGRAM_VERIFY_ACTION,
    link_mail_action: str = LINK_MAIL_ACTION,
    link_mail_confirm_action: str = LINK_MAIL_CONFIRM_ACTION,
    unlink_telegram_action: str = UNLINK_TELEGRAM_ACTION,
    unlink_mail_action: str = UNLINK_MAIL_ACTION,
) -> str:
    """Экран способов входа: что привязано и чем привязать второе.

    Отвязка предлагается только там, где после неё останется второй способ:
    кнопка «отвязать» у единственного входа вела бы к недоступному навсегда
    аккаунту (§8). Экран не даёт нажать то, что всё равно будет отвергнуто.

    `mail_pending` — адрес, на который код уже отправлен, но ещё не подтверждён.
    `None` значит «шага ввода ещё нет», и карточка почты показывает форму
    адреса. Заданный адрес переключает карточку на шаг ввода кода: показать
    форму адреса после отправки значило бы попросить адрес второй раз, а
    отправленный код проверить нечем. Адрес здесь нужен ещё и потому, что
    человек должен видеть, на **какой** ящик ушло письмо, — он мог ввести
    другой.

    `telegram_link_code` — начатый челлендж привязки Telegram: код, по которому
    кабинет находит у себя секрет. Заданный код переключает карточку Telegram на
    шаг подтверждения: кнопку «Открыть Telegram» (ссылка `telegram_link_url` из
    `deep_link`) и поле кода из бота. `None` — привязка не начата, карточка
    показывает кнопку «Привязать Telegram». Тем же приёмом, что у почты: показать
    стартовую кнопку на начатом челлендже значило бы начать второй и потерять
    первый. `public_code` — **не секрет**: он и так у человека в ссылке.

    `unlink_previews` — по записи на способ (`mail`/`telegram`) с числом
    затронутых конфигов и остающимся ключом, как их отдаёт бот (§4а). Экран
    показывает это **до** кнопки: человек должен узнать, что потеряет доступ к
    конфигам, а не обнаружить это после нажатия. Ноль конфигов и отсутствие
    данных одинаково не рисуют блок — нечего предупреждать.
    """
    telegram_linked = account.chat_id is not None
    mail_linked = account.mail is not None
    notes = _unlink_notes(unlink_previews)
    return _ENV.get_template("linking.html").render(
        **_base_context(),
        error=error,
        notice=notice,
        notice_tone=notice_tone,
        telegram_linked=telegram_linked,
        mail_linked=mail_linked,
        telegram_id=_mask_telegram(account.chat_id) if account.chat_id is not None else None,
        mail=account.mail,
        mail_pending=mail_pending,
        # Шаг подтверждения привязки Telegram активен, пока есть начатый челлендж.
        telegram_link_pending=bool(telegram_link_code),
        telegram_link_url=telegram_link_url,
        telegram_link_code=telegram_link_code,
        can_link_telegram=account.can_link_telegram(),
        can_link_mail=account.can_link_mail(),
        # Отвязка возможна, только если останется другой способ входа.
        can_unlink_telegram=telegram_linked and mail_linked,
        can_unlink_mail=mail_linked and telegram_linked,
        unlink_mail_note=notes.get("mail"),
        unlink_telegram_note=notes.get("telegram"),
        link_telegram_action=link_telegram_action,
        link_telegram_verify_action=link_telegram_verify_action,
        link_mail_action=link_mail_action,
        link_mail_confirm_action=link_mail_confirm_action,
        unlink_telegram_action=unlink_telegram_action,
        unlink_mail_action=unlink_mail_action,
    )


# --- конфиг не выдан (W4.2, W5.4) ----------------------------------------

# Тексты отказов в скачивании. У каждого своё действие, поэтому и свой текст:
# «обновите список» и «попробуйте позже» — не одно и то же, и свалить их в
# «ошибка» значило бы лишить человека единственной подсказки. Тон у всех
# нейтральный: отказ в конфиге — состояние, а не опасность (§7).
_CONFIG_ERROR_TEXTS: dict[type[ConfigError], tuple[str, str]] = {
    SubscriptionInactive: (
        "Конфиг недоступен",
        "Подписка не даёт доступа к подключению. Проверьте её срок и состояние.",
    ),
    ConfigNotFound: (
        "Конфиг не найден",
        "Такого подключения нет или оно больше не принадлежит аккаунту.",
    ),
    ConfigRevoked: (
        "Доступ к подключению отозван",
        "Это решение сервиса, а не сбой загрузки. Возьмите другое подключение.",
    ),
    ConfigRetired: (
        "Подключение снято с сервера",
        "Оно устарело. Выберите другое подключение в списке.",
    ),
    DownloadRateLimited: (
        "Слишком много скачиваний",
        "Подождите немного и попробуйте снова — так мы защищаем аккаунт от перебора.",
    ),
}

CONFIG_ERROR_FALLBACK = (
    "Не удалось получить конфиг",
    "Повторите попытку. Если не поможет — напишите в поддержку.",
)
# Закрытый список отказов, у которых есть свой текст. Незнакомый отказ сюда не
# попадает и получает запасной текст: придумывать ему причину на экране значило
# бы выдавать догадку за сообщение сервиса.
CONFIG_ERRORS: tuple[type[ConfigError], ...] = tuple(_CONFIG_ERROR_TEXTS)


def _config_error_text(error: ConfigError) -> tuple[str, str]:
    """Текст отказа по типу исключения.

    Сравнение идёт по `isinstance`, а не по точному типу: отказ может прийти
    подклассом (так `DownloadRateLimited` расширяет `ConfigError`), и точное
    совпадение отдало бы ему запасной текст мимо собственной подсказки про
    ожидание. Порядок обхода — от конкретного к общему: `ConfigError` в конце.
    """
    for kind in CONFIG_ERRORS:
        if isinstance(error, kind):
            return _CONFIG_ERROR_TEXTS[kind]
    return CONFIG_ERROR_FALLBACK


def _config_refusal(error: ConfigError) -> dict[str, object]:
    """Отказ в конфиге, каким его кладут на карточку подписки.

    Тип исключения — часть поведения, а не деталь: вызывающий код отдаёт сам
    объект отказа, и разметка получает готовые текст и заголовок. У
    `DownloadRateLimited` есть срок ожидания, поэтому он несёт ещё и
    `retry_after`: «попробуйте позже» без числа не подсказывает, сколько ждать.
    """
    title, note = _config_error_text(error)
    return {
        "title": title,
        "note": note,
        "retry_after": getattr(error, "retry_after_seconds", None),
    }


# --- смена региона (контракт §7) ------------------------------------------

# Тексты отказов — по коду от бота, а не один на всё: «вы уже здесь» и
# «направление недоступно» требуют разных действий, и общее «не удалось»
# лишило бы человека единственной подсказки.
REGION_ERRORS = {
    "telegram_required": (
        "Смена региона доступна аккаунту с привязанным Telegram — платформа знает человека по нему."
    ),
    "invalid_target": "Такого направления нет. Выберите другое.",
    "target_is_current": "Вы уже в этом регионе — выберите другое направление.",
    "target_unavailable": "Направление временно недоступно. Попробуйте позже.",
    "limit_exceeded": "Лимит смен региона на эту неделю исчерпан.",
}
REGION_UNREACHABLE = "Сервис смены региона не отвечает. Попробуйте позже."
REGION_PENDING = "Готовим новый ключ — это занимает до минуты. Обновите страницу."
REGION_DONE = "Новый ключ выпущен. Старый отозван."
REGION_FAILED = "Перевыпустить не удалось."


def region_error_text(code: str | None) -> str:
    """Текст отказа по коду от бота; незнакомый код — общий текст, без сырого кода."""
    return REGION_ERRORS.get(str(code or ""), REGION_UNREACHABLE)


# Названия месяцев в родительном падеже: «9 ноября», а не «9 Ноябрь». Дата
# читается человеком, и машинная форма месяца выглядела бы на экране сбоем.
_MONTHS_GENITIVE = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


def format_reset_date(value: str | None) -> str:
    """«9 ноября» из ISO-строки сброса лимита; пустая строка — если даты нет.

    Разбор живёт здесь, а не в шаблоне: в разметку приходит готовая строка, и
    датами она не занимается. Пустое значение (ключа `reset_at` в ответе бота
    может не быть вовсе — это норма) и неразобранное дают одно и то же — пустую
    строку: тогда строка про дату не рисуется, а не показывает «None» или
    пустые скобки.
    """
    if not isinstance(value, str) or not value:
        return ""
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return f"{moment.day} {_MONTHS_GENITIVE[moment.month - 1]}"


def render_region(
    options: dict | None = None,
    *,
    request: dict | None = None,
    request_id: str = "",
    error: str | None = None,
    selected_profile_id: str = "",
) -> str:
    """Экран смены региона: выбор направления, подтверждение, статус заявки.

    `options` — ответ бота `reissue-options`; `request` — состояние заявки после
    опроса; `error` — готовый текст отказа. Три состояния разведены, как и на
    других экранах покупки: показать статус заявки и показать отказ одной
    страницей значило бы смешать «идёт» с «не вышло».
    """
    data = options or {}
    # `limits` приходит от бота внешним значением. Не словарь — значит лимитов
    # мы не прочитали: пустой словарь честнее падения на `get`.
    limits = data.get("limits")
    limits = limits if isinstance(limits, dict) else {}
    # Два шага: сперва ключ, потом страна. `selected_profile_id` приходит из
    # адреса, поэтому шаг переживает обновление страницы и «назад» браузера.
    keys = region_keys(data)
    selected = (
        next(
            (key for key in keys if str(key.get("id")) == str(selected_profile_id)),
            None,
        )
        if selected_profile_id
        else None
    )
    # Ошибку платформы показываем только если это текст, а не дамп утилиты.
    if request:
        request = {**request, "error": human_reissue_error(request.get("error"))}
    return _ENV.get_template("region.html").render(
        **_base_context(),
        keys=keys,
        selected=selected,
        countries=selectable_countries(data, selected) if selected else [],
        unavailable=unavailable_countries(data, selected) if selected else [],
        targets=data.get("targets") or [],
        limits=limits,
        reset_date=format_reset_date(limits.get("reset_at")),
        current_region=data.get("current_region"),
        request=request,
        request_id=request_id,
        error=error,
        pending_text=REGION_PENDING,
        done_text=REGION_DONE,
        failed_text=REGION_FAILED,
    )


# ---------------------------------------------------------------------------
# Публичный сайт utilio.cc: главная, тарифы, инструкции, вопросы, о сервисе.
#
# До 17.12.2026 корень `/` вёл на /subscriptions (и дальше на /login), то есть
# у сервиса не было публичной точки входа. Эти функции и шаблоны `site_*.html`
# дают сайту витрину; они не касаются данных аккаунта и не требуют сессии.
# ---------------------------------------------------------------------------

SITE_ORIGIN = "https://utilio.cc"
SITE_CSS_URL = "/static/site.css?v=20261224c"
SITE_FAVICON_URL = "/static/favicon.svg"
SITE_BOT_URL = "https://t.me/free1vpnbot"
SITE_SUPPORT_URL = "https://t.me/FreeVPNHelp_bot"
SITE_ANDROID_URL = "https://utilio.cc/app"

SITE_PAGES: dict[str, dict[str, str]] = {
    "home": {
        "path": "/",
        "title": "Utilio — VPN на 7 дней бесплатно, без карты",
        "description": "VPN в Telegram: 7 дней бесплатно, без карты. Серверы в США, Германии и Нидерландах. Оплата картой РФ или СБП, до трёх устройств, OpenVPN.",  # noqa: E501
        "priority": "1.0",
        "lastmod": "2026-12-28",
    },
    "tariffs": {
        "path": "/tariffs",
        "title": "Тарифы VPN — от 3,6 ₽ в день | Utilio",
        "description": "Тарифы Utilio VPN: 30 дней — 140 ₽, 90 — 400 ₽, 180 — 750 ₽, 360 — 1 300 ₽. Скидки за комплект устройств до 15%, оплата картой или СБП.",  # noqa: E501
        "priority": "0.9",
        "lastmod": "2026-12-17",
    },
    "howto": {
        "path": "/how-to",
        "title": "Как подключить VPN на iPhone, Android, Windows и macOS | Utilio",
        "description": "Пошаговая инструкция: как получить конфигурацию в Telegram и подключить VPN через OpenVPN Connect на iPhone, Android, Windows или macOS.",  # noqa: E501
        "priority": "0.8",
        "lastmod": "2026-12-28",
    },
    "faq": {
        "path": "/faq",
        "title": "Вопросы и ответы о VPN Utilio",
        "description": "Ответы на вопросы о тарифах, бесплатном периоде, оплате, устройствах и подключении VPN Utilio.",  # noqa: E501
        "priority": "0.7",
        "lastmod": "2026-12-17",
    },
    "about": {
        "path": "/about",
        "title": "О сервисе Utilio — VPN в Telegram",
        "description": "Utilio — независимый VPN-сервис: подключение через Telegram-бота и кабинет utilio.cc, три региона, OpenVPN, поддержка.",  # noqa: E501
        "priority": "0.6",
        "lastmod": "2026-12-17",
    },
    "iphone": {
        "path": "/vpn-dlya-iphone",
        "title": "VPN для iPhone и iPad: OpenVPN Connect, 7 дней | Utilio",
        "description": "VPN для iPhone и iPad: 7 дней бесплатно на одно устройство без карты. Конфигурация из Telegram-бота открывается в OpenVPN Connect.",  # noqa: E501
        "priority": "0.8",
        "lastmod": "2026-12-28",
    },
    "android": {
        "path": "/vpn-dlya-android",
        "title": "VPN для Android: приложение или OpenVPN Connect | Utilio",
        "description": "VPN для Android: своё приложение с APK со страницы /app или OpenVPN Connect из Google Play. 7 дней бесплатно, без карты, тарифы от 140 ₽.",  # noqa: E501
        "priority": "0.8",
        "lastmod": "2026-12-28",
    },
    "windows": {
        "path": "/vpn-dlya-windows",
        "title": "VPN для Windows 10 и 11: OpenVPN Connect, 7 дней | Utilio",
        "description": "VPN для Windows 10 и 11: установите OpenVPN Connect, импортируйте .ovpn из Telegram-бота. Первые 7 дней бесплатно, карта не нужна.",  # noqa: E501
        "priority": "0.8",
        "lastmod": "2026-12-28",
    },
    "macos": {
        "path": "/vpn-dlya-macos",
        "title": "VPN для macOS: Tunnelblick и OpenVPN Connect | Utilio",
        "description": "VPN для Mac: Tunnelblick или OpenVPN Connect и конфигурация из Telegram-бота. 7 дней бесплатно на одно устройство, без карты.",  # noqa: E501
        "priority": "0.7",
        "lastmod": "2026-12-28",
    },
    "telegram": {
        "path": "/vpn-v-telegram",
        "title": "VPN в Telegram: бот @free1vpnbot, 7 дней бесплатно | Utilio",
        "description": "VPN в Telegram через @free1vpnbot: конфигурация .ovpn в чате, 7 дней бесплатно без карты, регионы США, Германия и Нидерланды, тарифы от 140 ₽.",  # noqa: E501
        "priority": "0.8",
        "lastmod": "2026-12-28",
    },
    "no_card": {
        "path": "/vpn-bez-karty",
        "title": "VPN без карты: 7 дней бесплатно, без списаний | Utilio",
        "description": "VPN без карты: 7 дней бесплатно на одно устройство. По окончании доступа списаний нет, тарифы от 140 ₽ — оплата картой РФ или СБП.",  # noqa: E501
        "priority": "0.8",
        "lastmod": "2026-12-28",
    },
}

# Ответы — только проверяемые факты из продукта и условий. Никаких обещаний
# скорости, «тысяч пользователей» и формулировок про обход блокировок.
SITE_FAQ: list[dict[str, str]] = [
    {
        "q": "Что входит в бесплатный период?",
        "a": "7 дней и одно устройство. Банковская карта не нужна. Когда период закончится, доступ просто остановится — автоматических списаний нет.",  # noqa: E501
    },
    {
        "q": "Нужна ли карта, чтобы начать?",
        "a": "Нет. Карта понадобится только для покупки платного тарифа.",
    },
    {
        "q": "Как оплатить подписку?",
        "a": "Банковской картой РФ или через СБП на странице ЮKassa. Автопродления нет: каждый следующий период вы продлеваете сами.",  # noqa: E501
    },
    {
        "q": "Сколько стоит?",
        "a": "30 дней — 140 ₽, 90 дней — 400 ₽, 180 дней — 750 ₽, 360 дней — 1 300 ₽ за одно устройство. На 360 дней это 3,61 ₽ в день.",  # noqa: E501
    },
    {
        "q": "Сколько устройств можно подключить?",
        "a": "Один тариф — на одно устройство; в одном аккаунте можно взять до трёх. Комплект из двух устройств — скидка 10%, из трёх — 15%.",  # noqa: E501
    },
    {
        "q": "Какие устройства поддерживаются?",
        "a": "iPhone и iPad, Android, Windows, macOS. На Android есть наше приложение; на остальных устройствах — OpenVPN Connect (на macOS также Tunnelblick).",  # noqa: E501
    },
    {
        "q": "Какие регионы доступны?",
        "a": "Сейчас — США, Германия и Нидерланды. Сервер выбирается при покупке в боте; сменить регион можно в кабинете.",  # noqa: E501
    },
    {
        "q": "Что делать, если не подключается?",
        "a": "Посмотрите инструкцию на странице «Как подключить». Если не помогло — напишите в @FreeVPNHelp_bot и приложите скриншот ошибки: поможем разобраться.",  # noqa: E501
    },
    {
        "q": "Можно ли вернуть деньги?",
        "a": "Если сервис не работает по нашей вине и мы не смогли решить проблему, напишите в поддержку — вернём деньги за неиспользованный период. Условия — на странице «Условия».",  # noqa: E501
    },
    {
        "q": "Нужно ли регистрироваться на сайте?",
        "a": "Начать можно прямо в Telegram-боте @free1vpnbot. Кабинет на utilio.cc — необязательный второй вход: туда можно войти по почте или через Telegram.",  # noqa: E501
    },
    {"q": "Есть ли автопродление?", "a": "Нет. Вы сами решаете, когда продлить подписку."},
    {
        "q": "Как работает реферальная программа?",
        "a": "Пригласите друга по своей ссылке из бота: он получит −10% на первый платёж, вы — 100 ₽ на бонусный счёт после его оплаты. Бонусами можно оплачивать подписку; вывести их деньгами нельзя.",  # noqa: E501
    },
    {
        "q": "Можно ли пользоваться VPN без Telegram?",
        "a": "Да. Войти в кабинет utilio.cc и управлять подпиской можно по почте или через Telegram. Начать удобнее в боте @free1vpnbot.",  # noqa: E501
    },
    {
        "q": "Где посмотреть мои подписки и конфигурации?",
        "a": "В кабинете utilio.cc: /subscriptions. Вход — по почте или через Telegram.",
    },
    {
        "q": "Откуда взять конфигурацию?",
        "a": "После выбора сервера бот присылает файл .ovpn и короткую инструкцию. В кабинете конфигурацию можно скачать повторно.",  # noqa: E501
    },
]

# На главной — шесть самых частых вопросов; на тарифах — про оплату и цену.
SITE_HOME_FAQ = [SITE_FAQ[i] for i in (0, 1, 3, 5, 8, 10)]
SITE_TARIFF_FAQ = [SITE_FAQ[i] for i in (0, 2, 3, 4, 8, 10)]

# FAQ посадочных страниц про устройства и Telegram. Заполняется после ревью
# текстов; до тех пор страница получает пустой блок (вопросов не видно).
SITE_LANDING_FAQ: dict[str, list[dict[str, str]]] = {
    "iphone": [
        {
            "q": "Какое приложение нужно для VPN на iPhone?",
            "a": "OpenVPN Connect из App Store: своего приложения для iOS у Utilio нет. Конфигурацию .ovpn бот пришлёт в Telegram вместе с короткой инструкцией.",  # noqa: E501
        },
        {
            "q": "Можно ли поставить VPN на iPhone бесплатно?",
            "a": "Да: активируйте 7 дней бесплатно в боте @free1vpnbot, карта для этого не нужна. Конфигурацию откройте в OpenVPN Connect из App Store.",  # noqa: E501
        },
        {
            "q": "Как импортировать профиль в OpenVPN Connect?",
            "a": "Нажмите «⚡ Открыть в OpenVPN Connect» под сообщением бота — клиент скачает файл и предложит его импортировать. Если кнопка не сработала, сохраните .ovpn в «Файлы» и добавьте его через «+» и «File / Файл».",  # noqa: E501
        },
        {
            "q": "Подходит ли инструкция для iPad?",
            "a": "Да, порядок для iPad такой же: OpenVPN Connect из App Store и файл .ovpn из бота.",  # noqa: E501
        },
        {
            "q": "Сколько стоит VPN для iPhone после пробного периода?",
            "a": "За одно устройство: 30 дней — 140 ₽, 90 дней — 400 ₽, 180 дней — 750 ₽, 360 дней — 1 300 ₽. Автопродления нет, каждый период продлевается вручную.",  # noqa: E501
        },
        {
            "q": "Что делать, если профиль не появляется в OpenVPN Connect?",
            "a": "Проверьте, что файл сохранён с расширением .ovpn, и повторите импорт через «+» и «File / Файл». Если не помогло, напишите в @FreeVPNHelp_bot и приложите скриншот экрана.",  # noqa: E501
        },
    ],
    "android": [
        {
            "q": "Как скачать VPN для Android?",
            "a": "Наше приложение в виде APK лежит на странице utilio.cc/app. Второй вариант — OpenVPN Connect из Google Play и файл .ovpn из Telegram-бота.",  # noqa: E501
        },
        {
            "q": "Можно ли скачать VPN для андроид бесплатно?",
            "a": "Да, приложение доступно на utilio.cc/app, а первые 7 дней в сервисе бесплатны и не требуют карты.",  # noqa: E501
        },
        {
            "q": "Какие версии Android поддерживаются?",
            "a": "Наше приложение работает на Android 8.0 и новее.",
        },
        {
            "q": "Как войти в приложение Utilio на Android?",
            "a": "Войдите тем же Telegram-аккаунтом, что и подписка. Если приложение покажет код, введите его в чате с ботом.",  # noqa: E501
        },
        {
            "q": "Можно ли подключиться без нашего приложения?",
            "a": "Да: установите OpenVPN Connect из Google Play, импортируйте файл .ovpn из бота и включите соединение.",  # noqa: E501
        },
        {
            "q": "Сколько устройств можно подключить по одному тарифу?",
            "a": "Один тариф рассчитан на одно устройство. В одном аккаунте можно взять до трёх устройств: комплект из двух — со скидкой 10%, из трёх — 15%.",  # noqa: E501
        },
    ],
    "windows": [
        {
            "q": "Какой клиент нужен для VPN на Windows 10 и 11?",
            "a": "OpenVPN Connect для Windows с официального сайта openvpn.net. Конфигурацию .ovpn бот пришлёт в Telegram.",  # noqa: E501
        },
        {
            "q": "Как установить OpenVPN для Windows?",
            "a": "Скачайте OpenVPN Connect с openvpn.net и запустите установку. Затем импортируйте файл .ovpn из бота: Import Profile / File → Add → Connect.",  # noqa: E501
        },
        {
            "q": "Есть ли GIF-инструкция для Windows?",
            "a": "Да, короткая GIF-инструкция опубликована на сайте: utilio.cc/media/openvpn-windows-real-steps-16x9.gif.",  # noqa: E501
        },
        {
            "q": "Нужна ли карта для бесплатного периода на Windows?",
            "a": "Нет. Пробный период на 7 дней действует на одно устройство, карта понадобится только для платного тарифа.",  # noqa: E501
        },
        {
            "q": "Что делать, если OpenVPN Connect не подключается?",
            "a": "Проверьте, что срок подписки ещё действует, — его видно в кабинете utilio.cc. Если это не помогло, напишите в @FreeVPNHelp_bot и приложите скриншот ошибки.",  # noqa: E501
        },
        {
            "q": "Сколько стоит VPN для Windows?",
            "a": "Первые 7 дней бесплатны, карта для них не нужна. Дальше за одно устройство: 30 дней — 140 ₽, 90 дней — 400 ₽, 180 дней — 750 ₽, 360 дней — 1 300 ₽.",  # noqa: E501
        },
    ],
    "macos": [
        {
            "q": "Что выбрать для Mac: Tunnelblick или OpenVPN Connect?",
            "a": "Подойдёт любой из двух клиентов. Оба открывают один и тот же файл .ovpn из Telegram-бота.",  # noqa: E501
        },
        {
            "q": "Где скачать Tunnelblick?",
            "a": "На официальном сайте tunnelblick.net. После установки дважды кликните по файлу .ovpn — Tunnelblick импортирует конфигурацию.",  # noqa: E501
        },
        {
            "q": "Почему Tunnelblick просит пароль администратора?",
            "a": "При импорте конфигурации Tunnelblick может запросить пароль администратора — введите его, чтобы завершить установку.",  # noqa: E501
        },
        {
            "q": "Как настроить VPN для мак?",
            "a": "Установите Tunnelblick с tunnelblick.net или OpenVPN Connect, затем откройте файл .ovpn из Telegram-бота. Порядок одинаков для MacBook и iMac.",  # noqa: E501
        },
        {
            "q": "Есть ли отдельное приложение Utilio для macOS?",
            "a": "Нет, на Mac используется Tunnelblick или OpenVPN Connect. Своё приложение у Utilio есть только для Android.",  # noqa: E501
        },
        {
            "q": "Сколько стоит VPN для Mac?",
            "a": "Первые 7 дней бесплатны на одно устройство и без карты. Тарифы: 30 дней — 140 ₽, 90 — 400 ₽, 180 — 750 ₽, 360 — 1 300 ₽.",  # noqa: E501
        },
    ],
    "telegram": [
        {
            "q": "Как найти бота Utilio в Telegram?",
            "a": "Бот называется @free1vpnbot; ссылка на него есть на сайте utilio.cc. Это основной вход в сервис.",  # noqa: E501
        },
        {
            "q": "Что бот присылает в чат?",
            "a": "После выбора сервера бот присылает файл .ovpn, короткую инструкцию и кнопку «⚡ Открыть в OpenVPN Connect». В кабинете конфигурацию можно скачать повторно.",  # noqa: E501
        },
        {
            "q": "Обязательно ли заводить кабинет на utilio.cc?",
            "a": "Нет, для старта достаточно бота. Кабинет на utilio.cc — необязательный второй вход по почте или через Telegram: там подписки, смена региона и повторное скачивание конфигурации.",  # noqa: E501
        },
        {
            "q": "Как работает VPN через Telegram?",
            "a": "Откройте бота @free1vpnbot, нажмите «7 дней бесплатно» и выберите сервер. Бот пришлёт конфигурацию .ovpn, которую нужно открыть в OpenVPN-клиенте.",  # noqa: E501
        },
        {
            "q": "Какие тарифы доступны в боте?",
            "a": "За одно устройство: 30 дней — 140 ₽, 90 дней — 400 ₽, 180 дней — 750 ₽, 360 дней — 1 300 ₽. Комплект из двух устройств даёт −10%, из трёх — −15%.",  # noqa: E501
        },
        {
            "q": "Где настроить маршруты VPN?",
            "a": "Маршруты определяют, какие адреса идут через VPN, а какие открываются напрямую. Редактор работает в Telegram Mini App @ConfigurateYourOVPN_bot, войти в него можно из кабинета.",  # noqa: E501
        },
    ],
    "no_card": [
        {
            "q": "Нужна ли карта для бесплатного VPN?",
            "a": "Нет. Пробный период — 7 дней на одно устройство — активируется без банковской карты.",  # noqa: E501
        },
        {
            "q": "Что произойдёт через 7 дней?",
            "a": "Доступ просто остановится. Автоматических списаний нет, отменять ничего не нужно.",  # noqa: E501
        },
        {
            "q": "Как продолжить после пробного периода?",
            "a": "Оформить платный тариф вручную в боте или в кабинете. Оплата проходит на странице ЮKassa картой РФ или через СБП.",  # noqa: E501
        },
        {
            "q": "Сколько стоит платный период?",
            "a": "За одно устройство: 30 дней — 140 ₽, 90 дней — 400 ₽, 180 дней — 750 ₽, 360 дней — 1 300 ₽. Комплекты: два устройства — −10%, три — −15%.",  # noqa: E501
        },
        {
            "q": "Можно ли получить возврат, если VPN не работает?",
            "a": "Да, если сервис не работает по нашей вине и мы не смогли решить проблему. Напишите в @FreeVPNHelp_bot — вернём деньги за неиспользованный период.",  # noqa: E501
        },
        {
            "q": "Есть ли пробный период на несколько устройств?",
            "a": "Нет, 7 бесплатных дней действуют на одно устройство. Дополнительные устройства подключаются в рамках платного комплекта со скидкой.",  # noqa: E501
        },
    ],
}


def _site_tariffs() -> list[dict[str, object]]:
    """Карточки тарифов из единственного источника цен (`pricing.PRICES`)."""
    month_price = pricing.PRICES[30]
    rows: list[dict[str, object]] = []
    for days in sorted(pricing.PRICES):
        price = pricing.PRICES[days]
        save = month_price * (days // 30) - price if days > 30 else 0
        rows.append(
            {
                "days": days,
                "price": price,
                "per_day": f"{price / days:.2f}".replace(".", ","),
                "save": save,
                "badge": "Выгоднее всего" if days == 360 else "",
                "featured": days == 360,
            }
        )
    return rows


def _site_bundles() -> list[dict[str, object]]:
    """Пример на тарифе 30 дней: 1/2/3 устройства и скидка за комплект."""
    rows: list[dict[str, object]] = []
    for devices in (1, 2, 3):
        quote = pricing.calculate_price(30, devices)
        discount = 0
        if devices == 2:
            discount = pricing.BUNDLE_2_DEVICES_DISCOUNT_PERCENT
        elif devices == 3:
            discount = pricing.BUNDLE_3_DEVICES_DISCOUNT_PERCENT
        rows.append(
            {
                "devices": devices,
                "discount": discount,
                "price": quote.final_price,
                "per_device": f"{quote.final_price / devices:.0f}",
            }
        )
    return rows


def _site_jsonld(
    page: str, origin: str, tariffs: list[dict[str, object]], faq: list[dict[str, str]]
) -> str:
    """JSON-LD: организация, продукт с офферами, FAQ и хлебные крошки."""
    org_id = f"{origin}/#organization"
    org = {
        "@type": "Organization",
        "@id": org_id,
        "name": "Utilio",
        "url": f"{origin}/",
        "logo": f"{origin}{SITE_FAVICON_URL}",
        "sameAs": [SITE_BOT_URL],
    }
    graph: list[dict[str, object]] = [org]
    if page == "home":
        graph.append(
            {
                "@type": "WebSite",
                "@id": f"{origin}/#website",
                "url": f"{origin}/",
                "name": "Utilio",
                "inLanguage": "ru-RU",
                "publisher": {"@id": org_id},
            }
        )
    if page in ("home", "tariffs"):
        graph.append(
            {
                "@type": "Product",
                "name": "Utilio VPN",
                "description": "VPN-сервис: 7 дней бесплатно, серверы в США, Германии и Нидерландах, OpenVPN, оплата картой РФ или СБП.",  # noqa: E501
                "brand": {"@type": "Brand", "name": "Utilio"},
                "offers": [
                    {
                        "@type": "Offer",
                        "name": f"{t['days']} дней",
                        "price": str(t["price"]),
                        "priceCurrency": "RUB",
                        "url": f"{origin}/tariffs",
                        "availability": "https://schema.org/InStock",
                    }
                    for t in tariffs
                ],
            }
        )
    if faq:
        graph.append(
            {
                "@type": "FAQPage",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": item["q"],
                        "acceptedAnswer": {"@type": "Answer", "text": item["a"]},
                    }
                    for item in faq
                ],
            }
        )
    if page == "howto":
        graph.append(
            {
                "@type": "HowTo",
                "name": "Как подключить VPN Utilio",
                "step": [
                    {
                        "@type": "HowToStep",
                        "name": "Откройте бота",
                        "text": "Найдите @free1vpnbot в Telegram и выберите «7 дней бесплатно».",
                    },
                    {
                        "@type": "HowToStep",
                        "name": "Выберите сервер",
                        "text": "США, Германия или Нидерланды.",
                    },
                    {
                        "@type": "HowToStep",
                        "name": "Получите конфигурацию",
                        "text": "Бот пришлёт файл .ovpn и инструкцию.",
                    },
                    {
                        "@type": "HowToStep",
                        "name": "Подключитесь",
                        "text": "Откройте файл в OpenVPN Connect и включите соединение.",
                    },
                ],
            }
        )
    if page != "home":
        meta = SITE_PAGES[page]
        graph.append(
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Главная", "item": f"{origin}/"},
                    {
                        "@type": "ListItem",
                        "position": 2,
                        "name": meta["title"].split(" — ")[0],
                        "item": f"{origin}{meta['path']}",
                    },
                ],
            }
        )
    data = {"@context": "https://schema.org", "@graph": graph}
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def render_site(page: str, public_base: str = "") -> str:
    """Отрендерить публичную страницу сайта (без сессии и данных аккаунта)."""
    if page not in SITE_PAGES:
        raise KeyError(page)
    meta = SITE_PAGES[page]
    origin = (public_base or SITE_ORIGIN).rstrip("/")
    tariffs = _site_tariffs()
    faq = _site_faq(page)
    template = _ENV.get_template(f"site_{page}.html")
    return template.render(
        **_base_context(),
        page=page,
        title=meta["title"],
        description=meta["description"],
        canonical=origin + meta["path"],
        site_css_url=SITE_CSS_URL,
        favicon_url=SITE_FAVICON_URL,
        bot_url=f"{SITE_BOT_URL}?start=utm_site_{page}",
        support_url=SITE_SUPPORT_URL,
        android_url=SITE_ANDROID_URL,
        tariffs=tariffs,
        bundles=_site_bundles(),
        faq_items=faq,
        jsonld_page=_site_jsonld(page, origin, tariffs, faq),
    )


def _site_faq(page: str) -> list[dict[str, str]]:
    """Вопросы-ответы для JSON-LD и блока FAQ конкретной публичной страницы."""
    if page == "home":
        return SITE_HOME_FAQ
    if page == "tariffs":
        return SITE_TARIFF_FAQ
    if page == "faq":
        return SITE_FAQ
    return SITE_LANDING_FAQ.get(page, [])


# ---------------------------------------------------------------------------
# Быстрое подключение: /connect и одноразовый мост /i/<token>.
#
# Ключевая идея: OpenVPN Connect (3.3.6+) понимает ссылку
#   openvpn://import-profile/<https-URL>
# и сам скачивает/импортирует .ovpn. Наш /connect генерирует короткоживущий
# подписанный URL /i/<token>/config; /i/<token> — HTML-мост для QR и телефона.
# ---------------------------------------------------------------------------

CONNECT_IMPORT_TTL_MINUTES = 30


def _connect_item(view: SubscriptionView, token: str) -> dict[str, object]:
    """Поля одной активной подписки для экрана подключения."""
    import_url = f"{SITE_ORIGIN}/i/{token}/config"
    return {
        "id": view.id,
        "name": view.name,
        "end_date": _end_date_text(view),
        "days_left": _pluralize_days(view.days_left) if view.days_left is not None else None,
        "download_url": f"{CONFIG_DOWNLOAD_BASE}/{view.id}/config",
        "import_uri": f"openvpn://import-profile/{import_url}",
        "bridge_url": f"{SITE_ORIGIN}/i/{token}",
    }


def render_connect(
    views: list[SubscriptionView],
    *,
    tokens: dict[str, str] | None = None,
    error: str | None = None,
    can_open_app: bool = False,
    selected_profile_id: str = "",
) -> str:
    """Экран «Подключить VPN»: активный профиль, устройство, 3 шага.

    `tokens` — подписанные короткоживущие токены из app.py; без токена
    подписка остаётся видимой, но кнопка импорта не рисуется (ссылка не
    должна угадываться). QR кодирует HTTPS-мост, а не openvpn://: штатная
    камера телефона открывает HTTPS уверенно, а мост уже ведёт в клиент.
    """
    tokens = tokens or {}
    active = [view for view in sort_views(views) if view.is_usable]
    items = [_connect_item(view, tokens[view.id]) for view in active if view.id in tokens]
    name_counts: dict[str, int] = {}
    for item in items:
        name = str(item["name"])
        name_counts[name] = name_counts.get(name, 0) + 1
    for item in items:
        name = str(item["name"])
        item["label"] = f"{item['id']} · {name}" if name_counts[name] > 1 else name
    primary = next(
        (item for item in items if str(item["id"]) == str(selected_profile_id)),
        items[0] if items else None,
    )
    qr_svg = ""
    if primary is not None:
        import segno

        qr = segno.make(str(primary["bridge_url"]), error="m")
        qr_svg = qr.svg_inline(scale=4, border=2, dark="#E8ECF2", light="#0A0C10")
    template = _ENV.get_template("connect.html")
    return template.render(
        **_base_context(),
        primary=primary,
        active_items=items,
        qr_svg=qr_svg,
        error=error,
        can_open_app=can_open_app,
        support_url=SITE_SUPPORT_URL,
        android_url=SITE_ANDROID_URL,
        app_store_url="https://apps.apple.com/ru/app/openvpn-connect/id590379981",
        play_url="https://play.google.com/store/apps/details?id=net.openvpn.openvpn",
        openvpn_client_url="https://openvpn.net/client/",
        tunnelblick_url="https://tunnelblick.net/downloads.html",
        windows_gif_url="https://utilio.cc/media/openvpn-windows-real-steps-16x9.gif",
    )


def render_import_bridge(
    *,
    name: str,
    import_uri: str,
    download_url: str,
    expires_text: str,
) -> str:
    """HTML-мост /i/<token>: кнопка openvpn:// + ручной импорт."""
    return _ENV.get_template("connect_bridge.html").render(
        **_base_context(),
        name=name,
        import_uri=import_uri,
        download_url=download_url,
        expires_text=expires_text,
        app_store_url="https://apps.apple.com/ru/app/openvpn-connect/id590379981",
        play_url="https://play.google.com/store/apps/details?id=net.openvpn.openvpn",
        openvpn_client_url="https://openvpn.net/client/",
        support_url=SITE_SUPPORT_URL,
    )


def render_connect_error(message: str) -> str:
    """Экран истёкшей/неверной ссылки импорта (410)."""
    return _ENV.get_template("connect_error.html").render(
        **_base_context(),
        message=message,
    )
