"""Per-game enrichment, for games with enriched_at None (new games: scheduled workflow).
- Ludopedia: original_title (nm_original), is_expansion (tp_jogo), year.
- BGG strict link (bgg.find_id: same name + year ±1, unique, else none) -> bgg_id, bgg_type,
  rating, weight.
- Base game of an expansion/accessory: BGG inbound link > Ludopedia page "Expansão de"
  > name prefix. base_source records which; base_conflict = sources disagree (review)."""
import asyncio
import logging
from datetime import datetime

from sqlalchemy import select, update

from src import asin_matcher, services
from src.database import AsyncSessionLocal
from src.models import Game
from src.names import norm as _norm
from src.scrapers import bgg, ludopedia

logger = logging.getLogger(__name__)

_TYPE = {"b": "base game", "e": "expansion"}


async def _original_title(game: Game, tp: str) -> str | None:
    if game.original_title:
        return game.original_title
    for r in await ludopedia.search_games(game.title, rows=10, tp_jogo=tp):
        if r["id_jogo"] == game.ludopedia_id:
            return r.get("nm_original")
    return None


async def _ludopedia_for_bgg(bgg_id: int, name: str) -> dict | None:
    """Ludopedia game of a BGG item: our games.bgg_id, else the one exact-name search hit."""
    async with AsyncSessionLocal() as session:
        g = (await session.execute(select(Game).where(Game.bgg_id == bgg_id))).scalar_one_or_none()
    if g:
        return {"id_jogo": g.ludopedia_id, "nm_jogo": g.title}
    want = _norm(name)
    hits = {r["id_jogo"]: {**r, "_type": _TYPE[tp]} for tp in ("b", "e")
            for r in await ludopedia.search_games(name, rows=10, tp_jogo=tp)
            if want in (_norm(r["nm_jogo"]), _norm(r.get("nm_original")))}
    return next(iter(hits.values())) if len(hits) == 1 else None


def decide_base(bgg_bases: list[dict], page: dict | None, name: dict | None) -> tuple[dict | None, str | None, bool]:
    """-> (base, source, conflict). BGG first (several parents: prefer the one the page
    agrees with), then Ludopedia page, then name-only."""
    ids = [b["id_jogo"] for b in bgg_bases]
    if bgg_bases:
        agree = page and page["id_jogo"] in ids
        return (page if agree else bgg_bases[0]), "bgg", bool(page) and not agree
    if page:
        return page, "ludopedia", bool(name) and name["id_jogo"] != page["id_jogo"]
    if name:
        return name, "name-only", False
    return None, None, False


async def enrich(game: Game, apply: bool = True) -> dict:
    d = await ludopedia.get_game(game.ludopedia_id)
    tp = d.get("tp_jogo") or "b"
    is_exp = tp == "e"
    orig = await _original_title(game, tp)
    bgg_id = await bgg.find_id([orig, game.title], d.get("ano_publicacao"))
    details = await bgg.get_game_details(bgg_id) if bgg_id else None
    bgg_type = details["type"] if details else None

    base = source = None
    # Ludopedia type vs BGG type (Ludopedia lists some accessories as expansions)
    conflict = bgg_type is not None and bgg_type != ("boardgameexpansion" if is_exp else "boardgame")
    if is_exp or bgg_type in ("boardgameexpansion", "boardgameaccessory"):
        bgg_bases = [b for pid, pname in (details["parents"] if details else [])
                     if (b := await _ludopedia_for_bgg(pid, pname))]
        exp = {"nm_jogo": game.title, "nm_original": orig, "link": d.get("link")}
        page = None
        if is_exp:
            try:
                page = await asin_matcher.base_from_page(d.get("link"))
            except Exception as e:
                logger.warning("Base page lookup failed for %s: %s", d.get("link"), e)
        name = None if bgg_bases and page else await asin_matcher.base_from_name(exp)
        base, source, c = decide_base(bgg_bases, page, name)
        conflict = conflict or c

    r = {"id": game.ludopedia_id, "title": game.title, "original_title": orig, "is_expansion": is_exp,
         "old_bgg_id": game.bgg_id, "bgg_id": bgg_id, "bgg_type": bgg_type,
         "base": base and base.get("nm_jogo"), "base_source": source, "base_conflict": conflict}
    if not apply:
        return r

    base_id = None
    if base:
        base_id = base["id_jogo"]
        if base_id != game.ludopedia_id and "_type" in base:  # Ludopedia search row: ensure in games
            await services._get_or_create_game_from_search(base, count_search=False)
    now = datetime.utcnow()
    values = dict(original_title=orig, is_expansion=is_exp, bgg_type=bgg_type,
                  base_game_id=base_id if base_id != game.ludopedia_id else None,
                  base_source=source, base_conflict=conflict, enriched_at=now,
                  bgg_rating=details and details["rating"], bgg_weight=details and details["weight"],
                  bgg_synced_at=now if details else None)
    async with AsyncSessionLocal() as session:
        owner = bgg_id and (await session.execute(
            select(Game.ludopedia_id).where(Game.bgg_id == bgg_id, Game.ludopedia_id != game.ludopedia_id)
        )).scalar_one_or_none()
        if owner:
            logger.info("bgg_id %s already on game %s; not linking %s", bgg_id, owner, game.ludopedia_id)
        await session.execute(update(Game).where(Game.ludopedia_id == game.ludopedia_id)
                              .values(**values, bgg_id=None if owner else bgg_id))
        await session.commit()
    return r


async def run(limit: int | None = None, concurrency: int = 3, apply: bool = True,
              linked_sample: bool = False, budget_s: float | None = None) -> dict:
    """apply: enrich games with enriched_at None until none left (or limit/budget).
    Dry run (apply=False): compute and return results, no writes; linked_sample picks
    random games that already have a bgg_id (to measure the old linking)."""
    q = select(Game)
    q = (q.where(Game.bgg_id.is_not(None)).order_by(Game.ludopedia_id.op("%")(97)) if linked_sample
         else q.where(Game.enriched_at.is_(None)).order_by(Game.search_count.desc(), Game.ludopedia_id))
    ludopedia.MIN_INTERVAL, ludopedia.MAX_BAN_WAIT, bgg.MIN_INTERVAL = 1.0, 600, 2.0
    sem, seen, out, errors = asyncio.Semaphore(concurrency), set(), [], 0
    start = asyncio.get_running_loop().time()

    async def one(g: Game) -> None:
        nonlocal errors
        async with sem:
            if budget_s and asyncio.get_running_loop().time() - start > budget_s:
                return
            try:
                out.append(await enrich(g, apply))
                logger.info("%s", out[-1])
            except Exception as e:
                errors += 1
                logger.warning("enrich %s (%s) failed: %s", g.ludopedia_id, g.title, e)

    while True:
        n = 50 if limit is None else min(50, limit - len(seen))
        async with AsyncSessionLocal() as session:
            batch = [g for g in (await session.execute(q.where(Game.ludopedia_id.not_in(seen or {0})).limit(n))).scalars()]
        if not batch or n <= 0:
            break
        seen.update(g.ludopedia_id for g in batch)
        await asyncio.gather(*(one(g) for g in batch))
        if budget_s and asyncio.get_running_loop().time() - start > budget_s:
            break
    return {"processed": len(out), "errors": errors, "results": out}
