import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

from src.jobs import store_sync
from src.jobs.store_sync import StoreCatalog
from src.models import StoreOffer

ST = [{"name": "A", "host": "a.com", "platform": "tray"}, {"name": "B", "host": "b.com", "platform": "nuvemshop"}]
NOW = datetime(2026, 12, 23, 12)


def _row(store, pid, age_h=1):
    return StoreOffer(store=store, product_id=pid, name="Azul", brand=None, ean=None, price_brl=100,
                      in_stock=True, url="u", fetched_at=NOW - timedelta(hours=age_h))


def _offer(pid, name):
    return {"id": pid, "name": name, "ean": None, "price_brl": 10, "in_stock": True, "url": "u"}


def test_snapshot_catalogs_aligned_and_stale_dropped():
    a, b = store_sync.snapshot_catalogs(ST, [_row("A", "1"), _row("B", "2", age_h=13)], NOW)
    assert a.offers == [{"id": "1", "name": "Azul", "brand": None, "ean": None, "price_brl": 100.0,
                         "in_stock": True, "url": "u"}]
    assert a.fetched_at == NOW - timedelta(hours=1)
    assert b.offers is None and b.fetched_at is None


def test_snapshot_catalogs_missing_store():
    assert [c.offers for c in store_sync.snapshot_catalogs(ST, [], NOW)] == [None, None]


def _state(monkeypatch, lookups=()):
    async def state():
        return {}, {r.key: r for r in lookups}, {}
    monkeypatch.setattr(store_sync, "_load_state", state)


def _resolve(monkeypatch, lookups):
    _state(monkeypatch, lookups)
    return asyncio.run(store_sync._resolve([StoreCatalog(ST[0], [_offer("1", "Jogo X")])], apply=False))


def _err(age_h):
    return NS(key="tray:a.com:1", status="error", game_id=None, detail="", title="Jogo X",
              attempted_at=datetime.utcnow() - timedelta(hours=age_h))


def test_resolve_unknown_is_pending(monkeypatch):
    res = _resolve(monkeypatch, [])
    assert list(res.pending) == ["tray:a.com:1"] and res.stats["pending"] == 1 and not res.resolved


def test_resolve_recent_error_waits(monkeypatch):
    res = _resolve(monkeypatch, [_err(1)])
    assert not res.pending and res.resolved["tray:a.com:1"] == (None, "haiku")


def test_resolve_old_error_retried(monkeypatch):
    assert list(_resolve(monkeypatch, [_err(7)]).pending) == ["tray:a.com:1"]


def _match(monkeypatch, verdicts):
    """Run match(apply) over 2 stores, one product each; Haiku answers verdicts[name].
    -> (result, names of stores whose listings were saved)."""
    cats = [StoreCatalog(ST[0], [_offer("1", "Jogo X")], NOW), StoreCatalog(ST[1], [_offer("2", "Jogo Y")], NOW)]
    lookups = {}

    async def state():
        return {}, dict(lookups), {}

    async def snapshot(stores=None):
        return cats

    async def haiku(offer, host, link_ean=True):
        return verdicts[offer["name"]], 7, ""

    async def save_lookup(key, title, status, game_id, detail):
        lookups[key] = NS(key=key, status=status, game_id=game_id, detail=detail, title=title)

    saved = []

    async def save_store(name, host, best, fetched_at=None):
        saved.append(name)
        return {}

    monkeypatch.setattr(store_sync, "_load_state", state)
    monkeypatch.setattr(store_sync, "_load_snapshot", snapshot)
    monkeypatch.setattr(store_sync, "_haiku_match", haiku)
    monkeypatch.setattr(store_sync, "_save_lookup", save_lookup)
    monkeypatch.setattr(store_sync, "_save_store", save_store)
    monkeypatch.setattr(store_sync.asin_matcher, "is_available", lambda: True)
    return asyncio.run(store_sync.match(apply=True)), saved


def test_match_conflict_counted(monkeypatch):
    r, saved = _match(monkeypatch, {"Jogo X": "conflict", "Jogo Y": "no_match"})
    assert r["haiku"]["conflict"] == 1 and r["left"] == 0 and saved == []


def test_match_lists_only_stores_with_new_matches(monkeypatch):
    r, saved = _match(monkeypatch, {"Jogo X": "no_match", "Jogo Y": "matched"})
    assert r["haiku"]["matched"] == 1 and saved == ["B"]
