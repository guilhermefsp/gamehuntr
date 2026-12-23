import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from src.jobs import store_sync

ST = [{"name": "A", "host": "a.com", "platform": "tray"}, {"name": "B", "host": "b.com", "platform": "nuvemshop"}]
NOW = datetime(2026, 12, 23, 12)


def _row(store, pid, age_h=1, **kw):
    return NS(store=store, product_id=pid, name=kw.get("name", "Azul"), brand=None, ean=kw.get("ean"),
              price_brl=100, in_stock=True, url="u", fetched_at=NOW - timedelta(hours=age_h))


def test_snapshot_catalogs_aligned_and_stale_dropped():
    cats = store_sync.snapshot_catalogs(ST, [_row("A", "1"), _row("B", "2", age_h=13)], NOW)
    assert cats[0] == [{"id": "1", "name": "Azul", "brand": None, "ean": None, "price_brl": 100.0,
                        "in_stock": True, "url": "u"}]
    assert cats[1] is None


def test_snapshot_catalogs_missing_store():
    assert store_sync.snapshot_catalogs(ST, [], NOW) == [None, None]


def _resolve(monkeypatch, lookups):
    async def state():
        return {}, {r.key: r for r in lookups}, {}
    monkeypatch.setattr(store_sync, "_load_state", state)
    cat = [{"id": "1", "name": "Jogo X", "ean": None, "price_brl": 10, "in_stock": True, "url": "u"}]
    return asyncio.run(store_sync._resolve(ST[:1], [cat], apply=False))


def test_resolve_unknown_is_pending(monkeypatch):
    _, resolved, pending, stats = _resolve(monkeypatch, [])
    assert list(pending) == ["tray:a.com:1"] and stats["pending"] == 1 and not resolved


def test_resolve_recent_error_waits(monkeypatch):
    err = NS(key="tray:a.com:1", status="error", game_id=None, detail="", title="Jogo X",
             attempted_at=datetime.utcnow() - timedelta(hours=1))
    _, resolved, pending, _ = _resolve(monkeypatch, [err])
    assert not pending and resolved["tray:a.com:1"] == (None, "haiku")


def test_resolve_old_error_retried(monkeypatch):
    err = NS(key="tray:a.com:1", status="error", game_id=None, detail="", title="Jogo X",
             attempted_at=datetime.utcnow() - timedelta(hours=7))
    _, _, pending, _ = _resolve(monkeypatch, [err])
    assert list(pending) == ["tray:a.com:1"]
