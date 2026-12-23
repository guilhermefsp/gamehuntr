import json
from types import SimpleNamespace as NS

from src.jobs.store_sync import lookup_key, title_verdicts
from src.scrapers.nuvemshop import parse_page
from src.scrapers.stores import PLATFORM_BY_NAME, STORES


def _item(pid, name, price, avail="InStock", brand=None):
    ld = {"@context": "https://schema.org/", "@type": "Product", "name": name, "sku": "X1",
          "offers": {"@type": "Offer", "url": f"https://www.loja.com.br/produtos/{pid}/?x=1",
                     "priceCurrency": "BRL", "price": price, "availability": f"https://schema.org/{avail}"}}
    if brand:
        ld["brand"] = {"@type": "Thing", "name": brand}
    return (f'<div class="js-item-product col-6" data-product-type="list" data-product-id="{pid}">'
            f'<a href="x">{name}</a><script type="application/ld+json">{json.dumps(ld)}</script></div>')


def test_parse_page():
    body = _item(1, "Alubari &amp; Amigos", "219", brand="Ludens") + _item(2, "Eletrika", "99.9", "OutOfStock")
    a, b = parse_page("<div>header</div>" + body)
    assert a == {"id": "1", "name": "Alubari & Amigos", "brand": "Ludens", "price_brl": 219.0,
                 "in_stock": True, "ean": None, "url": "https://www.loja.com.br/produtos/1/"}
    assert b["in_stock"] is False and b["brand"] is None and b["price_brl"] == 99.9


def test_parse_skips_no_price_or_ld():
    assert parse_page(_item(1, "Sem preço", "0")) == []
    assert parse_page('<div class="js-item-product" data-product-id="3">no ld</div>') == []


def test_lookup_key_platform():
    assert lookup_key({"id": "9", "ean": None}, "ludostation.com.br", "nuvemshop") == "nuvemshop:ludostation.com.br:9"
    assert lookup_key({"id": "9", "ean": None}, "h") == "tray:h:9"


def test_title_verdicts_needs_agreement():
    rows = [NS(status="matched", game_id=5, title="Azul - Jogo de Tabuleiro"),
            NS(status="matched", game_id=5, title="AZUL  jogo de tabuleiro"),
            NS(status="matched", game_id=5, title="Patchwork"),
            NS(status="not_game", game_id=None, title="Patchwork"),
            NS(status="error", game_id=None, title="Ubongo")]
    v = title_verdicts(rows)
    assert v == {"azul jogo de tabuleiro": ("matched", 5)}


def test_registry():
    assert PLATFORM_BY_NAME["LudoStation"] == "nuvemshop" and PLATFORM_BY_NAME["PlayEasy"] == "tray"
    assert [s["name"].lower() for s in STORES] == sorted(s["name"].lower() for s in STORES)
