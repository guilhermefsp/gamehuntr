"""Game catalog: find/create games from Ludopedia/BGG input and link EANs/ASINs to them."""
import logging
import re
from datetime import datetime

from sqlalchemy import select, update as sa_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from src.config import settings
from src.database import AsyncSessionLocal
from src.ean import normalize_ean
from src.models import Game, GameAsin, GameEan
from src.scrapers import bgg, ludopedia

logger = logging.getLogger(__name__)


LUDOPEDIA_JOGO_URL_RE = re.compile(r"https?://(?:www\.)?ludopedia\.com\.br/jogo/([\w-]+)", re.IGNORECASE)
BGG_URL_RE = re.compile(r"https?://(?:www\.)?boardgamegeek\.com/boardgame(?:expansion)?/(\d+)", re.IGNORECASE)


async def get_game_by_asin(asin: str) -> Game | None:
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


async def resolve_game(query: str) -> Game | None:
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Game).where(Game.title.ilike(f"%{query}%")).limit(1)
        )
        game = result.scalar_one_or_none()
    if game:
        await increment_search_count(game.ludopedia_id)
        return game

    results = await ludopedia.search_games(query, rows=5)
    if not results:
        return None
    return await get_or_create_game_from_search(results[0])


async def resolve_ludopedia_slug(slug: str) -> Game | None:
    """Resolve a https://ludopedia.com.br/jogo/{slug} URL to a Game."""
    url = f"https://ludopedia.com.br/jogo/{slug}"
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_link == url))
        game = result.scalar_one_or_none()
    if game:
        await increment_search_count(game.ludopedia_id)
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
    return await get_or_create_game_from_search(match)


async def game_from_ludopedia_url(url: str) -> Game | None:
    """Game at a ludopedia.com.br/jogo/{slug} URL; ValueError if not such a URL."""
    m = LUDOPEDIA_JOGO_URL_RE.match(url.strip())
    if not m:
        raise ValueError(f"not a Ludopedia /jogo/ URL: {url}")
    return await resolve_ludopedia_slug(m.group(1))


async def resolve_bgg_id(bgg_id: int) -> Game | None:
    """Resolve a boardgamegeek.com/boardgame/{id} URL to a Game via the BGG title."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.bgg_id == bgg_id))
        game = result.scalar_one_or_none()
    if game:
        await increment_search_count(game.ludopedia_id)
        return game

    details = await bgg.get_game_details(bgg_id)
    if not details or not details.get("title"):
        return None
    game = await resolve_game(details["title"])
    if game and game.bgg_id is None:
        await _save_bgg_id(game.ludopedia_id, bgg_id)
        game.bgg_id = bgg_id
    return game


async def get_or_create_game_from_search(raw: dict, count_search: bool = True) -> Game:
    """Turn a Ludopedia API search row into a persisted Game, reusing an existing
    row when the id is already known (a game can be reached via many search terms).
    count_search=False for background jobs, so search_count only reflects users."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_id == raw["id_jogo"]))
        game = result.scalar_one_or_none()
    if game:
        if count_search:
            await increment_search_count(game.ludopedia_id)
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
        original_title=raw.get("nm_original"),
        is_expansion={"expansion": True, "base game": False}.get(raw.get("_type")),
    )
    async with AsyncSessionLocal() as session:
        session.add(game)
        await session.commit()
        await session.refresh(game)
    return game


async def get_or_fetch_game_by_id(ludopedia_id: int) -> Game | None:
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


async def increment_search_count(ludopedia_id: int) -> None:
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
    """Best-effort BGG rating/weight for an already-linked game. Never raises; caches via
    bgg_synced_at. Linking (bgg_id) is done by src.jobs.enrich_games (strict match)."""
    if game.bgg_synced_at is not None or not game.bgg_id or not settings.bgg_api_token:
        return game
    try:
        details = await bgg.get_game_details(game.bgg_id)
        async with AsyncSessionLocal() as session:
            g = (await session.execute(select(Game).where(Game.ludopedia_id == game.ludopedia_id))).scalar_one_or_none()
            if g:
                g.bgg_rating = details["rating"] if details else None
                g.bgg_weight = details["weight"] if details else None
                g.bgg_synced_at = datetime.utcnow()
                await session.commit()
                await session.refresh(g)
                return g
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


async def link_asin(game: Game, asin: str) -> bool:
    """Add an ASIN to a game: primary if it has none, else an extra listing."""
    if not game.asin:
        if not await save_asin(game.ludopedia_id, asin):
            return False
        game.asin = asin
        return True
    return await _map_asin(game.ludopedia_id, asin)


async def save_asin(ludopedia_id: int, asin: str) -> bool:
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
