"""Static game list for the site (shop-guil repo): Ludopedia top-ranked games with an
in-stock price, best store offer, Amazon affiliate link, categories, publishers.
Run by hand; the site isn't kept live.

Usage: uv run python scripts/export_site.py OUT_DIR [--top 100] [--pages 6]
Writes OUT_DIR/games.json + OUT_DIR/data.js (window.GAMES = ...).
"""
import argparse
import asyncio
import json
import logging
import re
from datetime import date
from pathlib import Path

from sqlalchemy import text

from src.config import settings
from src.database import AsyncSessionLocal
from src.scrapers import fetch, ludopedia
from src.scrapers.ludopedia_ranking import get_ranking

logging.basicConfig(level=logging.WARNING)
log = logging.getLogger("export_site")

# In-stock offers per game; Ludopedia C2C (player listings) only as price reference
OFFERS_SQL = text("""
    select l.game_id, s.name, l.url, l.price_brl
    from listings l join stores s on s.id = l.store_id
    where l.in_stock and l.price_brl is not null and l.game_id = any(:ids)
    order by l.game_id, l.price_brl
""")
GAMES_SQL = text("""
    select ludopedia_id, title, thumbnail, ludopedia_link, min_players, max_players,
           duration, bgg_rating, bgg_weight
    from games where ludopedia_id = any(:ids)
""")
PUB_RE = re.compile(r'\{"nome":"([^"]+)","url":"[^"]*?/editora/[^"]*","nacional":(true|false)\}')


def amazon_link(url: str) -> str:
    tag = settings.amazon_partner_tag or "guilhermefsp-20"
    if "amazon." in url and "tag=" not in url:
        url += ("&" if "?" in url else "?") + f"tag={tag}"
    return url


async def publishers(link: str) -> list[str]:
    """National publishers first, from the JSON embedded in the game page."""
    r = await fetch.fetch(link)
    if not r:
        return []
    found = PUB_RE.findall(r.page.html_content)
    nat = [n for n, nac in found if nac == "true"]
    return list(dict.fromkeys(nat or [n for n, _ in found][:2]))


async def main(out: Path, top: int, pages: int) -> None:
    ranking = await get_ranking(pages=pages)
    ids = [e["ludopedia_id"] for e in ranking]
    async with AsyncSessionLocal() as s:
        offers: dict[int, list] = {}
        for gid, store, url, price in (await s.execute(OFFERS_SQL, {"ids": ids})).all():
            offers.setdefault(gid, []).append((store, url, float(price)))
        games = {r.ludopedia_id: r for r in (await s.execute(GAMES_SQL, {"ids": ids})).all()}

    rows = []
    for e in ranking:
        gid = e["ludopedia_id"]
        g = games.get(gid)
        if not g or gid not in offers:
            continue
        prices = sorted(o[2] for o in offers[gid])
        median = prices[len(prices) // 2]
        # drop mismatched listings (sleeves, expansions) priced far below the rest
        ok = [o for o in offers[gid] if not o[0].startswith("Ludopedia") and o[2] >= median * 0.6 and o[2] >= 30]
        if not ok:
            continue
        best = ok[0]
        amz = next((o for o in ok if o[0].startswith("Amazon")), None)
        try:
            info = await ludopedia.get_game(gid)
        except Exception as ex:
            log.warning("ludopedia api %s: %s", gid, ex)
            info = {}
        link = g.ludopedia_link or info.get("link")
        pubs = await publishers(link) if link else []
        rows.append({
            "id": gid,
            "rank": e["rank"],
            "title": g.title,
            "thumb": (g.thumbnail or info.get("thumb") or "").replace("_t.jpg", "_m.jpg"),
            "ludopedia": link,
            "players": [g.min_players or info.get("qt_jogadores_min"), g.max_players or info.get("qt_jogadores_max")],
            "minutes": g.duration or info.get("vl_tempo_jogo"),
            "rating": float(g.bgg_rating) if g.bgg_rating else None,
            "weight": float(g.bgg_weight) if g.bgg_weight else None,
            "categories": [c["nm_categoria"] for c in info.get("categorias", [])],
            "publishers": pubs,
            "best": {"store": best[0], "url": amazon_link(best[1]), "price": best[2]},
            "amazon": {"url": amazon_link(amz[1]), "price": amz[2]} if amz else None,
            "stores": len({o[0] for o in ok}),
        })
        print(f"{len(rows):3} #{e['rank']:<4} {g.title[:40]:40} R$ {best[2]:8.2f} {best[0]:22} {', '.join(pubs)}")
        if len(rows) >= top:
            break

    out.mkdir(parents=True, exist_ok=True)
    payload = {"updated": date.today().isoformat(), "games": rows}
    (out / "games.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1))
    (out / "data.js").write_text("window.GAMES = " + json.dumps(payload, ensure_ascii=False) + ";\n")
    print(f"wrote {len(rows)} games -> {out}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--top", type=int, default=100)
    p.add_argument("--pages", type=int, default=6)
    a = p.parse_args()
    asyncio.run(main(a.out, a.top, a.pages))
