"""Серверные помощники редактора маршрутов utilio.cc (без БД и диска).

Правка маршрутов — это только новый .ovpn в ответе: Control API не хранит
изменённые route-строки. Готовые файлы живут в памяти процесса короткое время,
чтобы человек мог скачать их по кнопке с экрана результата.
"""
from __future__ import annotations

import io
import re
import secrets
import threading
import zipfile
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class EditedFile:
    filename: str
    content: str


@dataclass(frozen=True)
class EditedBatch:
    account_id: int
    created_at: datetime
    files: tuple[EditedFile, ...]


def parse_target_text(raw: str) -> list[str]:
    """Разобрать textarea: домены, URL, IP и CIDR через пробел/запятую/строки."""
    text = (raw or "").replace(",", "\n").replace(";", "\n")
    seen: set[str] = set()
    result: list[str] = []
    for line in text.splitlines():
        for token in line.split():
            value = token.strip().strip('"').strip("'")
            if not value:
                continue
            key = value.lower()
            if key in seen:
                continue
            seen.add(key)
            result.append(value)
    if len(result) > 100:
        raise ValueError("Слишком много целей за один раз — максимум 100.")
    if any(len(v) > 253 for v in result):
        raise ValueError("Слишком длинная цель — проверьте адрес или домен.")
    return result


def safe_filename(value: str) -> str:
    name = _SAFE_NAME_RE.sub("_", (value or "").strip()).strip("._")
    if not name:
        name = "config.ovpn"
    if not name.lower().endswith(".ovpn"):
        name += ".ovpn"
    return name[:180]


def build_archive(batch: EditedBatch) -> bytes:
    """Все изменённые файлы одним ZIP; имена внутри уникальны."""
    buf = io.BytesIO()
    used: dict[str, int] = {}
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in batch.files:
            name = safe_filename(item.filename)
            count = used.get(name.lower(), 0) + 1
            used[name.lower()] = count
            if count > 1:
                stem = name[:-5] if name.lower().endswith(".ovpn") else name
                name = f"{stem}-{count}.ovpn"
            archive.writestr(name, item.content.encode("utf-8"))
    return buf.getvalue()


class RouteExportStore:
    """Короткоживущие готовые файлы маршрутов в памяти, с привязкой к аккаунту."""

    def __init__(
        self,
        *,
        ttl_seconds: int = 900,
        max_batches: int = 20,
        max_bytes: int = 16 * 1024 * 1024,
        clock=datetime.now,
    ) -> None:
        self._ttl = timedelta(seconds=ttl_seconds)
        self._max_batches = max_batches
        self._max_bytes = max_bytes
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, EditedBatch] = {}
        self._order: list[str] = []

    def _now(self) -> datetime:
        now = self._clock(UTC)
        return now if now.tzinfo else now.replace(tzinfo=UTC)

    def _total_bytes(self) -> int:
        return sum(
            len(f.content.encode("utf-8"))
            for batch in self._items.values()
            for f in batch.files
        )

    def _prune(self, now: datetime) -> None:
        expired = [
            token for token in self._order
            if now - self._items[token].created_at > self._ttl
        ]
        for token in expired:
            self._items.pop(token, None)
            with suppress(ValueError):
                self._order.remove(token)

    def put(self, account_id: int, files: list[EditedFile]) -> str:
        if not files:
            raise ValueError("нет файлов для выдачи")
        clean = [EditedFile(safe_filename(f.filename), f.content) for f in files]
        size = sum(len(f.content.encode("utf-8")) for f in clean)
        if size > self._max_bytes:
            raise ValueError("файлы слишком большие для выдачи")
        now = self._now()
        with self._lock:
            self._prune(now)
            while self._order and (
                len(self._order) >= self._max_batches
                or self._total_bytes() + size > self._max_bytes
            ):
                old = self._order.pop(0)
                self._items.pop(old, None)
            token = secrets.token_urlsafe(24)
            self._items[token] = EditedBatch(account_id, now, tuple(clean))
            self._order.append(token)
            return token

    def get(self, token: str, account_id: int) -> EditedBatch | None:
        now = self._now()
        with self._lock:
            self._prune(now)
            batch = self._items.get(token or "")
            if batch is None or batch.account_id != int(account_id):
                return None
            return batch
