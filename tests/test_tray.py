from src.jobs.tray_sync import lookup_key, norm_title, pick_offers
from src.scrapers.tray import parse_product

H = "www.playeasy.com.br"


def _p(**kw):
    base = {"id": "243", "name": "Azul", "price": "349.90", "promotional_price": "0",
            "available": "1", "available_for_purchase": "1", "ean": "7898572673202",
            "brand": "Asmodee", "slug": "azul", "url": {"https": "https://www.playeasy.com.br/azul"}}
    return {**base, **kw}


def test_parse_list_price():
    o = parse_product(_p(), H)
    assert o == {"id": "243", "name": "Azul", "brand": "Asmodee", "price_brl": 349.9,
                 "in_stock": True, "ean": "7898572673202", "url": "https://www.playeasy.com.br/azul"}


def test_parse_promo_paused_entities():
    o = parse_product(_p(promotional_price="299.90", available_for_purchase="0",
                         name="Food Chain Magnate - Ketchup &amp; Outras", ean=""), H)
    assert o["price_brl"] == 299.9 and o["in_stock"] is False
    assert o["name"] == "Food Chain Magnate - Ketchup & Outras" and o["ean"] is None


def test_parse_no_price():
    assert parse_product(_p(price="0.00"), H) is None


def test_lookup_key():
    assert lookup_key({"id": "1", "ean": "7898572673202"}, H) == "ean:07898572673202"
    assert lookup_key({"id": "1", "ean": "123"}, H) == f"tray:{H}:1"  # invalid EAN


def test_norm_title():
    assert norm_title("Pandemia: O Remédio!") == "pandemia o remedio"


def test_pick_offers_in_stock_then_cheapest():
    a = {"ean": None, "in_stock": False, "price_brl": 100.0}
    b = {"ean": None, "in_stock": True, "price_brl": 200.0}
    c = {"ean": None, "in_stock": True, "price_brl": 150.0}
    d = {"ean": "7898572673202", "in_stock": True, "price_brl": 90.0}
    best = pick_offers([(1, a), (1, b), (1, c), (1, d)])
    assert best[(1, None)] is c
    assert best[(1, "07898572673202")] is d


def test_set_product():
    from src.jobs.tray_sync import _set_product
    from src.models import Listing
    l = Listing()
    _set_product(l, {"id": "243", "name": "Azul", "matched_by": "title"})
    assert (l.store_product_id, l.store_product_name, l.matched_by) == ("243", "Azul", "title")
