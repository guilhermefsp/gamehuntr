import asyncio
from types import SimpleNamespace

import pytest

from src.scrapers import fetch


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    fetch._host_blocks.clear()
    monkeypatch.setattr(fetch, "MIN_INTERVAL_S", {})
    calls = {"stealth": 0}

    async def stealth(*a, **k):
        calls["stealth"] += 1
        assert k.get("solve_cloudflare") is False
        return SimpleNamespace(status=200)

    monkeypatch.setattr(fetch.StealthyFetcher, "async_fetch", stealth)
    return calls


def _tier1(monkeypatch, status):
    async def get(*a, **k):
        return SimpleNamespace(status=status)
    monkeypatch.setattr(fetch.AsyncFetcher, "get", get)


def test_ludopedia_block_is_respected_no_stealth(monkeypatch, _reset):
    _tier1(monkeypatch, 403)
    assert asyncio.run(fetch.fetch("https://ludopedia.com.br/jogo/x/anuncios")) is None
    assert _reset["stealth"] == 0


def test_ludopedia_trips_after_consecutive_blocks(monkeypatch):
    _tier1(monkeypatch, 403)
    for _ in range(fetch.BLOCK_TRIP_THRESHOLD):
        asyncio.run(fetch.fetch("https://ludopedia.com.br/jogo/x/anuncios"))
    assert fetch.host_blocked("https://ludopedia.com.br/ranking")
    _tier1(monkeypatch, 200)  # even if it would succeed now, we stop asking
    assert asyncio.run(fetch.fetch("https://ludopedia.com.br/jogo/y/anuncios")) is None


def test_success_resets_block_count(monkeypatch):
    _tier1(monkeypatch, 403)
    asyncio.run(fetch.fetch("https://ludopedia.com.br/a"))
    _tier1(monkeypatch, 200)
    assert asyncio.run(fetch.fetch("https://ludopedia.com.br/b")).tier == "http"
    assert fetch._host_blocks["ludopedia.com.br"] == 0


def test_force_stealth_refused_for_ludopedia(_reset):
    assert asyncio.run(fetch.fetch("https://ludopedia.com.br/a", force_stealth=True)) is None
    assert _reset["stealth"] == 0


def test_other_hosts_still_use_browser_without_solving(monkeypatch, _reset):
    _tier1(monkeypatch, 403)
    assert asyncio.run(fetch.fetch("https://www.amazon.com.br/hz/wishlist/ls/X")).tier == "stealth"
    assert _reset["stealth"] == 1
