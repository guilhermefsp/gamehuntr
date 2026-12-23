"""Store catalog sync: fetch | match | all (default). Dry run unless --apply; see --help.
In GitHub Actions, writes pending=N (products left for Haiku) to $GITHUB_OUTPUT."""
import argparse
import asyncio
import json
import logging
import os

from src.jobs import store_review, store_sync
from src.scrapers import stores as registry


async def manual(a) -> None:
    if a.review:
        for r in await store_review.review():
            pick = f" -> haiku: {r.game_id}" if r.status == "conflict" else ""
            print(f"{r.status:9} {r.key:40} {(r.title or '')[:60]:60} {r.detail or ''}{pick}")
    elif a.matches:
        for st, mb, pname, title, gid, price, stock, key in await store_review.list_matches(a.store, a.by):
            flag = "" if stock else " (esgotado)"
            print(f"{st[:12]:12} {mb or '?':7} {(pname or '?')[:50]:50} -> {title[:40]:40} R$ {price}{flag}  {key}")
    elif a.recheck_errors:
        print(await store_review.recheck_errors())
    elif a.link:
        g = await store_review.link_manually(*a.link)
        print(f"linked {a.link[0]} -> {g.title} ({g.ludopedia_id})" if g else "game not found")
    elif a.ignore:
        await store_review.ignore(a.ignore)
        print(f"ignored {a.ignore}")
    elif a.retry:
        await store_review.retry(a.retry)
        print(f"will retry {a.retry}")


async def sync_stores(a, stores) -> dict:
    """-> {"fetch": result, "match": result}, phases picked by a.mode."""
    out = {}
    catalogs = None
    if a.mode in ("fetch", "all"):
        catalogs = await store_sync.fetch_catalogs(stores)
        out["fetch"] = await store_sync.fetch(apply=a.apply, catalogs=catalogs)
    if a.mode in ("match", "all"):
        limit = a.limit if a.limit is not None else (None if a.apply else 20)
        # all: reuse the catalogs just fetched (a dry fetch saves none to reload)
        out["match"] = await store_sync.match(match_budget_s=a.budget_min * 60, match_limit=limit,
                                              apply=a.apply, stores=stores, catalogs=catalogs)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", choices=["fetch", "match", "all"], default="all")
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--limit", type=int, help="max Haiku matches (default 20 dry, none with --apply)")
    ap.add_argument("--budget-min", type=float, default=10, help="Haiku time budget, minutes")
    ap.add_argument("--store", help="one store, by name")
    ap.add_argument("--review", action="store_true", help="list conflict/no_match/not_game/error")
    ap.add_argument("--matches", action="store_true", help="product -> game, filter with --store/--by")
    ap.add_argument("--by", choices=["ean", "title", "haiku", "manual"])
    ap.add_argument("--link", nargs=2, metavar=("KEY", "LUDOPEDIA_URL"))
    ap.add_argument("--ignore", metavar="KEY", help="not a game")
    ap.add_argument("--retry", metavar="KEY", help="Haiku again next match")
    ap.add_argument("--recheck-errors", action="store_true")
    a = ap.parse_args()
    if a.review or a.matches or a.recheck_errors or a.link or a.ignore or a.retry:
        asyncio.run(manual(a))
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stores = [s for s in registry.STORES if not a.store or s["name"].lower() == a.store.lower()]
    results = asyncio.run(sync_stores(a, stores))
    print(json.dumps(results, indent=2, ensure_ascii=False))
    if (gh_output := os.environ.get("GITHUB_OUTPUT")) and a.apply:
        final = results.get("match") or results["fetch"]
        with open(gh_output, "a") as f:
            f.write(f"pending={final['left']}\n")


if __name__ == "__main__":
    main()
