"""Enrich games (src/jobs/enrich_games.py). Dry run by default: prints results, no writes.
--apply: write (games with enriched_at None). --limit N, --concurrency C, --budget-min M.
--measure N: dry run on N games that already have a bgg_id; compares old vs strict link."""
import argparse
import asyncio
import json
import logging
from collections import Counter

from src.jobs import enrich_games


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--budget-min", type=float)
    ap.add_argument("--measure", type=int, metavar="N")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    limit = a.measure or a.limit if a.measure or a.apply else (a.limit or 20)
    r = asyncio.run(enrich_games.run(limit=limit, concurrency=a.concurrency, apply=a.apply and not a.measure,
                                     linked_sample=bool(a.measure), budget_s=a.budget_min and a.budget_min * 60))
    if a.measure:
        rs = r["results"]
        c = Counter("igual" if x["bgg_id"] == x["old_bgg_id"] else "sem link" if not x["bgg_id"] else "diferente" for x in rs)
        print(json.dumps({"total": len(rs), "errors": r["errors"], **c}, ensure_ascii=False))
        for x in rs:
            if x["bgg_id"] != x["old_bgg_id"]:
                print(f'{x["title"][:40]:40} | {str(x["original_title"])[:35]:35} | old {x["old_bgg_id"]} -> {x["bgg_id"]}')
    else:
        print(json.dumps({k: v for k, v in r.items() if k != "results"} if a.apply else r, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
