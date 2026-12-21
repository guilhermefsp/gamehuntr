"""Match unlinked wishlist ASINs to Ludopedia games with Haiku.
Dry run by default (prints, saves nothing). --apply: save ASIN links + lookups.
--asin X: only that item. --link ASIN LUDOPEDIA_URL: manual override, saves.
--origin: read each item's product page, print national/imported (no DB)."""
import argparse
import asyncio
import logging

from sqlalchemy import select

from src import asin_matcher, services
from src.config import settings
from src.database import AsyncSessionLocal
from src.models import Game, GameAsin
from src.scrapers import amazon_product, amazon_wishlist


async def origin(items: list[dict]) -> None:
    for i in items:
        p = await amazon_product.fetch_product(i["asin"])
        if not p:
            print(f"??        {i['asin']}  {(i['title'] or '')[:55]}  (page failed)")
            continue
        tag = {True: "IMPORTED", False: "national", None: "no offer"}[p["imported"]]
        price = f"R$ {p['price_brl']:.2f}" if p["price_brl"] else "-"
        print(f"{tag:9} {i['asin']}  {(i['title'] or '')[:55]:55}  {price:>11}  {p['seller']}")


async def main(apply: bool, only: str | None, link: list[str] | None, show_origin: bool = False) -> None:
    if link:
        game = await services.link_asin_manually(link[0], link[1])
        print(f"linked {link[0]} -> {game.title} ({game.ludopedia_id})" if game else "link failed")
        return
    items = await amazon_wishlist.scrape_wishlists(settings.wishlist_urls)
    if show_origin:
        await origin([i for i in items if not only or i["asin"] == only])
        return
    async with AsyncSessionLocal() as s:
        known = set((await s.execute(select(Game.asin).where(Game.asin.isnot(None)))).scalars())
        known |= set((await s.execute(select(GameAsin.asin))).scalars())
    todo = [i for i in items if i["asin"] not in known and i.get("title")
            and (not only or i["asin"] == only)]
    print(f"{len(items)} on wishlist, {len(todo)} unlinked\n")
    if apply:
        res = await services.match_new_wishlist_asins(todo)
        print(res)
        return
    for i in todo:
        try:
            r = await asin_matcher.match(i["title"])
        except Exception as e:
            r = {"status": "error", "candidate": None, "detail": repr(e)[:80]}
        c = r["candidate"]
        got = f"{c['nm_jogo']} ({c['id_jogo']})" if c else "-"
        print(f"{r['status']:9} {i['asin']}  {i['title'][:60]}\n          -> {got}  [{r['detail']}]")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--asin")
    ap.add_argument("--origin", action="store_true")
    ap.add_argument("--link", nargs=2, metavar=("ASIN", "LUDOPEDIA_URL"))
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("scrapling").setLevel(logging.ERROR)
    asyncio.run(main(args.apply, args.asin, args.link, args.origin))
