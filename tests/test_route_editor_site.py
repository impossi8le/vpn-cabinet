"""Нативный редактор маршрутов utilio.cc: применение, все профили и скачивание."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from cabinet.app import COOKIE_NAME, build_app
from cabinet.bot_client import BotError, BotUnreachable
from tests.fakes import FakeApi

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _setup(count: int = 2, *, apply_result=None, inspect_error=None):
    api = FakeApi()
    account = api.create_account(chat_id=55501, mail="user@example.com", mail_verified_at=NOW)
    subs = []
    for i in range(count):
        config = api.add_config(account.id, body=f"# config {i}\n")
        subs.append(
            api.add_subscription(
                account.id,
                name=f"Профиль {i + 1}",
                status="active",
                expires_at=NOW + timedelta(days=30),
                config_id=config.id,
            )
        )
    inspected = []
    applied = []

    def routes_inspect(account_id: int, config_id: str):
        inspected.append((account_id, config_id))
        if inspect_error is not None:
            raise inspect_error
        return [
            {
                "cidr": "10.0.0.0/8",
                "source": "vk.com",
                "network": "10.0.0.0",
                "netmask": "255.0.0.0",
            },
            {
                "cidr": "10.1.0.0/16",
                "source": "ozon.ru",
                "network": "10.1.0.0",
                "netmask": "255.255.0.0",
            },
        ]

    def routes_apply(account_id: int, config_ids, *, presets=None, add=None, remove=None):
        applied.append(
            {
                "account_id": account_id,
                "config_ids": list(config_ids),
                "presets": list(presets or []),
                "add": list(add or []),
                "remove": list(remove or []),
            }
        )
        if apply_result is not None:
            return apply_result
        return [
            {
                "config_id": cid,
                "filename": f"{cid}.ovpn",
                "success": True,
                "changed": True,
                "ovpn_text": f"client\n# edited {cid}\n",
                "added": [{"cidr": "10.0.0.0/8", "source": "vk.com"}, {"cidr": "10.1.0.0/16"}],
                "removed": [{"cidr": "10.2.0.0/16"}],
                "skipped": ["bad.example"],
                "message": "",
            }
            for cid in config_ids
        ]

    api.routes_inspect = routes_inspect
    api.routes_apply = routes_apply
    app = build_app(store=api, now=lambda: NOW)
    client = TestClient(app, raise_server_exceptions=False)
    client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(account.id).token)
    return api, app, client, account, subs, inspected, applied


def test_routes_overview_links_native_editor_and_explains_not_persisted():
    _api, _app, client, _acc, _subs, _ins, _applied = _setup()
    html = client.get("/routes").text
    assert 'href="/routes/edit?profile=1"' in html
    assert 'href="/routes/edit?profile=2"' in html
    assert "Настроить маршруты" in html
    assert 'href="/connect?profile=1"' in html
    assert 'href="/subscriptions/1/config"' in html
    assert "ConfigurateYourOVPN_bot" in html
    assert "Исходный профиль на сервере не перезаписывается" in html


def test_routes_edit_loads_selected_profile_and_shows_builder():
    _api, _app, client, account, _subs, inspected, _applied = _setup()
    resp = client.get("/routes/edit?profile=2")
    assert resp.status_code == 200
    html = resp.text
    assert inspected == [(account.id, "2")]
    assert "10.0.0.0/8" in html and "vk.com" in html
    assert "10.1.0.0/16" in html and "ozon.ru" in html
    assert 'name="add"' in html and 'name="remove"' in html
    assert 'name="presets" value="ru"' in html
    assert 'name="presets" value="banks"' in html
    assert "Применить ко всем профилям (2)" in html
    assert "Применить и скачать .ovpn" in html
    assert "Профиль 1" in html and "Профиль 2" in html


def test_routes_edit_guest_redirects_and_no_active_redirects_to_routes():
    _api, _app, _client, _acc, _subs, _ins, _ap = _setup()
    api2 = FakeApi()
    app2 = build_app(store=api2, now=lambda: NOW)
    guest = TestClient(app2, raise_server_exceptions=False)
    r = guest.get("/routes/edit", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"

    acc2 = api2.create_account(chat_id=777, mail="empty@example.com", mail_verified_at=NOW)
    guest.cookies.set(COOKIE_NAME, app2.state.sessions.sign_in(acc2.id).token)
    r2 = guest.get("/routes/edit", follow_redirects=False)
    assert r2.status_code == 303 and r2.headers["location"] == "/routes"


def test_routes_edit_shows_editor_error_but_keeps_form():
    _api, _app, client, _acc, _subs, _ins, _ap = _setup(
        inspect_error=BotError("editor_unavailable", "нет редактора")
    )
    resp = client.get("/routes/edit?profile=1")
    assert resp.status_code == 200
    assert "Редактор маршрутов временно недоступен" in resp.text
    assert 'name="add"' in resp.text


def test_routes_apply_current_scope_builds_file_and_allows_owner_download():
    _api, _app, client, account, _subs, _ins, applied = _setup()
    resp = client.post(
        "/routes/apply",
        data={
            "profile": "1",
            "scope": "current",
            "presets": ["ru"],
            "add": "vk.com, 8.8.8.8",
            "remove": ["10.0.0.0/8"],
            "remove_text": "ozon.ru",
        },
        headers={"Origin": "http://testserver"},
    )
    assert resp.status_code == 200
    assert applied == [
        {
            "account_id": account.id,
            "config_ids": ["1"],
            "presets": ["ru"],
            "add": ["vk.com", "8.8.8.8"],
            "remove": ["10.0.0.0/8", "ozon.ru"],
        }
    ]
    html = resp.text
    assert "Маршруты готовы" in html
    assert "Добавлено маршрутов: <b>2</b>" in html
    assert "удалено: <b>1</b>" in html
    assert "Исходный профиль на сервере не изменяется" in html
    assert "Скачать все файлы (ZIP" not in html
    links = re.findall(r'href="(/routes/download/[^"]+/0)"', html)
    assert len(links) == 1
    download = client.get(links[0])
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("application/octet-stream")
    assert 'filename="1.ovpn"' in download.headers["content-disposition"]
    assert download.text == "client\n# edited 1\n"
    assert download.headers["cache-control"] == "no-store"

    import_links = re.findall(
        r'href="openvpn://import-profile/(https://utilio\.cc/routes/import/[^"]+)"',
        html,
    )
    assert len(import_links) == 1
    assert "Импортировать в OpenVPN Connect" in html
    import_path = urlsplit(import_links[0]).path

    # OpenVPN Connect скачивает файл без cookie сессии: ссылка подписана.
    guest = TestClient(_app, raise_server_exceptions=False)
    imported = guest.get(import_path)
    assert imported.status_code == 200
    assert imported.text == "client\n# edited 1\n"
    assert imported.headers["content-type"].startswith("application/x-openvpn-profile")
    assert 'filename="1.ovpn"' in imported.headers["content-disposition"]
    assert imported.headers["cache-control"] == "no-store"
    assert "noindex" in imported.headers.get("x-robots-tag", "")

    # Подделанная подпись не открывает даже существующий файл.
    parts = import_path.split("/")
    parts[3] = parts[3][:-1] + ("A" if parts[3][-1] != "A" else "B")
    assert guest.get("/".join(parts)).status_code == 410


def test_routes_apply_all_profiles_builds_zip():
    _api, _app, client, account, _subs, _ins, applied = _setup(count=2)
    resp = client.post(
        "/routes/apply",
        data={
            "profile": "2",
            "scope": "all",
            "add": "vk.com\n8.8.8.8",
            "presets": ["banks"],
        },
        headers={"Origin": "http://testserver"},
    )
    assert resp.status_code == 200
    assert applied[0]["config_ids"] == ["1", "2"]
    assert applied[0]["add"] == ["vk.com", "8.8.8.8"] and applied[0]["presets"] == ["banks"]
    html = resp.text
    zip_links = re.findall(r'href="(/routes/download/[^"]+/all)"', html)
    assert len(zip_links) == 1 and "Скачать все файлы (ZIP · 2)" in html
    download = client.get(zip_links[0])
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("application/zip")
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    assert sorted(archive.namelist()) == ["1.ovpn", "2.ovpn"]
    assert archive.read("1.ovpn").decode() == "client\n# edited 1\n"
    assert archive.read("2.ovpn").decode() == "client\n# edited 2\n"

    import_links = re.findall(
        r'href="openvpn://import-profile/(https://utilio\.cc/routes/import/[^"]+)"',
        html,
    )
    assert len(import_links) == 2
    guest = TestClient(_app, raise_server_exceptions=False)
    contents = {guest.get(urlsplit(link).path).text for link in import_links}
    assert contents == {"client\n# edited 1\n", "client\n# edited 2\n"}


def test_routes_apply_validates_operations_targets_and_origin():
    _api, _app, client, _acc, _subs, _ins, applied = _setup()
    empty = client.post("/routes/apply", data={"profile": "1", "scope": "current"})
    assert empty.status_code == 400 and "Выберите набор" in empty.text and applied == []

    foreign = client.post(
        "/routes/apply",
        data={"profile": "1", "scope": "current", "add": "vk.com"},
        headers={"Origin": "https://evil.example"},
    )
    assert foreign.status_code == 403 and applied == []

    too_many = client.post(
        "/routes/apply",
        data={
            "profile": "1",
            "scope": "current",
            "add": " ".join(f"d{i}.example" for i in range(101)),
        },
    )
    assert too_many.status_code == 400 and "максимум 100" in too_many.text and applied == []

    bad_preset = client.post(
        "/routes/apply",
        data={"profile": "1", "scope": "current", "presets": ["everything"]},
    )
    assert bad_preset.status_code == 400 and applied == []


def test_routes_apply_unchanged_and_editor_failure_have_no_download_links():
    unchanged = [
        {
            "config_id": "1",
            "filename": "1.ovpn",
            "success": False,
            "changed": False,
            "error": "already_present",
            "message": "Уже есть в конфиге: vk.com",
            "added": [],
            "removed": [],
            "skipped": [],
        }
    ]
    _api, _app, client, _acc, _subs, _ins, _applied = _setup(count=1, apply_result=unchanged)
    resp = client.post("/routes/apply", data={"profile": "1", "scope": "current", "add": "vk.com"})
    assert resp.status_code == 200
    assert "Уже есть в конфиге: vk.com" in resp.text and "/routes/download/" not in resp.text

    error_result = [
        {
            "config_id": "1",
            "filename": "1.ovpn",
            "success": False,
            "changed": False,
            "error": "editor_unavailable",
            "message": "долго",
            "added": [],
            "removed": [],
            "skipped": [],
        }
    ]
    _api2, _app2, client2, _acc2, _subs2, _ins2, _ap2 = _setup(count=1, apply_result=error_result)
    r2 = client2.post("/routes/apply", data={"profile": "1", "scope": "current", "add": "vk.com"})
    assert r2.status_code == 200 and "Редактор маршрутов временно недоступен" in r2.text
    assert "/routes/download/" not in r2.text


def test_routes_download_is_bound_to_owner_and_session():
    api, app, client, _account, _subs, _ins, _applied = _setup()
    other = api.create_account(chat_id=888, mail="other@example.com", mail_verified_at=NOW)
    resp = client.post("/routes/apply", data={"profile": "1", "scope": "current", "add": "vk.com"})
    link = re.search(r'href="(/routes/download/[^"]+/0)"', resp.text).group(1)

    bad = client.get("/routes/download/nope/0")
    assert bad.status_code == 404 and "устарели" in bad.text

    other_client = TestClient(app, raise_server_exceptions=False)
    other_client.cookies.set(COOKIE_NAME, app.state.sessions.sign_in(other.id).token)
    foreign = other_client.get(link)
    assert foreign.status_code == 404

    guest = TestClient(app, raise_server_exceptions=False)
    anon = guest.get(link, follow_redirects=False)
    assert anon.status_code == 303 and anon.headers["location"] == "/login"


def test_routes_apply_bot_unreachable_keeps_form_with_error():
    api, app, client, _account, _subs, _ins, _applied = _setup()

    def down(*args, **kwargs):
        raise BotUnreachable("нет связи")

    api.routes_apply = down
    resp = client.post("/routes/apply", data={"profile": "1", "scope": "current", "add": "vk.com"})
    assert resp.status_code == 503
    assert "Сервис временно недоступен" in resp.text
    assert "vk.com" in resp.text
