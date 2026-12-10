"""Правила экрана смены региона: сперва ключ, потом страна.

Зачем отдельный модуль. Экран, бот и приложение должны называть страну ключа
одинаково, а правило одно: страна берётся из имени профиля. Поле `users.region`
для этого не годится — оно расходится с именем файла (161 строка из 1492 на
2026-10-13), а имя совпадает с кластером, к которому профиль действительно
привязан. Здесь только чистые функции: ни бота, ни шаблонов, ни сети.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "REGION_NAMES",
    "human_reissue_error",
    "region_code_from_filename",
    "region_keys",
    "region_title",
    "selectable_countries",
    "unavailable_countries",
]

_FILENAME_REGION = re.compile(r"([A-Za-z]+)[0-9]*client[0-9]+$", re.IGNORECASE)

# Названия стран для ключа, страна которого сейчас не предлагается как цель.
# Список целей от бота содержит только доступные направления, поэтому ключ в
# выключенном или снятом регионе остался бы без названия — «AU» вместо
# «Австрия». Те же названия, что у бота: человек видит одну страну одинаково.
REGION_NAMES = {
    "nl": "Нидерланды",
    "au": "Австрия",
    "ge": "Германия",
    "lv": "Латвия",
    "usa": "США",
    "fn": "Финляндия",
    "sw": "Швеция",
}


def region_code_from_filename(filename: str) -> str | None:
    """Код страны из имени профиля: `AUclient27.ovpn` -> `au`, `NL1client1` -> `nl`.

    Правило то же, что у платформы и бота: буквы перед `client`, цифры после букв
    отбрасываются. Неразобранное имя (прокси-маркер, служебная строка) — `None`,
    а не выдуманная страна.
    """
    base = (filename or "").strip().split(".", 1)[0].strip()
    if not base:
        return None
    match = _FILENAME_REGION.match(base)
    return match.group(1).lower() if match else None


def region_title(targets: list[dict[str, Any]], region: str | None) -> str | None:
    """Название страны по коду — из тех же целей, что прислал бот."""
    if not region:
        return None
    for target in targets:
        if str(target.get("region") or "").lower() == region:
            return str(target.get("title") or region.upper())
    return REGION_NAMES.get(region, region.upper())


def region_keys(options: dict[str, Any]) -> list[dict[str, Any]]:
    """Ключи, которые человек видит на первом шаге.

    Порядок ответа не пересортировывается: бот отдаёт действующий профиль первым,
    и это единственный признак «активного» ключа в контракте.
    """
    profiles = options.get("profiles") or []
    if not profiles and (options.get("profile") or {}).get("filename"):
        profiles = [options["profile"]]
    targets = list(options.get("targets") or [])
    keys: list[dict[str, Any]] = []
    for item in profiles:
        filename = str(item.get("filename") or "")
        if not filename:
            continue
        region = str(item.get("region") or "").lower() or region_code_from_filename(filename)
        keys.append(
            {
                "id": item.get("id"),
                "filename": filename,
                "region": region,
                "title": region_title(targets, region),
                "expiration_date": item.get("expiration_date"),
            }
        )
    return keys


def human_reissue_error(text: str | None) -> str:
    """Текст ошибки платформы, пригодный для экрана.

    Платформа отдаёт в поле error то, что оказалось в stderr утилиты: при сбое
    выпуска это прогресс openssl ("......+.+......") — набор точек и плюсов.
    Показывать такое человеку значит сообщать «не удалось» на языке, которого он
    не знает. Пустая строка означает «причина не для человека»: экран скажет
    «перевыпуск не удался» и предложит другое направление, а детали останутся в
    логах платформы.
    """
    value = str(text or "").strip()
    if not value:
        return ""
    if sum(1 for ch in value if ch.isalpha()) < 3:
        return ""
    return value[:300]


def _own_region(options: dict[str, Any], key: dict[str, Any]) -> str | None:
    """Страна выбранного ключа.

    Только из имени ключа. Подставлять сюда страну активного профиля значило бы
    прятать направления из-за того, что имя не разобралось: выбранный ключ может
    быть не тем, что действует сейчас.
    """
    region = key.get("region")
    return str(region) if region else None


def selectable_countries(options: dict[str, Any], key: dict[str, Any]) -> list[dict[str, Any]]:
    """Куда можно переехать из этого ключа.

    Своя страна исключена: платформа отвечает на неё `target_is_current`, и
    предлагать её значит обещать действие, которого не будет.
    """
    own = _own_region(options, key)

    def fits(target: dict[str, Any]) -> bool:
        if not target.get("available"):
            return False
        return own is None or str(target.get("region") or "").lower() != own

    return [target for target in options.get("targets") or [] if fits(target)]


def unavailable_countries(options: dict[str, Any], key: dict[str, Any]) -> list[dict[str, Any]]:
    """Страны, которые сейчас нельзя выбрать: называются, но не кнопками."""
    own = _own_region(options, key)
    return [
        target
        for target in options.get("targets") or []
        if not target.get("available")
        and (own is None or str(target.get("region") or "").lower() != own)
    ]
