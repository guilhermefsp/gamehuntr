"""Bot-facing flow: price lookup, Amazon resolution, wishlist sync, Ludopedia C2C fetch."""
import asyncio
import logging
import re
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src import asin_matcher, catalog, prices
from src.config import settings
from src.database import AsyncSessionLocal
from src.models import AsinLookup, Game, GameAsin, User
from src.scrapers import amazon, ludopedia
from src.scrapers import ludopedia_marketplace

logger = logging.getLogger(__name__)


def _is_url(query: str) -> bool:
    return query.lower().startswith(("http://", "https://"))


async def get_price(query: str) -> dict | None:
    """Main entry point: resolve game (by name, Ludopedia /jogo/ URL, or BGG URL),
    fetch C2C + Amazon prices, persist, return display dict."""
    query = query.strip()
    game = await _resolve_input(query)
    if not game:
        return None
    # A raw URL is useless as an Amazon keyword search — use the resolved title
    amazon_query = game.title if _is_url(query) else query
    return await _build_price_result(game, amazon_query)


async def get_price_by_id(ludopedia_id: int) -> dict | None:
    """Price lookup for a known Ludopedia id — used when the user picks a game
    from the disambiguation buttons."""
    game = await catalog.get_or_fetch_game_by_id(ludopedia_id)
    if not game:
        return None
    await catalog.increment_search_count(game.ludopedia_id)
    return await _build_price_result(game, game.title)


async def _build_price_result(game: Game, amazon_query: str) -> dict:
    # Backfill ludopedia_link if missing or stored as a broken relative path
    if not game.ludopedia_link or not game.ludopedia_link.startswith("https://"):
        game = await catalog.backfill_link(game)

    game = await catalog.enrich_bgg(game)

    c2c = await fetch_c2c_data(game)
    item = await resolve_amazon_price(game, amazon_query)
    imported = await prices.get_stored_amazon_price(game, prices.AMAZON_IMPORT_STORE_NAME)
    # Imports count: they are sometimes cheaper than the national edition
    lowest, lowest_store, lowest_used = await prices.get_lowest_ever(game.ludopedia_id, with_store=True)
    stores = await prices.get_store_offers(game)

    return {
        "title": game.title,
        "ludopedia_id": game.ludopedia_id,
        "thumbnail": game.thumbnail,
        "bgg_rating": float(game.bgg_rating) if game.bgg_rating is not None else None,
        "bgg_weight": float(game.bgg_weight) if game.bgg_weight is not None else None,
        "price_brl": item["price_brl"] if item else None,
        "in_stock": item["in_stock"] if item else False,
        "url": item["url"] if item else None,
        "lowest_ever": lowest,
        "lowest_ever_imported": lowest_store == prices.AMAZON_IMPORT_STORE_NAME,
        "lowest_ever_store": lowest_store,
        "lowest_ever_used": lowest_used,
        "stores": stores,
        "imported": imported,
        **c2c,
    }


async def _resolve_input(query: str) -> Game | None:
    m = catalog.LUDOPEDIA_JOGO_URL_RE.search(query)
    if m:
        return await catalog.resolve_ludopedia_slug(m.group(1))
    m = catalog.BGG_URL_RE.search(query)
    if m:
        return await catalog.resolve_bgg_id(int(m.group(1)))
    return await catalog.resolve_game(query)


async def search_alternatives(query: str, exclude_id: int | None = None, limit: int = 4) -> list[dict]:
    """Top Ludopedia search results for the disambiguation flow ("Jogo errado?")."""
    results = await ludopedia.search_games(query, rows=5)
    return [
        {
            "ludopedia_id": r["id_jogo"],
            "title": r["nm_jogo"],
            "year": r.get("ano_publicacao"),
            "thumbnail": r.get("thumb"),
        }
        for r in results if r["id_jogo"] != exclude_id
    ][:limit]


async def record_user(tg_user) -> None:
    """Upsert the Telegram user on every interaction (FK target for the Phase 4
    watchlist). Never raises — user bookkeeping must not break a price lookup."""
    if tg_user is None:
        return
    try:
        async with AsyncSessionLocal() as session:
            stmt = pg_insert(User).values(
                telegram_user_id=tg_user.id,
                username=tg_user.username,
                first_name=tg_user.first_name,
            ).on_conflict_do_update(
                index_elements=["telegram_user_id"],
                set_={"username": tg_user.username, "first_name": tg_user.first_name},
            )
            await session.execute(stmt)
            await session.commit()
    except Exception as e:
        logger.warning("record_user failed for %s: %s", getattr(tg_user, "id", None), e)


_TITLE_STOPWORDS = {"a", "an", "the", "de", "da", "do", "e", "and", "of", "is",
                    "edition", "edicao", "edição", "2nd", "second"}


def _title_tokens(title: str) -> set[str]:
    return {t for t in re.sub(r"[^a-z0-9]+", " ", title.lower()).split() if t not in _TITLE_STOPWORDS}


def _is_plausible_amazon_match(game_title: str, item_title: str | None, threshold: float = 0.6) -> bool:
    """Guards against Amazon's keyword search returning an unrelated/near-miss product
    (e.g. searching "Caylus 1303" returning plain "Caylus") as the top hit. Without this,
    resolve_amazon_price would tag the wrong game with someone else's ASIN, which then
    fails loudly at save time (unique constraint) — or worse, silently shows the wrong
    game's price when the constraint doesn't happen to collide."""
    if not item_title:
        return True
    game_tokens = _title_tokens(game_title)
    if not game_tokens:
        return True
    item_tokens = _title_tokens(item_title)
    return len(game_tokens & item_tokens) / len(game_tokens) >= threshold


async def resolve_amazon_price(game: Game, query: str | None = None) -> dict | None:
    """3-tier Amazon price resolution: Creators API -> stored DB price -> wishlist
    scrape fallback. Shared by the interactive get_price() flow and the bulk
    price-export job."""
    query = query or game.title

    # 1. PA API (primary)
    item = None
    if amazon.is_available():
        # SDK is sync: run in a thread so it doesn't block the event loop (bulk export
        # runs several games concurrently).
        results = await asyncio.to_thread(amazon.search_items, query, 1)
        candidate = results[0] if results else None
        if candidate and not _is_plausible_amazon_match(game.title, candidate.get("title")):
            candidate = None
        if candidate and not game.asin:
            if await catalog.save_asin(game.ludopedia_id, candidate["asin"]):
                game.asin = candidate["asin"]
        item = candidate
        if item:
            await prices.record_price(game, item)

    # 2. Stored DB price fallback (from last PA API or wishlist cron run)
    if not item:
        item = await prices.get_stored_amazon_price(game)

    # 3. Live wishlist scrape fallback (only when the Creators API isn't configured;
    # matches by ASIN or title)
    if not item and not amazon.is_available() and settings.wishlist_urls:
        item = await _fetch_wishlist_price(game)

    return item


async def get_amazon_alternatives(query: str) -> list[dict]:
    return amazon.search_items(query, count=5)


async def update_asin(ludopedia_id: int, asin: str) -> None:
    """"Resultado errado?" fix: new primary ASIN; the old one was wrong, unlink it."""
    async with AsyncSessionLocal() as session:
        old = (await session.execute(
            select(Game.asin).where(Game.ludopedia_id == ludopedia_id))).scalar_one_or_none()
    if await catalog.save_asin(ludopedia_id, asin) and old and old != asin:
        async with AsyncSessionLocal() as session:
            await session.execute(delete(GameAsin).where(
                GameAsin.asin == old, GameAsin.game_id == ludopedia_id))
            await session.commit()


async def sync_wishlist_prices() -> dict:
    """Scrape the Amazon wishlist, match games to Ludopedia, store prices. No-op once the
    Amazon Creators API is configured (wishlist is only the bridge until then)."""
    if amazon.is_available() or not settings.wishlist_urls:
        return {"skipped": True}

    from src.scrapers import amazon_wishlist

    items = await amazon_wishlist.scrape_wishlists(settings.wishlist_urls)
    synced = 0
    failed = 0
    matched = await match_new_wishlist_asins(items) if asin_matcher.is_available() else None

    for item in items:
        try:
            game = await catalog.get_game_by_asin(item["asin"])
            if not game and item["title"] and matched is None:
                # Legacy title lookup, only without the matcher (rarely hits on
                # Amazon titles; the matcher replaces it)
                game = await catalog.resolve_game(item["title"])
                if game and not game.asin:
                    if await catalog.save_asin(game.ludopedia_id, item["asin"]):
                        game.asin = item["asin"]

            if game:
                if await _sync_amazon_offer(game, item):
                    synced += 1
        except Exception as e:
            logger.warning("Wishlist sync failed for ASIN %s: %s", item.get("asin"), e)
            failed += 1

    logger.info("Wishlist sync complete: %d synced, %d failed, %d total", synced, failed, len(items))
    return {"synced": synced, "failed": failed, "total": len(items), "matcher": matched}


async def _sync_amazon_offer(game: Game, item: dict) -> bool:
    """Read the ASIN's product page for buy-box price + origin, record the price under
    the national or imported store. Page fails → wishlist price, last known origin."""
    from src.scrapers import amazon_product

    info = await amazon_product.fetch_product(item["asin"])
    async with AsyncSessionLocal() as session:
        row = (await session.execute(
            select(GameAsin).where(GameAsin.asin == item["asin"]))).scalar_one_or_none()
        if row and info and info["imported"] is not None:
            row.imported, row.checked_at = info["imported"], datetime.utcnow()
            row.seller = info["seller"]
            await session.commit()
        # No page / no offer: fall back to the last known origin
        imported = info["imported"] if info and info["imported"] is not None else bool(row and row.imported)

    if info and info.get("gtin"):
        await catalog.add_game_ean(game.ludopedia_id, info["gtin"], source="amazon")
    price = info["price_brl"] if info and info["price_brl"] is not None else item["price_brl"]
    if price is None:
        return False
    await prices.record_price(
        game,
        {"price_brl": price, "in_stock": True, "url": item["url"], "asin": item["asin"],
         "title": item.get("title")},
        store_name=prices.AMAZON_IMPORT_STORE_NAME if imported else prices.AMAZON_STORE_NAME,
    )
    return True


RETRY_STATUSES = {"error"}


async def link_asin_manually(asin: str, ludopedia_url: str, title: str | None = None) -> Game | None:
    """Manual override: link an ASIN to the game at a ludopedia.com.br/jogo/{slug} URL
    and record it in asin_lookups (status=matched, detail=manual)."""
    game = await catalog.game_from_ludopedia_url(ludopedia_url)
    if not game or not await catalog.link_asin(game, asin):
        return None
    async with AsyncSessionLocal() as session:
        values = {"status": "matched", "game_id": game.ludopedia_id, "detail": "manual"}
        await session.execute(
            pg_insert(AsinLookup).values(asin=asin, title=(title or "")[:512] or None, **values)
            .on_conflict_do_update(index_elements=["asin"], set_=values)
        )
        await session.commit()
    return game


async def match_new_wishlist_asins(items: list[dict]) -> dict:
    """Link wishlist ASINs with no game yet to Ludopedia games via the Haiku matcher.
    Each ASIN is tried once (asin_lookups), except errors, which retry next run.
    Accessories: asin_lookups.game_id = the game it is for; the ASIN is not linked."""
    async with AsyncSessionLocal() as session:
        known = set((await session.execute(select(GameAsin.asin))).scalars())
        known |= set((await session.execute(select(Game.asin).where(Game.asin.isnot(None)))).scalars())
        tried = {
            r.asin: r for r in (await session.execute(select(AsinLookup))).scalars()
        }
    todo = [
        i for i in items
        if i["asin"] not in known and i.get("title")
        and (i["asin"] not in tried or tried[i["asin"]].status in RETRY_STATUSES)
    ]
    counts = {"tried": len(todo), "matched": 0, "accessory": 0, "no_match": 0, "not_game": 0, "error": 0}
    for item in todo:
        game_id = None
        try:
            r = await asin_matcher.match(item["title"])
            status, detail = r["status"], r["detail"]
            if status == "matched":
                game = await catalog.get_or_create_game_from_search(r["candidate"], count_search=False)
                # A game can have several ASINs (national + imported listings)
                if await catalog.link_asin(game, item["asin"]):
                    game_id = game.ludopedia_id
                else:
                    status, detail = "error", "ASIN already linked to another game"
            elif status == "accessory" and r["candidate"]:  # base game kept, ASIN never linked
                game = await catalog.get_or_create_game_from_search(r["candidate"], count_search=False)
                game_id = game.ludopedia_id
        except Exception as e:
            logger.warning("ASIN match failed for %s: %s", item["asin"], e)
            status, detail = "error", repr(e)[:250]
        counts[status] += 1
        async with AsyncSessionLocal() as session:
            await session.execute(
                pg_insert(AsinLookup)
                .values(asin=item["asin"], title=item["title"][:512], status=status,
                        game_id=game_id, detail=(detail or "")[:256])
                .on_conflict_do_update(
                    index_elements=["asin"],
                    set_={"title": item["title"][:512], "status": status, "game_id": game_id,
                          "detail": (detail or "")[:256], "attempts": AsinLookup.attempts + 1,
                          "attempted_at": datetime.utcnow()},
                )
            )
            await session.commit()
        logger.info("ASIN %s -> %s (%s)", item["asin"], status, detail)
    logger.info("ASIN matcher: %s", counts)
    return counts


async def fetch_c2c_data(game: Game) -> dict:
    if not game.ludopedia_link:
        return {"c2c_novo_min": None, "c2c_novo_count": 0, "c2c_used_min": None, "c2c_used_count": 0, "c2c_url": None}

    c2c_url = ludopedia_marketplace.marketplace_url(game.ludopedia_link)

    try:
        listings = await ludopedia_marketplace.scrape_listings(game.ludopedia_link, game.title)
    except Exception as e:
        logger.warning("Marketplace scrape failed for %s: %s", game.title, e)
        return {"c2c_novo_min": None, "c2c_novo_count": 0, "c2c_used_min": None, "c2c_used_count": 0, "c2c_url": c2c_url}

    if listings:
        await prices.save_ludopedia_listings(game.ludopedia_id, listings)

    matched = [l for l in listings if l["is_game_match"] and l["price_brl"] is not None]
    novo_prices = [l["price_brl"] for l in matched if l["condition"] == "Novo"]
    used_prices = [l["price_brl"] for l in matched if l["condition"] == "Usado"]
    novo_min = min(novo_prices) if novo_prices else None
    used_min = min(used_prices) if used_prices else None

    await prices.record_c2c_price(game, prices.LUDOPEDIA_NOVO_STORE_NAME, novo_min, c2c_url)
    await prices.record_c2c_price(game, prices.LUDOPEDIA_USADO_STORE_NAME, used_min, c2c_url)

    return {
        "c2c_novo_min": novo_min,
        "c2c_novo_count": len(novo_prices),
        "c2c_used_min": used_min,
        "c2c_used_count": len(used_prices),
        "c2c_url": c2c_url,
    }


async def _fetch_wishlist_price(game: Game) -> dict | None:
    from src.scrapers import amazon_wishlist
    try:
        items = await amazon_wishlist.scrape_wishlists(settings.wishlist_urls)
        async with AsyncSessionLocal() as session:
            rows = {r.asin: r for r in (await session.execute(
                select(GameAsin).where(GameAsin.game_id == game.ludopedia_id))).scalars()}
        # Match by any of the game's ASINs; title match only for games with no ASIN
        # (loose: "Azul" is in "Azul: Pavilhão de Verão")
        match = next((i for i in items if i["asin"] in rows or i["asin"] == game.asin), None)
        if not match and not rows and not game.asin:
            game_title_lower = game.title.lower()
            match = next((i for i in items if i.get("title") and game_title_lower in i["title"].lower()), None)
        if match:
            if not await catalog.link_asin(game, match["asin"]):
                return None
            row = rows.get(match["asin"])
            imported = bool(row and row.imported)
            result = {"price_brl": match["price_brl"], "in_stock": True, "url": match["url"], "asin": match["asin"]}
            if result["price_brl"] is not None:
                await prices.record_price(game, result, store_name=prices.AMAZON_IMPORT_STORE_NAME if imported else prices.AMAZON_STORE_NAME)
            return None if imported else result
    except Exception as e:
        logger.warning("Wishlist fallback failed for %s: %s", game.title, e)
    return None
