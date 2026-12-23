"""Price book: stores, listings and price history (record, read cheapest/lowest-ever)."""
from datetime import datetime

from sqlalchemy import delete, select, update as sa_update

from src.database import AsyncSessionLocal
from src.ean import normalize_ean
from src.models import Game, Listing, LudopediaListing, PriceHistory, Store



AMAZON_STORE_NAME = "Amazon BR"
AMAZON_IMPORT_STORE_NAME = "Amazon BR (importado)"
LUDOPEDIA_NOVO_STORE_NAME = "Ludopedia C2C Novo"
LUDOPEDIA_USADO_STORE_NAME = "Ludopedia C2C Usado"


async def record_c2c_price(game: Game, store_name: str, price_brl: float | None, url: str | None) -> None:
    """Records a Ludopedia C2C min-price snapshot as PriceHistory, reusing the same
    Store/Listing/PriceHistory tables Amazon prices already use — this is what actually
    gives C2C prices a history, since LudopediaListing rows are fully replaced on
    every scrape and have no trend data of their own."""
    if price_brl is None:
        return
    await record_price(
        game,
        {"price_brl": price_brl, "in_stock": True, "url": url or ""},
        store_name=store_name,
        store_base_url="https://ludopedia.com.br",
    )


async def save_ludopedia_listings(game_id: int, listings: list[dict]) -> None:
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


def offer_changed(old_price, old_in_stock: bool | None, new_price, new_in_stock: bool) -> bool:
    """True when a reading differs from the listing's stored price/stock. Prices
    compared rounded to cents (DB Numeric vs scraped float)."""
    if old_in_stock != new_in_stock:
        return True
    if old_price is None or new_price is None:
        return old_price is not new_price
    return round(float(old_price), 2) != round(float(new_price), 2)


async def record_price(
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
        store = await get_or_create_store(session, store_name, store_base_url)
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


async def get_stored_amazon_price(game: Game, store_name: str = AMAZON_STORE_NAME) -> dict | None:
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


async def get_store_offers(game: Game, limit: int = 3) -> list[dict]:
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


async def get_or_create_store(session, name: str, base_url: str) -> Store:
    result = await session.execute(select(Store).where(Store.name == name))
    store = result.scalar_one_or_none()
    if not store:
        store = Store(name=name, base_url=base_url)
        session.add(store)
        await session.flush()
    return store


async def get_lowest_ever(ludopedia_id: int, ean: str | None = None, with_store: bool = False):
    """Lowest recorded price for a game (all stores, imports and used included); with ean,
    only that edition's listings. with_store=True → (price, store name, used)."""
    async with AsyncSessionLocal() as session:
        conds = [Listing.game_id == ludopedia_id, PriceHistory.price_brl.isnot(None)]
        if ean:
            conds.append(Listing.ean == normalize_ean(ean))
        result = await session.execute(
            select(PriceHistory.price_brl, Store.name, Listing.used)
            .join(Listing, PriceHistory.listing_id == Listing.id)
            .join(Store, Listing.store_id == Store.id)
            .where(*conds)
            .order_by(PriceHistory.price_brl.asc())
            .limit(1)
        )
        row = result.first()
        if not with_store:
            return float(row[0]) if row else None
        if not row:
            return None, None, False
        return float(row[0]), row[1], bool(row[2]) or row[1] == LUDOPEDIA_USADO_STORE_NAME
