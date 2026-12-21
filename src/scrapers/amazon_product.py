"""Amazon.com.br product page (/dp/ASIN): buy-box price, seller, imported flag, GTIN.
Wishlist pages carry no origin info, so the daily sync reads each linked ASIN here."""

import logging
import re

from src.scrapers import fetch as fetch_module
from src.scrapers.amazon_wishlist import _HEADERS, _parse_price

logger = logging.getLogger(__name__)

# Import markers seen in the buy box (2026-12): "Taxas de importação já incluídas"
# (Amazon Global) and "Os tributos de importação estão incluídos" (3rd-party importer)
_IMPORT_RE = re.compile(r"(taxas|tributos) de importa[çc][ãa]o", re.IGNORECASE)
_IMPORT_SELLERS = {"amazon global"}
_SHIP_RE = re.compile(r"Estimativa de envio de (\d+ a \d+) dias")
_GTIN_RE = re.compile(r"com[ée]rcio internacional\D{0,80}?(\d{8,14})")


def _text(page, css: str) -> str | None:
    els = page.css(css)
    return els[0].get_all_text(separator=" ", strip=True) if els else None


def parse_product(page) -> dict | None:
    """page: scrapling page/Selector. None if no buy box (blocked, unavailable)."""
    price_txt = _text(page, "#corePrice_feature_div .a-offscreen")
    buybox = _text(page, "#buybox") or ""
    if not price_txt and not buybox:
        return None
    seller = _text(page, "[offer-display-feature-name='desktop-merchant-info'] .offer-display-feature-text")
    ship = _SHIP_RE.search(buybox) or _SHIP_RE.search(page.get_all_text(separator=" "))
    gtin = _GTIN_RE.search(page.get_all_text(separator=" "))
    price = _parse_price(price_txt) if price_txt else None
    imported = bool(_IMPORT_RE.search(buybox)) or (seller or "").strip().lower() in _IMPORT_SELLERS
    return {
        "price_brl": price,
        "seller": seller[:128] if seller else None,
        # None = no current offer (unavailable): origin unknown
        "imported": imported if (imported or price is not None or seller) else None,
        "ship_days": ship.group(1) if ship else None,
        "gtin": gtin.group(1) if gtin else None,
    }


async def fetch_product(asin: str) -> dict | None:
    """Tier-1 fetch, one stealth retry if no buy box. None on failure."""
    url = f"https://www.amazon.com.br/dp/{asin}"
    for stealth in (False, True):
        try:
            r = await fetch_module.fetch(url, headers=_HEADERS, force_stealth=stealth)
            info = parse_product(r.page) if r else None
        except Exception as e:
            logger.warning("Product page %s failed (stealth=%s): %s", asin, stealth, e)
            info = None
        if info and info["price_brl"] is not None:
            return info
    return info
