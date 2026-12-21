from src.scrapers import amazon_wishlist


def _item(asin, price):
    return {"asin": asin, "title": asin, "price_brl": price, "url": f"u/{asin}"}


async def test_merges_by_asin_prefers_priced_and_skips_failed(monkeypatch):
    lists = {
        "a": [_item("A1", None), _item("A2", 10.0)],
        "b": [_item("A1", 99.0), _item("A2", 55.0), _item("B1", 5.0)],
    }

    async def fake(url):
        if url == "boom":
            raise RuntimeError("blocked")
        return lists[url]

    monkeypatch.setattr(amazon_wishlist, "scrape_wishlist", fake)
    got = {i["asin"]: i["price_brl"] for i in await amazon_wishlist.scrape_wishlists(["a", "boom", "b"])}
    assert got == {"A1": 99.0, "A2": 10.0, "B1": 5.0}
