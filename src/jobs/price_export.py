import asyncio
import logging
import time
from datetime import date

from sqlalchemy import select

from src import services
from src.database import AsyncSessionLocal
from src.models import Game
from src.scrapers import amazon, fetch, ludopedia_ranking

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 4
# GitHub Actions job timeout is 60 min; stop starting new games well before that so
# the run finishes cleanly instead of being cancelled mid-write.
DEFAULT_TIME_BUDGET_MIN = 45
# Hard cap per game, so in-flight games can't run far past the budget (a run on
# 2026-12-18 overran by 15 min this way).
PER_GAME_TIMEOUT_S = 120
ROWS_PER_PAGE = 50
# Haiku matching of new Tray products per run (backlog drains over days)
TRAY_MATCH_BUDGET_S = 600


async def _get_tracked_games() -> list[Game]:
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game))
        return list(result.scalars().all())


async def _ensure_top_ludopedia_games(limit: int) -> list[Game]:
    """Ludopedia's own top-N ranking = which games to track (real Ludopedia listings,
    unlike the old BGG-CSV seed). Creates Game rows for new entries in one session.
    BGG metadata is attached later, best-effort, via services.enrich_bgg."""
    pages = (limit + ROWS_PER_PAGE - 1) // ROWS_PER_PAGE
    ranking = (await ludopedia_ranking.get_ranking(pages=pages))[:limit]
    ids = [e["ludopedia_id"] for e in ranking]

    async with AsyncSessionLocal() as session:
        result = await session.execute(select(Game).where(Game.ludopedia_id.in_(ids)))
        existing = {g.ludopedia_id: g for g in result.scalars().all()}

    created = failed = 0
    for entry in ranking:
        if entry["ludopedia_id"] in existing:
            continue
        try:
            async with AsyncSessionLocal() as session:
                game = Game(ludopedia_id=entry["ludopedia_id"], title=entry["title"])
                session.add(game)
                await session.commit()
                await session.refresh(game)
            existing[game.ludopedia_id] = game
            created += 1
        except Exception as e:
            # One bad entry must not take down the batch (happened once with an apostrophe).
            logger.warning("Could not track Ludopedia game %r (id %s): %s", entry["title"], entry["ludopedia_id"], e)
            failed += 1

    logger.info("Top-%d ranking: %d new games tracked, %d failed", limit, created, failed)
    return [existing[i] for i in ids if i in existing]


def order_games(tracked: list[Game], top: list[Game], day: date) -> list[Game]:
    """Searched games first (most-searched first), then everything else rotated by
    day so a run cut short by the time budget starts somewhere different tomorrow
    and every game still gets refreshed every few days."""
    by_id = {g.ludopedia_id: g for g in tracked}
    for g in top:
        by_id.setdefault(g.ludopedia_id, g)

    searched = sorted(
        (g for g in by_id.values() if (g.search_count or 0) > 0),
        key=lambda g: (-(g.search_count or 0), g.ludopedia_id),
    )
    rest = sorted(
        (g for g in by_id.values() if not (g.search_count or 0) > 0),
        key=lambda g: g.ludopedia_id,
    )
    if rest:
        # Prime stride so consecutive days land far apart in the list.
        offset = (day.toordinal() * 211) % len(rest)
        rest = rest[offset:] + rest[:offset]
    return searched + rest


async def _refresh_one(game: Game) -> None:
    try:
        if not game.ludopedia_link or not game.ludopedia_link.startswith("https://"):
            game = await services.backfill_link(game)
        game = await services.enrich_bgg(game)
        await services.fetch_c2c_data(game)
        # Without the Creators API, Amazon prices come from the one wishlist sync at
        # the start of the run, not a per-game lookup.
        if amazon.is_available():
            await services.resolve_amazon_price(game)
    except Exception as e:
        logger.warning("Price refresh failed for %s: %s", game.title, e)


async def run_export(
    ludopedia_top_n: int = 1000,
    concurrency: int = DEFAULT_CONCURRENCY,
    time_budget_min: float = DEFAULT_TIME_BUDGET_MIN,
) -> dict:
    """Refresh prices for every tracked game plus Ludopedia's top-N. Once tracked,
    always tracked (continuous history); top-N only seeds new games. Stops starting
    new games once time_budget_min is spent; remaining games are picked up on later
    days via the rotation in order_games."""
    start = time.monotonic()
    deadline = start + time_budget_min * 60

    wishlist = await services.sync_wishlist_prices()
    logger.info("Wishlist sync: %s", wishlist)

    from src.jobs import tray_sync
    try:
        stores = await tray_sync.sync(match_budget_s=TRAY_MATCH_BUDGET_S)
    except Exception as e:
        logger.warning("Tray sync failed: %s", e)
        stores = {"error": repr(e)}

    tracked = await _get_tracked_games()
    top = await _ensure_top_ludopedia_games(ludopedia_top_n)
    games = order_games(tracked, top, date.today())

    queue: asyncio.Queue[Game] = asyncio.Queue()
    for g in games:
        queue.put_nowait(g)
    done = 0

    async def worker() -> None:
        nonlocal done
        while time.monotonic() < deadline:
            try:
                game = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            try:
                await asyncio.wait_for(_refresh_one(game), PER_GAME_TIMEOUT_S)
            except asyncio.TimeoutError:
                logger.warning("Price refresh timed out for %s", game.title)
            done += 1

    await asyncio.gather(*(worker() for _ in range(concurrency)))

    result = {
        "ludopedia_blocked": fetch.host_blocked("https://ludopedia.com.br/"),
        "games_total": len(games),
        "games_refreshed": done,
        "games_skipped_time_budget": len(games) - done,
        "searched": sum(1 for g in games if (g.search_count or 0) > 0),
        "wishlist": wishlist,
        "tray": stores,
        "minutes": round((time.monotonic() - start) / 60, 1),
    }
    logger.info("Price export complete: %s", result)
    return result
