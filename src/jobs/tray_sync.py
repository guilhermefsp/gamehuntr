"""Store catalog sync (Tray + Nuvemshop, src.scrapers.stores): fetch each store's
catalog, match products to games, save prices in bulk (one transaction per store).

Matching, cheapest first:
  1. EAN already in game_eans (any source: Amazon, earlier Tray matches)
  2. product_lookups cache (one try per EAN, or per store item without EAN);
     no EAN: also a cached verdict for the same normalized product title (other store)
  3. exact normalized title == exactly one known Game.title
  4. Haiku matcher (src.asin_matcher), capped by time budget; products carried by
     more stores, then in-stock ones, go first. A match also links the EAN, so other stores match via 1.
"""
import asyncio
import logging
import re
import time
import unicodedata
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src import asin_matcher, services
from src.database import AsyncSessionLocal
from src.ean import normalize_ean
from src.models import Game, GameEan, Listing, PriceHistory, ProductLookup
from src.scrapers import stores as registry

logger = logging.getLogger(__name__)

RETRY_STATUSES = {"error"}
# A complete catalog missing more than this many in-stock listings is treated as broken.
GONE_MIN, GONE_MAX_SHARE = 20, 0.5
# conflict = Haiku's game (game_id) differs from the game that already owns the EAN.
# Not retried; listed by --review. Prices keep going to the EAN owner until fixed
# with --link (moves the EAN) or --ignore (drops it).


def norm_title(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def lookup_key(offer: dict, host: str, platform: str = "tray") -> str:
    ean = normalize_ean(offer.get("ean"))
    return f"ean:{ean}" if ean else f"{platform}:{host}:{offer['id']}"


TITLE_CACHE_STATUSES = {"matched", "no_match", "not_game"}


def title_verdicts(lookups) -> dict[str, tuple[str, int | None]]:
    """normalized product title -> (status, game_id), only where every cached lookup
    with that title agrees. Lets a store without EANs reuse another store's verdict."""
    seen: dict[str, set[tuple[str, int | None]]] = {}
    for r in lookups:
        if r.status in TITLE_CACHE_STATUSES and r.title:
            seen.setdefault(norm_title(r.title), set()).add((r.status, r.game_id))
    return {t: next(iter(v)) for t, v in seen.items() if len(v) == 1 and t}


def pick_offers(matched: list[tuple[int, dict]]) -> dict[tuple[int, str | None], dict]:
    """One offer per (game, edition EAN) in a store: in-stock first, then cheapest."""
    best: dict[tuple[int, str | None], dict] = {}
    for game_id, offer in matched:
        k = (game_id, normalize_ean(offer.get("ean")))
        cur = best.get(k)
        if cur is None or (not offer["in_stock"], offer["price_brl"]) < (not cur["in_stock"], cur["price_brl"]):
            best[k] = offer
    return best


async def _load_state() -> tuple[dict[str, int], dict[str, ProductLookup], dict[str, set[int]]]:
    async with AsyncSessionLocal() as s:
        eans = {e: g for e, g in (await s.execute(select(GameEan.ean, GameEan.game_id))).all()}
        lookups = {r.key: r for r in (await s.execute(select(ProductLookup))).scalars()}
        titles: dict[str, set[int]] = {}
        for gid, title in (await s.execute(select(Game.ludopedia_id, Game.title))).all():
            titles.setdefault(norm_title(title), set()).add(gid)
    return eans, lookups, titles


async def _save_lookup(key: str, title: str, status: str, game_id: int | None, detail: str) -> None:
    vals = {"title": title[:512], "status": status, "game_id": game_id, "detail": (detail or "")[:256]}
    async with AsyncSessionLocal() as s:
        await s.execute(
            pg_insert(ProductLookup).values(key=key, **vals).on_conflict_do_update(
                index_elements=["key"],
                set_={**vals, "attempts": ProductLookup.attempts + 1, "attempted_at": datetime.utcnow()},
            )
        )
        await s.commit()


async def _haiku_match(offer: dict, host: str) -> tuple[str, int | None, str]:
    """-> (status, game_id, detail). Links the EAN on a match."""
    try:
        title = f"{offer['name']} ({offer['brand']})" if offer.get("brand") else offer["name"]
        r = await asin_matcher.match(title, source="Store")
        if r["status"] != "matched":
            return r["status"], None, r["detail"]
        game = await services._get_or_create_game_from_search(r["candidate"], count_search=False)
        ean = normalize_ean(offer.get("ean"))
        if ean and not await services.add_game_ean(game.ludopedia_id, ean, source=f"tray:{host}"):
            return "conflict", game.ludopedia_id, await _owner_detail(ean)
        return "matched", game.ludopedia_id, r["detail"]
    except Exception as e:
        logger.warning("Store match failed for %r: %s", offer["name"], e)
        return "error", None, repr(e)[:250]


async def _owner_detail(ean: str) -> str:
    async with AsyncSessionLocal() as s:
        row = (await s.execute(
            select(Game.ludopedia_id, Game.title, GameEan.source)
            .join(GameEan, GameEan.game_id == Game.ludopedia_id).where(GameEan.ean == ean)
        )).first()
    return f"EAN owned by {row[1]} ({row[0]}, via {row[2]})" if row else "EAN conflict"


async def recheck_errors() -> dict:
    """Re-run Haiku on lookups stuck in 'error' now, instead of waiting for the daily
    run. EAN conflicts become 'conflict'."""
    async with AsyncSessionLocal() as s:
        rows = list((await s.execute(select(ProductLookup).where(ProductLookup.status == "error"))).scalars())
    counts: dict[str, int] = {}
    for r in rows:
        ean = r.key[4:] if r.key.startswith("ean:") else None
        offer = {"name": r.title or "", "ean": ean, "brand": None}
        status, game_id, detail = await _haiku_match(offer, "recheck")
        await _save_lookup(r.key, offer["name"], status, game_id, detail)
        counts[status] = counts.get(status, 0) + 1
    return counts


def _set_product(listing: Listing, o: dict) -> None:
    listing.store_product_id = o["id"]
    listing.store_product_name = o["name"][:512]
    listing.matched_by = o.get("matched_by")


async def _save_store(store_name: str, host: str, best: dict[tuple[int, str | None], dict]) -> dict:
    """Upsert listings + history on change; listings not in this (complete) catalog
    go out of stock."""
    counts = {"new": 0, "changed": 0, "gone": 0}
    async with AsyncSessionLocal() as s:
        store = await services._get_or_create_store(s, store_name, f"https://{host}")
        existing = {
            (l.game_id, l.ean): l for l in (await s.execute(
                select(Listing).where(Listing.store_id == store.id).order_by(Listing.id.desc())
            )).scalars()
        }
        for (game_id, ean), o in best.items():
            listing = existing.get((game_id, ean))
            if listing is None:
                listing = Listing(game_id=game_id, store_id=store.id, ean=ean, url=o["url"],
                                  price_brl=o["price_brl"], in_stock=o["in_stock"])
                _set_product(listing, o)
                s.add(listing)
                await s.flush()
                counts["new"] += 1
            elif services.offer_changed(listing.price_brl, listing.in_stock, o["price_brl"], o["in_stock"]):
                listing.price_brl, listing.in_stock = o["price_brl"], o["in_stock"]
                listing.scraped_at = datetime.utcnow()
                counts["changed"] += 1
            else:
                listing.url = o["url"]
                listing.scraped_at = datetime.utcnow()
                _set_product(listing, o)
                continue
            listing.url = o["url"]
            _set_product(listing, o)
            s.add(PriceHistory(listing_id=listing.id, price_brl=o["price_brl"], in_stock=o["in_stock"]))
        gone = [l for k, l in existing.items() if k not in best and l.in_stock]
        in_stock = sum(1 for l in existing.values() if l.in_stock)
        if len(gone) > max(GONE_MIN, in_stock * GONE_MAX_SHARE):
            # Likely a broken/partial catalog (theme change, store hiccup), not a sellout.
            logger.warning("%s: %d of %d in-stock listings missing; not marking them gone",
                           store_name, len(gone), in_stock)
            counts["gone_skipped"] = len(gone)
            gone = []
        for listing in gone:
            listing.in_stock = False
            listing.scraped_at = datetime.utcnow()
            s.add(PriceHistory(listing_id=listing.id, price_brl=listing.price_brl, in_stock=False))
            counts["gone"] += 1
        await s.commit()
    return counts


async def sync(match_budget_s: float = 600, match_limit: int | None = None,
               apply: bool = True, stores: list[dict] | None = None) -> dict:
    """apply=False: fetch + match (Haiku included, within limit), write nothing."""
    stores = stores or registry.STORES
    catalogs = await asyncio.gather(*(registry.fetch_catalog(st) for st in stores))
    eans, lookups, titles = await _load_state()
    by_title = title_verdicts(lookups.values())

    resolved: dict[str, tuple[int | None, str]] = {}  # lookup key -> (game id or None=skip, matched_by)
    pending: dict[str, tuple[dict, str, int]] = {}  # key -> (offer, host, #stores)
    stats = {"products": 0, "by_ean": 0, "by_cache": 0, "by_title_cache": 0, "by_title": 0, "pending": 0}

    for st, cat in zip(stores, catalogs):
        for o in cat or []:
            stats["products"] += 1
            key = lookup_key(o, st["host"], st["platform"])
            if key in resolved or key in pending:
                if key in pending:
                    offer, host, n = pending[key]
                    pending[key] = (offer, host, n + 1)
                continue
            ean = normalize_ean(o.get("ean"))
            row = lookups.get(key)
            ids = titles.get(norm_title(o["name"]), set())
            verdict = None if ean or row else by_title.get(norm_title(o["name"]))
            if ean and ean in eans:
                resolved[key] = (eans[ean], "ean")
                stats["by_ean"] += 1
            elif row and row.status not in RETRY_STATUSES:
                gid = None if row.status == "conflict" else row.game_id
                resolved[key] = (gid, "manual" if row.detail == "manual" else "haiku")
                stats["by_cache"] += 1
            elif verdict:
                resolved[key] = (verdict[1] if verdict[0] == "matched" else None, "haiku")
                stats["by_title_cache"] += 1
            elif len(ids) == 1:
                resolved[key] = (next(iter(ids)), "title")
                stats["by_title"] += 1
                if ean and apply:
                    await services.add_game_ean(resolved[key][0], ean, source=f"tray-title:{st['host']}")
            else:
                pending[key] = (o, st["host"], 1)
    stats["pending"] = len(pending)

    haiku = {"tried": 0, "matched": 0, "no_match": 0, "not_game": 0, "error": 0}
    if asin_matcher.is_available() and pending:
        deadline = time.monotonic() + match_budget_s
        queue = sorted(pending.items(), key=lambda kv: (-kv[1][2], not kv[1][0]["in_stock"]))
        for key, (offer, host, _) in queue:
            if time.monotonic() > deadline or (match_limit is not None and haiku["tried"] >= match_limit):
                break
            if apply:
                status, game_id, detail = await _haiku_match(offer, host)
                await _save_lookup(key, offer["name"], status, game_id, detail)
            else:
                r = await asin_matcher.match(offer["name"], source="Store")
                status, detail = r["status"], r["detail"]
                game_id = r["candidate"]["id_jogo"] if r["candidate"] else None
                print(f"{status:9} {offer['name'][:60]:60} -> {r['candidate']['nm_jogo'] if r['candidate'] else '-'}")
            haiku["tried"] += 1
            haiku[status] += 1
            resolved[key] = (game_id, "haiku")
            logger.info("Store %s %r -> %s (%s)", host, offer["name"], status, detail)

    saved = {}
    for st, cat in zip(stores, catalogs):
        if cat is None:
            saved[st["name"]] = "fetch failed"
            continue
        matched = [(resolved[k][0], {**o, "matched_by": resolved[k][1]}) for o in cat
                   if (k := lookup_key(o, st["host"], st["platform"])) in resolved and resolved[k][0]]
        best = pick_offers(matched)
        saved[st["name"]] = await _save_store(st["name"], st["host"], best) if apply else {"would_save": len(best)}

    result = {**stats, "haiku": haiku, "stores": saved}
    logger.info("Store sync: %s", result)
    return result


# --- Manual review (scripts.tray_sync --review / --link / --ignore / --retry) ---
# A lookup row beats the title match, so these also fix wrong title matches.

async def review(statuses: tuple[str, ...] = ("conflict", "no_match", "not_game", "error")) -> list[ProductLookup]:
    async with AsyncSessionLocal() as s:
        return list((await s.execute(
            select(ProductLookup).where(ProductLookup.status.in_(statuses))
            .order_by(ProductLookup.status, ProductLookup.title)
        )).scalars())


async def list_matches(store: str | None = None, by: str | None = None) -> list[tuple]:
    """(store, matched_by, product name, game title, ludopedia id, price, in stock, key)
    for every catalog-synced listing; key feeds --link/--ignore."""
    from src.models import Store
    q = (select(Store.name, Store.base_url, Listing.matched_by, Listing.store_product_name, Game.title,
                Game.ludopedia_id, Listing.price_brl, Listing.in_stock, Listing.ean, Listing.store_product_id)
         .join(Listing, Listing.store_id == Store.id).join(Game, Game.ludopedia_id == Listing.game_id)
         .where(Store.name.in_(registry.STORE_NAMES)).order_by(Store.name, Listing.store_product_name))
    if store:
        q = q.where(Store.name.ilike(store))
    if by:
        q = q.where(Listing.matched_by == by)
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(q)).all()
    out = []
    for name, base, mb, pname, title, gid, price, stock, ean, pid in rows:
        host = base.removeprefix("https://")
        key = f"ean:{ean}" if ean else f"{registry.PLATFORM_BY_NAME.get(name, 'tray')}:{host}:{pid}"
        out.append((name, mb, pname, title, gid, price, stock, key))
    return out


async def link_manually(key: str, ludopedia_url: str) -> Game | None:
    """Link a product (lookup key) to the game at a ludopedia.com.br/jogo/ URL. For
    EAN keys the barcode is (re)assigned to that game, overriding earlier links."""
    m = services.LUDOPEDIA_JOGO_URL_RE.match(ludopedia_url.strip())
    if not m:
        raise ValueError(f"not a Ludopedia /jogo/ URL: {ludopedia_url}")
    game = await services._resolve_ludopedia_slug(m.group(1))
    if not game:
        return None
    if key.startswith("ean:"):
        async with AsyncSessionLocal() as s:
            await s.execute(
                pg_insert(GameEan).values(ean=key[4:], game_id=game.ludopedia_id, source="manual")
                .on_conflict_do_update(index_elements=["ean"], set_={"game_id": game.ludopedia_id, "source": "manual"})
            )
            await s.commit()
    await _set_status(key, "matched", game.ludopedia_id)
    return game


async def ignore(key: str) -> None:
    """Mark a product as not a game (also blocks a wrong title/EAN match)."""
    if key.startswith("ean:"):
        async with AsyncSessionLocal() as s:
            row = await s.get(GameEan, key[4:])
            if row:
                await s.delete(row)
                await s.commit()
    await _set_status(key, "not_game", None)


async def retry(key: str) -> None:
    """Forget the lookup: Haiku tries the product again next run."""
    async with AsyncSessionLocal() as s:
        row = await s.get(ProductLookup, key)
        if row:
            await s.delete(row)
            await s.commit()


async def _set_status(key: str, status: str, game_id: int | None) -> None:
    vals = {"status": status, "game_id": game_id, "detail": "manual"}
    async with AsyncSessionLocal() as s:
        await s.execute(pg_insert(ProductLookup).values(key=key, **vals)
                        .on_conflict_do_update(index_elements=["key"], set_=vals))
        await s.commit()
