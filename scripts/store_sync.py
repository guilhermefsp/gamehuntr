"""Store catalog sync (Tray + Nuvemshop): `fetch` (catalogs, no Haiku), `match` (Haiku on
leftovers of the saved catalogs), `all` (both; default). Dry run unless --apply.
--limit N: max Haiku matches (default 20 dry, unlimited apply). --budget-min M: Haiku time budget.
--store NAME: one store. Review: --review (no_match/not_game/error list), --matches [--store S]
[--by ean|title|haiku|manual] (product -> game), --link KEY LUDOPEDIA_URL, --ignore KEY
(not a game), --retry KEY (Haiku again next match), --recheck-errors.
In GitHub Actions, writes pending=N (products left for Haiku) to $GITHUB_OUTPUT."""
import argparse
import asyncio
import json
import logging
import os

from src.jobs import store_sync
from src.scrapers import stores as registry


async def manual(a) -> None:
    if a.review:
        for r in await store_sync.review():
            pick = f" -> haiku: {r.game_id}" if r.status == "conflict" else ""
            print(f"{r.status:9} {r.key:40} {(r.title or '')[:60]:60} {r.detail or ''}{pick}")
    elif a.matches:
        for st, mb, pname, title, gid, price, stock, key in await store_sync.list_matches(a.store, a.by):
            flag = "" if stock else " (esgotado)"
            print(f"{st[:12]:12} {mb or '?':7} {(pname or '?')[:50]:50} -> {title[:40]:40} R$ {price}{flag}  {key}")
    elif a.recheck_errors:
        print(await store_sync.recheck_errors())
    elif a.link:
        g = await store_sync.link_manually(*a.link)
        print(f"linked {a.link[0]} -> {g.title} ({g.ludopedia_id})" if g else "game not found")
    elif a.ignore:
        await store_sync.ignore(a.ignore)
        print(f"ignored {a.ignore}")
    elif a.retry:
        await store_sync.retry(a.retry)
        print(f"will retry {a.retry}")


async def run(a, stores) -> dict:
    out = {}
    if a.mode in ("fetch", "all"):
        out["fetch"] = await store_sync.fetch(apply=a.apply, stores=stores)
    if a.mode in ("match", "all"):
        limit = a.limit if a.limit is not None else (None if a.apply else 20)
        out["match"] = await store_sync.match(match_budget_s=a.budget_min * 60, match_limit=limit,
                                              apply=a.apply, stores=stores)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", choices=["fetch", "match", "all"], default="all")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--budget-min", type=float, default=10)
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
    r = asyncio.run(run(a, stores))
    print(json.dumps(r, indent=2, ensure_ascii=False))
    if (gh := os.environ.get("GITHUB_OUTPUT")) and a.apply:
        last = r.get("match") or r["fetch"]
        with open(gh, "a") as f:
            f.write(f"pending={last.get('left', last['pending'])}\n")


if __name__ == "__main__":
    main()
