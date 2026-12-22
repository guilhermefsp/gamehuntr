"""Store catalog sync (Tray + Nuvemshop). Dry run by default (fetch + match, prints, saves nothing).
--apply: save matches, EANs, prices. --limit N: max Haiku matches (default 20 dry,
unlimited apply). --budget-min M: Haiku time budget. --store NAME: one store.
Review: --review (no_match/not_game/error list), --matches [--store S] [--by
ean|title|haiku|manual] (product -> game), --link KEY LUDOPEDIA_URL,
--ignore KEY (not a game), --retry KEY (Haiku again next run), --recheck-errors."""
import argparse
import asyncio
import json
import logging

from src.jobs import tray_sync
from src.scrapers import stores as registry


async def manual(a) -> None:
    if a.review:
        for r in await tray_sync.review():
            pick = f" -> haiku: {r.game_id}" if r.status == "conflict" else ""
            print(f"{r.status:9} {r.key:40} {(r.title or '')[:60]:60} {r.detail or ''}{pick}")
    elif a.matches:
        for st, mb, pname, title, gid, price, stock, key in await tray_sync.list_matches(a.store, a.by):
            flag = "" if stock else " (esgotado)"
            print(f"{st[:12]:12} {mb or '?':7} {(pname or '?')[:50]:50} -> {title[:40]:40} R$ {price}{flag}  {key}")
    elif a.recheck_errors:
        print(await tray_sync.recheck_errors())
    elif a.link:
        g = await tray_sync.link_manually(*a.link)
        print(f"linked {a.link[0]} -> {g.title} ({g.ludopedia_id})" if g else "game not found")
    elif a.ignore:
        await tray_sync.ignore(a.ignore)
        print(f"ignored {a.ignore}")
    elif a.retry:
        await tray_sync.retry(a.retry)
        print(f"will retry {a.retry}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--budget-min", type=float, default=600)
    ap.add_argument("--store")
    ap.add_argument("--review", action="store_true")
    ap.add_argument("--matches", action="store_true")
    ap.add_argument("--by", choices=["ean", "title", "haiku", "manual"])
    ap.add_argument("--link", nargs=2, metavar=("KEY", "LUDOPEDIA_URL"))
    ap.add_argument("--ignore", metavar="KEY")
    ap.add_argument("--retry", metavar="KEY")
    ap.add_argument("--recheck-errors", action="store_true")
    a = ap.parse_args()
    if a.review or a.matches or a.recheck_errors or a.link or a.ignore or a.retry:
        asyncio.run(manual(a))
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stores = [s for s in registry.STORES if not a.store or s["name"].lower() == a.store.lower()]
    limit = a.limit if a.limit is not None else (None if a.apply else 20)
    r = asyncio.run(tray_sync.sync(match_budget_s=a.budget_min * 60, match_limit=limit,
                                   apply=a.apply, stores=stores))
    print(json.dumps(r, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
