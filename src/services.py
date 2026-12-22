import asyncio
import logging
import re
from datetime import datetime

from sqlalchemy import delete, select, update as sa_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from src.config import settings
from src.database import AsyncSessionLocal
from src.ean import normalize_ean
from src.models import AsinLookup, Game, GameAsin, GameEan, Listing, LudopediaListing, PriceHistory, Store, User
from src import asin_matcher
from src.scrapers import amazon, bgg, ludopedia
from src.scrapers import ludopedia_marketplace

logger = logging.getLogger(__name__)

AMAZON_STORE_NAME = "Amazon BR"
AMAZON_IMPORT_STORE_NAME = "Amazon BR (importado)"
LUDOPEDIA_NOVO_STORE_NAME = "Ludopedia C2C Novo"
LUDOPEDIA_USADO_STORE_NAME = "Ludopedia C2C Usado"


LUDOPEDIA_JOGO_URL_RE = re.compile(r"https?://(?:www\.)?ludopedia\.com\.br/jogo/([\w-]+)", re.IGNORECASE)
BGG_URL_RE = re.compile(r"https?://(?:www\.)?boardgamegeek\.com/boardgame(?:expansion)?/(\d+)", re.IGNORECASE)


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
    game = await _get_or_fetch_game_by_id(ludopedia_id)
    if not game:
        return None
    await _increment_search_count(game.ludopedia_id)
    return await _build_price_result(game, game.title)


async def _build_price_result(game: Game, amazon_query: str) -> dict:
    # Backfill ludopedia_link if missing or stored as a broken relative path
    if not game.ludopedia_link or not game.ludopedia_link.startswith("https://"):
        game = await backfill_link(game)

    game = await enrich_bgg(game)

    c2c = await fetch_c2c_data(game)
    item = await resolve_amazon_price(game, amazon_query)
    imported = await _get_stored_amazon_price(game, AMAZON_IMPORT_STORE_NAME)
    # Imports count: they are sometimes cheaper than the national edition
    lowest, lowest_store = await _get_lowest_ever(game.ludopedia_id, with_store=True)
    stores = await _get_store_offers(game)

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
        "lowest_ever_imported": lowest_store == AMAZON_IMPORT_STORE_NAME,
        "lowest_ever_store": lowest_store,
        "stores": stores,
        "imported": imported,
        **c2c,
    }


async def _resolve_input(query: str) -> Game | None:
    m = LUDOPEDIA_JOGO_URL_RE.search(query)
    if m:
        return await _resolve_ludopedia_slug(m.group(1))
    m = BGG_URL_RE.search(query)
    if m:
        return await _resolve_bgg_id(int(m.group(1)))
    return await _resolve_game(query)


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
            if await _save_asin(game.ludopedia_id, candidate["asin"]):
                game.asin = candidate["asin"]
        item = candidate
        if item:
            await _record_price(game, item)

    # 2. Stored DB price fallback (from last PA API or wishlist cron run)
    if not item:
        item = await _get_stored_amazon_price(game)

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
    if await _save_asin(ludopedia_id, asin) and old and old != asin:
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
            game = await _get_game_by_asin(item["asin"])
            if not game and item["title"] and matched is None:
                # Legacy title lookup, only without the matcher (rarely hits on
                # Amazon titles; the matcher replaces it)
                game = await _resolve_game(item["title"])
                if game and not game.asin:
                    if await _save_asin(game.ludopedia_id, item["asin"]):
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
        await add_game_ean(game.ludopedia_id, info["gtin"], source="amazon")
    price = info["price_brl"] if info and info["price_brl"] is not None else item["price_brl"]
    if price is None:
        return False
    await _record_price(
        game,
        {"price_brl": price, "in_stock": True, "url": item["url"], "asin": item["asin"],
         "title": item.get("title")},
        store_name=AMAZON_IMPORT_STORE_NAME if imported else AMAZON_STORE_NAME,
    )
    return True


RETRY_STATUSES = {"error"}


async def link_asin_manually(asin: str, ludopedia_url: str, title: str | None = None) -> Game | None:
    """Manual override: link an ASIN to the game at a ludopedia.com.br/jogo/{slug} URL
    and record it in asin_lookups (status=matched, detail=manual)."""
    m = LUDOPEDIA_JOGO_URL_RE.match(ludopedia_url.strip())
    if not m:
        raise ValueError(f"not a Ludopedia /jogo/ URL: {ludopedia_url}")
    game = await _resolve_ludopedia_slug(m.group(1))
    if not game or not await _link_asin(game, asin):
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
    Each ASIN is tried once (asin_lookups), except errors, which retry next run."""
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
                game = await _get_or_create_game_from_search(r["candidate"], count_search=False)
                # A game can have several ASINs (national + imported listings)
                if await _link_asin(game, item["asin"]):
                    game_id = game.ludopedia_id
                else:
                    status, detail = "error", "ASIN already linked to another game"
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
        await _save_ludopedia_listings(game.ludopedia_id, listings)

    matched = [l for l in listings if l["is_game_match"] and l["price_brl"] is not None]
    novo_prices = [l["price_brl"] for l in matched if l["condition"] == "Novo"]
    used_prices = [l["price_brl"] for l in matched if l["condition"] == "Usado"]
    novo_min = min(novo_prices) if novo_prices else None
    used_min = min(used_prices) if used_prices else None

    await _record_c2c_price(game, LUDOPEDIA_NOVO_STORE_NAME, novo_min, c2c_url)
    await _record_c2c_price(game, LUDOPEDIA_USADO_STORE_NAME, used_min, c2c_url)

    return {
        "c2c_novo_min": novo_min,
        "c2c_novo_count": len(novo_prices),
        "c2c_used_min": used_min,
        "c2c_used_count": len(used_prices),
        "c2c_url": c2c_url,
    }


async def _record_c2c_price(game: Game, store_name: str, price_brl: float | None, url: str | None) -> None:
    """Records a Ludopedia C2C min-price snapshot as PriceHistory, reusing the same
    Store/Listing/PriceHistory tables Amazon prices already use — this is what actually
    gives C2C prices a history, since LudopediaListing rows are fully replaced on
    every scrape and have no trend data of their own."""
    if price_brl is None:
        return
    await _record_price(
        game,
        {"price_brl": price_brl, "in_stock": True, "url": url or ""},
        store_name=store_name,
        store_base_url="https://ludopedia.com.br",
    )


async def _save_ludopedia_listings(game_id: int, listings: list[dict]) -> None:
    async with AsyncSessionLocal() as session:
        await session.execute(
            delete(LudopediaListing).where(LudopediaListing.game_id == game_id)
        )
        for l in listings:
            session.add(LudopediaListing(
                game_id=game_id,
                listing_url=l["listing_url"],
                product_name=l["product_name"],
                city=l["city"],
                price_brl=l["price_brl"],
                condition=l["condition"],
                notes=l["notes"],
                is_game_match=l["is_game_match"],
            ))
        await session.commit()


async def _get_game_by_asin(asin: str) -> Game | None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Game).join(GameAsin, GameAsin.game_id == Game.ludopedia_id).where(GameAsin.asin == asin)
        )
        game = result.scalar_one_or_none()
        if not game:
            result = await session.execute(select(Game).where(Game.asin == asin))
            game = result.scalar_one_or_none()
        return game


async def get_game_by_ean(raw_ean: str | int) -> Game | None:
    ean = normalize_ean(raw_ean)
    if not ean:
        return None
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Game).join(GameEan, GameEan.game_id == Game.ludopedia_id).where(GameEan.ean == ean)
        )
        return result.scalar_one_or_none()


async def add_game_ean(ludopedia_id: int, raw_ean: str | int, source: str | None = None) -> bool:
    """Link a barcode to a game. False if invalid, or already owned by another game
    (first link wins; conflicts are logged for manual review, never overwritten)."""
    ean = normalize_ean(raw_ean)
    if not ean:
        return False
    async with AsyncSessionLocal() as session:
        await session.execute(
            pg_insert(GameEan)
            .values(ean=ean, game_id=ludopedia_id, source=source)
            .on_conflict_do_nothing(index_elements=["ean"])
        )
        owner = (await session.execute(select(GameEan.game_id).where(GameEan.ean == ean))).scalar_one()
        await session.commit()
    if owner != ludopedia_id:
        logger.warning("EAN %s already linked to game %s, not %s", ean, owner, ludopedia_id)
        return False
    return True


async def _resolve_game(query: str) -> Game | None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Game).where(Game.title.ilike(f"%{query}%")).limit(1)
        )
        game = result.scalar_one_or_none()
    if game:
        await _increment_search_count(game.ludopedia_id)
        return game

    results = await ludopedia.search_games(query, rows=5)
    if not results:
        return None
    return await _get_or_create_game_from_search(results[0])


async def _resolve_ludopedia_slug(slug: str) -> Game | None:
    """Resolve a https://ludopedia.com.br/jogo/{slug} URL to a Game."""
    url = f"https://ludopedia.com.br/jogo/{slug}"
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_link == url))
        game = result.scalar_one_or_none()
    if game:
        await _increment_search_count(game.ludopedia_id)
        return game

    # The API has no by-slug endpoint: search on the de-hyphenated slug and
    # prefer the result whose link actually ends with the slug
    results = await ludopedia.search_games(slug.replace("-", " "), rows=5)
    if not results:
        return None
    suffix = f"/jogo/{slug}".lower()
    match = next(
        (r for r in results if _normalize_link(r.get("link", "")).lower().endswith(suffix)),
        results[0],
    )
    return await _get_or_create_game_from_search(match)


async def _resolve_bgg_id(bgg_id: int) -> Game | None:
    """Resolve a boardgamegeek.com/boardgame/{id} URL to a Game via the BGG title."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.bgg_id == bgg_id))
        game = result.scalar_one_or_none()
    if game:
        await _increment_search_count(game.ludopedia_id)
        return game

    details = await bgg.get_game_details(bgg_id)
    if not details or not details.get("title"):
        return None
    game = await _resolve_game(details["title"])
    if game and game.bgg_id is None:
        await _save_bgg_id(game.ludopedia_id, bgg_id)
        game.bgg_id = bgg_id
    return game


async def _get_or_create_game_from_search(raw: dict, count_search: bool = True) -> Game:
    """Turn a Ludopedia API search row into a persisted Game, reusing an existing
    row when the id is already known (a game can be reached via many search terms).
    count_search=False for background jobs, so search_count only reflects users."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_id == raw["id_jogo"]))
        game = result.scalar_one_or_none()
    if game:
        if count_search:
            await _increment_search_count(game.ludopedia_id)
        return game

    link = _normalize_link(raw.get("link", ""))

    # Fallback: search endpoint may not include link — fetch detail
    if not link:
        try:
            detail = await ludopedia.get_game(raw["id_jogo"])
            link = _normalize_link(detail.get("link", ""))
        except Exception:
            link = ""

    game = Game(
        ludopedia_id=raw["id_jogo"],
        title=raw["nm_jogo"],
        thumbnail=raw.get("thumb"),
        qt_quer=raw.get("qt_quer"),
        ludopedia_link=link or None,
        search_count=1 if count_search else 0,
    )
    async with AsyncSessionLocal() as session:
        session.add(game)
        await session.commit()
        await session.refresh(game)
    return game


async def _get_or_fetch_game_by_id(ludopedia_id: int) -> Game | None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_id == ludopedia_id))
        game = result.scalar_one_or_none()
    if game:
        return game

    try:
        detail = await ludopedia.get_game(ludopedia_id)
    except Exception as e:
        logger.warning("Could not fetch Ludopedia game %s: %s", ludopedia_id, e)
        return None

    game = Game(
        ludopedia_id=detail["id_jogo"],
        title=detail["nm_jogo"],
        thumbnail=detail.get("thumb"),
        qt_quer=detail.get("qt_quer"),
        ludopedia_link=_normalize_link(detail.get("link", "")) or None,
    )
    async with AsyncSessionLocal() as session:
        session.add(game)
        await session.commit()
        await session.refresh(game)
    return game


async def _increment_search_count(ludopedia_id: int) -> None:
    """Tracks lookup popularity — used post-launch to decide which games to add
    to the Amazon wishlist."""
    async with AsyncSessionLocal() as session:
        await session.execute(
            sa_update(Game)
            .where(Game.ludopedia_id == ludopedia_id)
            .values(search_count=Game.search_count + 1)
        )
        await session.commit()


async def _save_bgg_id(ludopedia_id: int, bgg_id: int) -> bool:
    """Returns False (instead of raising) when another game already owns this bgg_id."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_id == ludopedia_id))
        game = result.scalar_one_or_none()
        if not game:
            return False
        game.bgg_id = bgg_id
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            logger.warning("bgg_id %s already belongs to another game; not assigning to ludopedia_id=%s", bgg_id, ludopedia_id)
            return False
        return True


async def backfill_link(game: Game) -> Game:
    try:
        detail = await ludopedia.get_game(game.ludopedia_id)
        link = _normalize_link(detail.get("link", ""))
        if link:
            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    select(Game).where(Game.ludopedia_id == game.ludopedia_id)
                )
                g = result.scalar_one_or_none()
                if g:
                    g.ludopedia_link = link
                    await session.commit()
                    await session.refresh(g)
                    return g
    except Exception as e:
        logger.warning("Could not backfill link for game %s: %s", game.ludopedia_id, e)
    return game


async def enrich_bgg(game: Game) -> Game:
    """Best-effort BGG metadata enrichment. Never raises; caches via bgg_synced_at
    so we don't re-query BGG (slow, rate-limited) on every single lookup."""
    if game.bgg_synced_at is not None or not settings.bgg_api_token:
        return game
    try:
        bgg_id = game.bgg_id or await bgg.search_game(game.title)
        details = await bgg.get_game_details(bgg_id) if bgg_id else None
        async with AsyncSessionLocal() as session:
            result = await session.execute(select(Game).where(Game.ludopedia_id == game.ludopedia_id))
            g = result.scalar_one_or_none()
            if g:
                g.bgg_id = bgg_id
                g.bgg_rating = details["rating"] if details else None
                g.bgg_weight = details["weight"] if details else None
                g.bgg_synced_at = datetime.utcnow()
                await session.commit()
                await session.refresh(g)
                return g
    except IntegrityError:
        # bgg_id already owned by another Ludopedia game (editions/reprints share
        # one BGG entry). Mark synced without it so we don't re-query BGG every run.
        logger.info("BGG id for %s already linked to another game; skipping", game.title)
        async with AsyncSessionLocal() as session:
            await session.execute(
                sa_update(Game).where(Game.ludopedia_id == game.ludopedia_id)
                .values(bgg_synced_at=datetime.utcnow())
            )
            await session.commit()
    except Exception as e:
        logger.warning("BGG enrichment failed for %s: %s", game.title, e)
    return game


def _normalize_link(link: str) -> str:
    if not link:
        return ""
    if link.startswith("https://") or link.startswith("http://"):
        pass
    elif link.startswith("https:"):
        link = "https://" + link[6:]
    elif link.startswith("/"):
        link = "https://ludopedia.com.br" + link
    else:
        link = "https://ludopedia.com.br/" + link
    return link.rstrip("/")


async def _map_asin(ludopedia_id: int, asin: str) -> bool:
    """game_asins row; False if the ASIN belongs to another game (first link wins)."""
    async with AsyncSessionLocal() as session:
        await session.execute(
            pg_insert(GameAsin).values(asin=asin, game_id=ludopedia_id)
            .on_conflict_do_nothing(index_elements=["asin"])
        )
        owner = (await session.execute(select(GameAsin.game_id).where(GameAsin.asin == asin))).scalar_one()
        await session.commit()
    if owner != ludopedia_id:
        logger.warning("ASIN %s already linked to game %s, not %s", asin, owner, ludopedia_id)
        return False
    return True


async def _link_asin(game: Game, asin: str) -> bool:
    """Add an ASIN to a game: primary if it has none, else an extra listing."""
    if not game.asin:
        if not await _save_asin(game.ludopedia_id, asin):
            return False
        game.asin = asin
        return True
    return await _map_asin(game.ludopedia_id, asin)


async def _save_asin(ludopedia_id: int, asin: str) -> bool:
    """Set the primary ASIN (Game.asin) and map it in game_asins. Returns False
    (instead of raising) when another game already owns this ASIN."""
    if not await _map_asin(ludopedia_id, asin):
        return False
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_id == ludopedia_id))
        game = result.scalar_one_or_none()
        if not game:
            return False
        game.asin = asin
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            logger.warning("ASIN %s already belongs to another game; not assigning to ludopedia_id=%s", asin, ludopedia_id)
            return False
        return True


def offer_changed(old_price, old_in_stock: bool | None, new_price, new_in_stock: bool) -> bool:
    """True when a reading differs from the listing's stored price/stock. Prices
    compared rounded to cents (DB Numeric vs scraped float)."""
    if old_in_stock != new_in_stock:
        return True
    if old_price is None or new_price is None:
        return old_price is not new_price
    return round(float(old_price), 2) != round(float(new_price), 2)


async def _record_price(
    game: Game,
    item: dict,
    store_name: str = AMAZON_STORE_NAME,
    store_base_url: str = "https://www.amazon.com.br",
) -> None:
    """Upsert the (game, store, edition) listing; scraped_at = last read. History
    row only on new listing or price/stock change. item["ean"] is optional; stores
    without barcodes keep one ean=NULL listing per game. With item["asin"]
    (Amazon) the listing is keyed by ASIN instead."""
    ean = normalize_ean(item.get("ean"))
    asin = item.get("asin")
    async with AsyncSessionLocal() as session:
        store = await _get_or_create_store(session, store_name, store_base_url)
        if asin:
            key = [Listing.asin == asin]
            # Offer switched national <-> imported: the old store's listing is stale
            await session.execute(
                sa_update(Listing).where(Listing.asin == asin, Listing.store_id != store.id)
                .values(in_stock=False)
            )
        else:
            key = [Listing.asin.is_(None), Listing.ean == ean if ean else Listing.ean.is_(None)]
        result = await session.execute(
            select(Listing).where(
                Listing.game_id == game.ludopedia_id, Listing.store_id == store.id, *key,
            ).order_by(Listing.id).limit(1)
        )
        listing = result.scalar_one_or_none()

        changed = True
        if not listing:
            listing = Listing(
                game_id=game.ludopedia_id,
                store_id=store.id,
                url=item["url"],
                price_brl=item["price_brl"],
                in_stock=item["in_stock"],
                ean=ean,
                asin=asin,
            )
            session.add(listing)
            await session.flush()
        else:
            changed = offer_changed(listing.price_brl, listing.in_stock, item["price_brl"], item["in_stock"])
            listing.url = item["url"]
            listing.price_brl = item["price_brl"]
            listing.in_stock = item["in_stock"]
            listing.scraped_at = datetime.utcnow()
        if asin:
            listing.store_product_id = asin
        if item.get("title"):
            listing.store_product_name = item["title"][:512]

        if changed:
            session.add(PriceHistory(
                listing_id=listing.id,
                price_brl=item["price_brl"],
                in_stock=item["in_stock"],
            ))
        await session.commit()


async def _get_stored_amazon_price(game: Game, store_name: str = AMAZON_STORE_NAME) -> dict | None:
    """Cheapest stored listing of the game in this store (in-stock first). A game
    can have several Amazon listings (one per ASIN)."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Listing)
            .join(Store, Listing.store_id == Store.id)
            .where(Listing.game_id == game.ludopedia_id, Store.name == store_name)
            .order_by(Listing.in_stock.desc(), Listing.price_brl.asc().nulls_last())
            .limit(1)
        )
        listing = result.scalar_one_or_none()
        if listing:
            return {"price_brl": float(listing.price_brl) if listing.price_brl is not None else None,
                    "in_stock": listing.in_stock, "url": listing.url}
    return None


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
            if not await _link_asin(game, match["asin"]):
                return None
            row = rows.get(match["asin"])
            imported = bool(row and row.imported)
            result = {"price_brl": match["price_brl"], "in_stock": True, "url": match["url"], "asin": match["asin"]}
            if result["price_brl"] is not None:
                await _record_price(game, result, store_name=AMAZON_IMPORT_STORE_NAME if imported else AMAZON_STORE_NAME)
            return None if imported else result
    except Exception as e:
        logger.warning("Wishlist fallback failed for %s: %s", game.title, e)
    return None


async def _get_store_offers(game: Game, limit: int = 3) -> list[dict]:
    """Cheapest in-stock offer per catalog-synced store (Tray, Nuvemshop), cheapest stores first."""
    from src.scrapers import stores
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(
            select(Store.name, Listing.price_brl, Listing.url, Listing.used)
            .join(Listing, Listing.store_id == Store.id)
            .where(Listing.game_id == game.ludopedia_id, Listing.in_stock.is_(True),
                   Listing.price_brl.isnot(None), Store.name.in_(stores.STORE_NAMES))
            .order_by(Listing.used.asc(), Listing.price_brl.asc())
        )).all()
    seen: dict[str, dict] = {}  # new offer wins over a used one in the same store
    for name, price, url, used in rows:
        seen.setdefault(name, {"store": name, "price_brl": float(price), "url": url, "used": used})
    return sorted(seen.values(), key=lambda o: o["price_brl"])[:limit]


async def _get_or_create_store(session, name: str, base_url: str) -> Store:
    result = await session.execute(select(Store).where(Store.name == name))
    store = result.scalar_one_or_none()
    if not store:
        store = Store(name=name, base_url=base_url)
        session.add(store)
        await session.flush()
    return store


async def _get_lowest_ever(ludopedia_id: int, ean: str | None = None, with_store: bool = False):
    """Lowest recorded price for a game (all stores, imports included); with ean,
    only that edition's listings. with_store=True → (price, store name)."""
    async with AsyncSessionLocal() as session:
        conds = [Listing.game_id == ludopedia_id, PriceHistory.price_brl.isnot(None), Listing.used.is_(False)]
        if ean:
            conds.append(Listing.ean == normalize_ean(ean))
        result = await session.execute(
            select(PriceHistory.price_brl, Store.name)
            .join(Listing, PriceHistory.listing_id == Listing.id)
            .join(Store, Listing.store_id == Store.id)
            .where(*conds)
            .order_by(PriceHistory.price_brl.asc())
            .limit(1)
        )
        row = result.first()
        price = float(row[0]) if row else None
        return (price, row[1] if row else None) if with_store else price
