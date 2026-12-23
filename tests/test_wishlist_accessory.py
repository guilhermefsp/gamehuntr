from types import SimpleNamespace

from src import services


class _Sess:
    def __init__(self, saved):
        self.saved = saved

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def execute(self, stmt):
        if stmt.is_insert:
            self.saved.append(stmt.compile().params)
        return SimpleNamespace(scalars=lambda: [])

    async def commit(self):
        pass


async def test_accessory_asin_keeps_base_game(monkeypatch):
    saved, linked = [], []

    async def match(title):
        return {"status": "accessory", "candidate": {"id": 7}, "detail": "sleeves for X"}

    async def get_game(raw, count_search=True):
        return SimpleNamespace(ludopedia_id=raw["id"])

    async def link_asin(game, asin):
        linked.append(asin)
        return True

    monkeypatch.setattr(services, "AsyncSessionLocal", lambda: _Sess(saved))
    monkeypatch.setattr(services.asin_matcher, "match", match)
    monkeypatch.setattr(services.catalog, "get_or_create_game_from_search", get_game)
    monkeypatch.setattr(services.catalog, "link_asin", link_asin)
    counts = await services.match_new_wishlist_asins([{"asin": "B0X", "title": "Sleeves X"}])
    assert counts["accessory"] == 1
    assert saved[0]["status"] == "accessory" and saved[0]["game_id"] == 7
    assert linked == []
