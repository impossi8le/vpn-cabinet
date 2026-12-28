"""Публичный сайт utilio.cc: страницы, мета, JSON-LD, robots и sitemap."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from cabinet.app import build_app
from cabinet.mail_sender import MailSender
from tests.fakes import FakeApi, FakeMailSender

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
ORIGIN = "https://utilio.cc"


def _client() -> TestClient:
    api = FakeApi()
    app = build_app(
        store=api,
        mail_sender=MailSender(sender="cabinet@example.com", transport=FakeMailSender()),
        now=lambda: NOW,
    )
    return TestClient(app, raise_server_exceptions=False)


def _jsonld(html: str) -> dict:
    match = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert match, "на странице нет JSON-LD"
    return json.loads(match.group(1))


def test_public_pages_return_200_and_have_basic_seo() -> None:
    client = _client()
    expected = {
        "/": "VPN, который живёт",
        "/tariffs": "Один тариф — одно устройство",
        "/how-to": "Как подключить VPN",
        "/faq": "Вопросы и ответы",
        "/about": "Utilio — VPN для повседневных задач",
    }
    for path, heading in expected.items():
        response = client.get(path)
        assert response.status_code == 200, path
        html = response.text
        assert heading in html
        assert '<meta name="description"' in html
        assert f'<link rel="canonical" href="{ORIGIN}{path}">' in html
        assert 'property="og:title"' in html
        assert "robots" in html
        # Сайт не должен использовать запрещённые законом формулировки.
        low = html.lower()
        for word in ("обход", "блокиров", "разблок", "bypass"):
            assert word not in low, f"{word!r} на странице {path}"


def test_home_page_has_product_and_faq_jsonld() -> None:
    html = _client().get("/").text
    data = _jsonld(html)
    types = [item.get("@type") for item in data["@graph"]]
    assert "Organization" in types
    assert "Product" in types
    assert "FAQPage" in types
    product = next(item for item in data["@graph"] if item["@type"] == "Product")
    prices = {offer["price"] for offer in product["offers"]}
    assert prices == {"140", "400", "750", "1300"}


def test_tariffs_page_shows_current_prices_and_bundle_discounts() -> None:
    html = _client().get("/tariffs").text
    for fragment in (
        "140 ₽",
        "400 ₽",
        "750 ₽",
        "1 300 ₽",
        "3,61",
        "252 ₽",
        "357 ₽",
        "−10%",
        "−15%",
    ):
        assert fragment in html, fragment
    assert "Автопродления нет" in html
    assert "7 дней" in html
    data = _jsonld(html)
    types = [item.get("@type") for item in data["@graph"]]
    assert "Product" in types
    assert "BreadcrumbList" in types


def test_faq_page_jsonld_contains_questions() -> None:
    html = _client().get("/faq").text
    data = _jsonld(html)
    faq = next(item for item in data["@graph"] if item["@type"] == "FAQPage")
    assert len(faq["mainEntity"]) >= 10
    assert "<details>" in html
    assert "@FreeVPNHelp_bot" in html


def test_robots_and_sitemap() -> None:
    client = _client()
    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "text/plain" in robots.headers["content-type"]
    assert f"Sitemap: {ORIGIN}/sitemap.xml" in robots.text
    assert "Disallow: /subscriptions" in robots.text
    assert "Disallow: /connect" in robots.text
    assert "Disallow: /go" in robots.text
    assert "Disallow: /i/" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "application/xml" in sitemap.headers["content-type"]
    for path in ("/", "/tariffs", "/how-to", "/faq", "/about", "/terms", "/privacy"):
        assert f"<loc>{ORIGIN}{path}</loc>" in sitemap.text
    for path in LANDING:
        assert f"<loc>{ORIGIN}{path}</loc>" in sitemap.text
    assert "Disallow: /login" not in robots.text
    assert "Disallow: /subscriptions" in robots.text


def test_site_internal_links_resolve() -> None:
    client = _client()
    html = client.get("/").text
    hrefs = set(re.findall(r'href="(/[^\"#?]*)"', html))
    assert "/tariffs" in hrefs and "/how-to" in hrefs and "/faq" in hrefs
    for href in hrefs:
        response = client.get(href, follow_redirects=False)
        assert response.status_code in (200, 303), (href, response.status_code)


def test_bot_links_carry_site_utm() -> None:
    html = _client().get("/").text
    assert "https://t.me/free1vpnbot?start=utm_site_home" in html
    assert "https://t.me/FreeVPNHelp_bot" in html


def test_home_page_no_longer_redirects_to_subscriptions() -> None:
    response = _client().get("/", follow_redirects=False)
    assert response.status_code == 200
    assert response.headers.get("location") is None


LANDING = {
    "/vpn-dlya-iphone": "VPN для iPhone и iPad: подключение через OpenVPN Connect",
    "/vpn-dlya-android": "VPN для Android: своё приложение или OpenVPN Connect",
    "/vpn-dlya-windows": "VPN для Windows 10 и 11: подключение через OpenVPN Connect",
    "/vpn-dlya-macos": "VPN для macOS: Tunnelblick или OpenVPN Connect",
    "/vpn-v-telegram": "VPN в Telegram: бот @free1vpnbot и кабинет",
    "/vpn-bez-karty": "VPN без карты: 7 дней бесплатно на одно устройство",
}


def test_landing_pages_are_indexable_and_have_faq_jsonld() -> None:
    client = _client()
    for path, heading in LANDING.items():
        response = client.get(path)
        assert response.status_code == 200, path
        html = response.text
        assert heading in html, path
        assert '<meta name="description"' in html
        assert f'<link rel="canonical" href="{ORIGIN}{path}">' in html
        assert '<meta name="robots" content="index, follow">' in html
        data = _jsonld(html)
        types = [item.get("@type") for item in data["@graph"]]
        assert "FAQPage" in types and "BreadcrumbList" in types, (path, types)
        faq = next(item for item in data["@graph"] if item["@type"] == "FAQPage")
        assert len(faq["mainEntity"]) >= 4, path
        assert "<details>" in html
        low = html.lower()
        for word in ("обход", "блокиров", "разблок", "bypass"):
            assert word not in low, f"{word!r} на странице {path}"


def test_home_links_to_all_landing_pages() -> None:
    html = _client().get("/").text
    for href in LANDING:
        assert f'href="{href}"' in html, href


def test_all_site_internal_links_resolve() -> None:
    client = _client()
    for path in ("/", *LANDING):
        html = client.get(path).text
        for href in set(re.findall(r'href="(/[^"#?]*)"', html)):
            response = client.get(href, follow_redirects=False)
            assert response.status_code in (200, 303), (path, href, response.status_code)


def test_login_page_is_noindexed_by_meta() -> None:
    html = _client().get("/login").text
    assert '<meta name="robots" content="noindex, nofollow">' in html


def test_legal_pages_are_indexable() -> None:
    client = _client()
    for path in ("/terms", "/privacy"):
        html = client.get(path).text
        assert '<meta name="robots" content="index, follow">' in html
        assert f'<link rel="canonical" href="{ORIGIN}{path}">' in html


def test_favicon_ico_redirects_to_svg() -> None:
    response = _client().get("/favicon.ico", follow_redirects=False)
    assert response.status_code == 301
    assert response.headers["location"] == "/static/favicon.svg"


def test_metrika_counter_is_installed_on_public_pages() -> None:
    html = _client().get("/").text
    assert "mc.yandex.ru/metrika/tag.js?id=116154199" in html
    assert "ym(116154199,'init'" in html
