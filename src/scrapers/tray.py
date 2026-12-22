"""Tray storefront catalog (`/web_api/products`): undocumented JSON the Tray theme
calls; same shape on every Tray store. No token. Fetched politely via fetch.py
(1 req/s per host, blocks respected, no stealth fallback)."""
import html
import json
import logging

from src.scrapers import fetch

logger = logging.getLogger(__name__)

PAGE_SIZE = 50  # API maxLimit
MAX_PAGES = 200  # safety cap (10k products)

# name = Store.name in the DB
STORES = [
    {"name": "Across the Board", "host": "www.acrosstheboard.com.br"},
    {"name": "Alquimistas dos Jogos", "host": "www.alquimistasdosjogos.com.br"},
    {"name": "Engenho de Jogos", "host": "www.engenhodejogos.com.br"},
    {"name": "Masmorra", "host": "www.masmorra.com.br"},
    {"name": "Mosaico", "host": "www.mosaicoloja.com.br"},
    {"name": "Place Games", "host": "www.placegames.com.br"},
    {"name": "PlayEasy", "host": "www.playeasy.com.br"},
    {"name": "TabuleRIO", "host": "www.tabulerio.com.br"},
    {"name": "Taverna Real", "host": "www.tavernareal.com"},
]
STORE_NAMES = {s["name"] for s in STORES}


def _float(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def parse_product(p: dict, host: str) -> dict | None:
    """Tray Product -> offer dict. Price = active promo price, else list price (card
    price; Pix discounts ignored). available=1 & available_for_purchase=0 = paused
    (out of stock)."""
    price = _float(p.get("promotional_price")) or _float(p.get("price"))
    if price <= 0 or not p.get("id"):
        return None
    url = (p.get("url") or {}).get("https") or f"https://{host}/{p.get('slug', '')}"
    return {
        "id": str(p["id"]),
        "name": html.unescape(p.get("name") or "").strip(),
        "brand": p.get("brand") or None,
        "price_brl": round(price, 2),
        "in_stock": p.get("available") == "1" and p.get("available_for_purchase") == "1",
        "ean": (p.get("ean") or "").strip() or None,
        "url": url,
    }


async def fetch_catalog(host: str) -> list[dict] | None:
    """All active products of one store. None if any page fails (caller must not
    treat a partial catalog as complete)."""
    offers: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        url = f"https://{host}/web_api/products?limit={PAGE_SIZE}&page={page}&available=1"
        res = await fetch.fetch(url, headers={"Accept": "application/json"})
        if not res or res.page.status != 200:
            logger.warning("Tray %s page %d failed (%s)", host, page, res and res.page.status)
            return None
        try:
            data = json.loads(res.page.body)
        except ValueError:
            logger.warning("Tray %s page %d: not JSON", host, page)
            return None
        for row in data.get("Products") or []:
            offer = parse_product(row.get("Product") or {}, host)
            if offer:
                offers.append(offer)
        paging = data.get("paging") or {}
        if page * PAGE_SIZE >= int(paging.get("total") or 0):
            return offers
    logger.warning("Tray %s: hit MAX_PAGES", host)
    return offers
