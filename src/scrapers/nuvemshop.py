"""Nuvemshop storefront catalog: no JSON API, but `/produtos/?page=N&results_only=true`
(the theme's infinite-scroll fragment; `/produtos/` not in robots Disallow) returns the
product grid, each item with a schema.org Product JSON-LD (price incl. promo,
availability, stock). Same on every theme probed. No EAN (sku is store-internal).
Past the last page the body is empty. Fetched via fetch.py (1 req/s, blocks respected)."""
import html
import json
import logging
import re

from src.scrapers import fetch

logger = logging.getLogger(__name__)

MAX_PAGES = 400  # safety cap; page size is theme-defined (12-50)

# name = Store.name in the DB
STORES = [
    {"name": "Caixinha Boardgames", "host": "www.caixinhaboardgames.com.br"},
    {"name": "Labordo", "host": "www.labordo.com.br"},
    {"name": "LudoStation", "host": "ludostation.com.br"},
    {"name": "Mundo dos Jogos", "host": "www.mundodosjogos.com.br"},
    {"name": "Toys For Fans", "host": "www.toysforfans.com.br"},
]
STORE_NAMES = {s["name"] for s in STORES}

_ITEM_RE = re.compile(r'(?=<div[^>]*class="[^"]*js-item-product[^"]*"[^>]*data-product-id)')
_ID_RE = re.compile(r'data-product-id="(\d+)"')
_LD_RE = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.S)


def _product_ld(chunk: str) -> dict | None:
    for block in _LD_RE.findall(chunk):
        try:
            d = json.loads(block)
        except ValueError:
            continue
        for x in d if isinstance(d, list) else [d]:
            if isinstance(x, dict) and x.get("@type") == "Product":
                return x
    return None


def parse_item(chunk: str) -> dict | None:
    """One grid item -> offer dict (same shape as tray.parse_product), None if unusable."""
    m = _ID_RE.search(chunk)
    p = _product_ld(chunk)
    if not m or not p:
        return None
    offer = p.get("offers") or {}
    if isinstance(offer, list):
        offer = offer[0] if offer else {}
    try:
        price = float(offer.get("price") or 0)
    except (TypeError, ValueError):
        price = 0.0
    url = offer.get("url")
    if not url:
        mep = p.get("mainEntityOfPage")
        url = mep.get("@id") if isinstance(mep, dict) else mep
    if price <= 0 or not url:
        return None
    brand = p.get("brand")
    if isinstance(brand, dict):
        brand = brand.get("name")
    return {
        "id": m.group(1),
        "name": html.unescape(p.get("name") or "").strip(),
        "brand": brand or None,
        "price_brl": round(price, 2),
        "in_stock": str(offer.get("availability", "")).endswith("InStock"),
        "ean": None,
        "url": url.split("?")[0],
    }


def parse_page(body: str) -> list[dict]:
    return [o for c in _ITEM_RE.split(body)[1:] if (o := parse_item(c))]


async def fetch_catalog(host: str) -> list[dict] | None:
    """All listed products of one store. None if any page fails (caller must not treat
    a partial catalog as complete)."""
    offers: dict[str, dict] = {}  # by id: items can shift pages mid-crawl
    for page in range(1, MAX_PAGES + 1):
        res = await fetch.fetch(f"https://{host}/produtos/?page={page}&results_only=true")
        if not res or res.page.status != 200:
            logger.warning("Nuvemshop %s page %d failed (%s)", host, page, res and res.page.status)
            return None
        body = res.page.body if isinstance(res.page.body, str) else res.page.body.decode("utf-8", "replace")
        if "js-item-product" not in body:
            return list(offers.values())
        for o in parse_page(body):
            offers[o["id"]] = o
    logger.warning("Nuvemshop %s: hit MAX_PAGES", host)
    return list(offers.values())
