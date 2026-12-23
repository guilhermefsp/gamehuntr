"""Manual curation of store-product lookups (scripts.store_sync --review/--matches/--link/--ignore/--retry/--recheck-errors)."""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src import catalog
from src.database import AsyncSessionLocal
from src.jobs import store_sync
from src.models import Game, GameEan, Listing, ProductLookup, Store
from src.scrapers import stores as registry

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
    game = await catalog.game_from_ludopedia_url(ludopedia_url)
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


async def mark_accessory(key: str, ludopedia_url: str) -> Game | None:
    """Mark a product as an accessory for the game at a Ludopedia /jogo/ URL (never listed)."""
    game = await catalog.game_from_ludopedia_url(ludopedia_url)
    if not game:
        return None
    await ignore(key)  # drops a wrong EAN link
    await _set_status(key, "accessory", game.ludopedia_id)
    return game


async def _drop_ean_link(key: str) -> None:
    if key.startswith("ean:"):
        async with AsyncSessionLocal() as s:
            row = await s.get(GameEan, key[4:])
            if row:
                await s.delete(row)
                await s.commit()


async def ignore(key: str) -> None:
    """Mark a product as not a game (also blocks a wrong title/EAN match)."""
    await _drop_ean_link(key)
    await _set_status(key, "not_game", None)


async def retry(key: str) -> None:
    """Forget the lookup (and its EAN link, else the EAN re-links it): Haiku tries
    the product again next match()."""
    await _drop_ean_link(key)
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


async def recheck_errors() -> dict:
    """Re-run Haiku on lookups stuck in 'error' now, instead of waiting for the next
    match(). EAN conflicts become 'conflict'."""
    async with AsyncSessionLocal() as s:
        rows = list((await s.execute(select(ProductLookup).where(ProductLookup.status == "error"))).scalars())
    counts: dict[str, int] = {}
    for r in rows:
        ean = r.key[4:] if r.key.startswith("ean:") else None
        offer = {"name": r.title or "", "ean": ean, "brand": None}
        status, game_id, detail = await store_sync.haiku_match(offer, "recheck")
        await store_sync.save_lookup(r.key, offer["name"], status, game_id, detail)
        counts[status] = counts.get(status, 0) + 1
    return counts
