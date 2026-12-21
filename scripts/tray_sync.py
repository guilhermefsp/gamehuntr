"""Tray store sync. Dry run by default (fetch + match, prints, saves nothing).
--apply: save matches, EANs, prices. --limit N: max Haiku matches (default 20 dry,
unlimited apply). --budget-min M: Haiku time budget. --store NAME: one store."""
import argparse
import asyncio
import json
import logging

from src.jobs import tray_sync
from src.scrapers import tray


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--budget-min", type=float, default=600)
    ap.add_argument("--store")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stores = [s for s in tray.STORES if not a.store or s["name"].lower() == a.store.lower()]
    limit = a.limit if a.limit is not None else (None if a.apply else 20)
    r = asyncio.run(tray_sync.sync(match_budget_s=a.budget_min * 60, match_limit=limit,
                                   apply=a.apply, stores=stores))
    print(json.dumps(r, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
