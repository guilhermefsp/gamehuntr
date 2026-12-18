import logging
import re

from src.scrapers import fetch as fetch_module

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}


def _parse_price(text: str) -> float | None:
    cleaned = re.sub(r"[^\d,]", "", text).replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


_CONDITIONS = {"N": "Novo", "U": "Usado"}
# Section the game's own listings live in; others (e.g. #ludo-jm-acessorio) are
# accessories/other products for the same game page.
_GAME_SECTION_ID = "ludo-jm-jogo"


def _text(el, selector: str) -> str:
    found = el.css(selector)
    return found[0].get_all_text(separator=" ", strip=True) if found else ""


def _parse_rows(page, game_title: str) -> list[dict]:
    """Parses /jogo/{slug}/anuncios (layout since ~2026-12: card list, one
    <a class="ludo-jm-linha"> per listing, grouped in .ludo-jm-secao sections).
    Condition, price and listing id come from data-* attributes, not text, so
    cosmetic changes don't break parsing. game_title kept for the call signature;
    matching is by section now (the site groups the game's own listings)."""
    listings = []
    for section in page.css("div.ludo-jm-secao"):
        is_game = section.attrib.get("id") == _GAME_SECTION_ID
        section_name = _text(section, ".ludo-jm-secao__nome")
        section_title = _text(section, ".ludo-jm-secao__titulo")  # "Acessórios", "Combos"

        for row in section.css("a[data-jm-item]"):
            texto = _text(row, ".ludo-jm-linha__texto")
            price = row.attrib.get("data-preco")
            try:
                price_brl = float(price) if price else None
            except ValueError:
                price_brl = _parse_price(_text(row, ".ludo-jm-valor"))

            meta = _text(row, ".ludo-jm-linha__meta").split("·")
            city = meta[1].strip() if len(meta) > 1 else ""

            notes = texto
            if row.attrib.get("data-leilao") == "1":
                notes = f"[Leilão] {texto}".strip()

            product_name = section_name if is_game else f"{section_title}: {texto or section_name}"
            listings.append({
                "product_name": product_name[:256],
                "city": city[:128],
                "condition": _CONDITIONS.get(row.attrib.get("data-cond", ""), row.attrib.get("data-cond")),
                "notes": notes[:512],
                "price_brl": price_brl,
                "listing_url": row.attrib.get("href", ""),
                "is_game_match": is_game,
            })
    return listings


def marketplace_url(game_link: str) -> str:
    return f"{game_link.rstrip('/')}/anuncios"


async def scrape_listings(game_link: str, game_title: str) -> list[dict]:
    """
    Scrapes the /jogo/{slug}/anuncios page for a game and returns all listings.
    game_link: e.g. "https://ludopedia.com.br/jogo/terra-mystica"

    Retries once via the tier-2 stealth browser only if tier-1 returned a page
    without the #anuncios container (challenge/error page). An empty container
    means no listings and is trusted, so games without listings cost one request.
    Rate limits (429) are handled in fetch.py by backing off, never via stealth.
    """
    url = marketplace_url(game_link)

    result = await fetch_module.fetch(url, headers=_HEADERS)
    if not result:
        raise RuntimeError(f"Failed to fetch marketplace page for {game_title}")

    listings = _parse_rows(result.page, game_title)

    # Listings container present but empty = game genuinely has no listings; only
    # retry when the page isn't the expected listings page at all.
    if not listings and not result.page.css("#anuncios"):
        logger.info("Marketplace page for %s missing listings container, retrying with headless browser (skipped for no-stealth hosts)", game_title)
        stealth_result = await fetch_module.fetch(url, headers=_HEADERS, force_stealth=True)
        if stealth_result:
            listings = _parse_rows(stealth_result.page, game_title)

    return listings
