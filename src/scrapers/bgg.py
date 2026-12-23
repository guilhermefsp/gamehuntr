import asyncio
import logging
import re
import time
from xml.etree import ElementTree as ET

import httpx

from src.config import settings
from src.names import norm

logger = logging.getLogger(__name__)

BASE_URL = "https://boardgamegeek.com/xmlapi2"

_MAX_RETRIES = 3
_RETRY_DELAY = 2.0
MIN_INTERVAL = 0.0  # seconds between calls, process-wide; batch jobs set it (429 otherwise)
_lock = asyncio.Lock()
_last = 0.0


def _headers() -> dict:
    return {"Authorization": f"Bearer {settings.bgg_api_token}"}


async def _get_with_retry(path: str, params: dict) -> ET.Element | None:
    """GET an XML API2 endpoint, retrying on BGG's 202 'please wait, building cache' response.
    Applies to both /search and /thing, not just /collection — confirmed both can return 202."""
    async with httpx.AsyncClient(timeout=15, headers=_headers()) as client:
        global _last
        for attempt in range(_MAX_RETRIES + (3 if MIN_INTERVAL else 0)):
            async with _lock:
                await asyncio.sleep(max(0.0, _last + MIN_INTERVAL - time.monotonic()))
                _last = time.monotonic()
            r = await client.get(f"{BASE_URL}/{path}", params=params)
            if r.status_code in (202, 429):  # 429: rate limited
                await asyncio.sleep(_RETRY_DELAY * (attempt + 1))
                continue
            r.raise_for_status()
            return ET.fromstring(r.text)
    logger.warning("BGG %s still not ready after %d retries", path, _MAX_RETRIES)
    return None


def _int(item: ET.Element, tag: str) -> int | None:
    el = item.find(tag)
    val = el.get("value") if el is not None else None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


TYPES = "boardgame,boardgameexpansion,boardgameaccessory"


async def find_id(names: list[str | None], year: int | None) -> int | None:
    """Strict link: the one BGG item (any type) named like one of these names (original,
    then national title; accents/case/punctuation ignored) with the same publication
    year, else year ±1 (Ludopedia and BGG often differ by one). Else None."""
    if not settings.bgg_api_token or not year:
        return None
    for name in dict.fromkeys(n.strip() for n in names if n and n.strip()):
        root = await _get_with_retry("search", {"query": re.sub(r"[^\w]+", " ", name).strip(), "type": TYPES})
        want = norm(name)
        years = {}  # id -> year, items whose name matches
        for it in (root.findall("item") if root is not None else []):
            if any(norm(n.get("value")) == want for n in it.findall("name")):
                years[int(it.get("id"))] = _int(it, "yearpublished")
        for tol in (0, 1):
            ids = {i for i, y in years.items() if y is not None and abs(y - year) <= tol}
            if len(ids) == 1:
                return ids.pop()
            if ids:  # several items fit: ambiguous
                return None
    return None


async def get_game_details(bgg_id: int) -> dict | None:
    """Fetch /thing?id=X&stats=1, return rating/weight/player-count metadata or None.
    type: boardgame|boardgameexpansion|boardgameaccessory; parents: [(bgg_id, name)]
    of the game(s) an expansion/accessory is for (inbound links)."""
    if not settings.bgg_api_token:
        return None
    root = await _get_with_retry("thing", {"id": bgg_id, "stats": 1})
    if root is None:
        return None
    item = root.find("item")
    if item is None:
        return None

    name_el = item.find("name")
    title = name_el.get("value") if name_el is not None else None

    rating = None
    weight = None
    ratings_el = item.find("statistics/ratings")
    if ratings_el is not None:
        bayes_el = ratings_el.find("bayesaverage")
        avg_el = ratings_el.find("average")
        # BGG returns literal "0" (not absent) for unranked games — fall back to
        # the raw average in that case rather than silently storing a 0.00 rating.
        bayes = float(bayes_el.get("value")) if bayes_el is not None else 0.0
        if bayes > 0:
            rating = bayes
        elif avg_el is not None:
            rating = float(avg_el.get("value"))

        weight_el = ratings_el.find("averageweight")
        weight = float(weight_el.get("value")) if weight_el is not None else None

    parents = [(int(l.get("id")), l.get("value")) for l in item.findall("link")
               if l.get("inbound") == "true" and l.get("type") in ("boardgameexpansion", "boardgameaccessory")]
    return {
        "bgg_id": bgg_id,
        "title": title,
        "type": item.get("type"),
        "parents": parents,
        "rating": rating,
        "weight": weight,
        "min_players": _int(item, "minplayers"),
        "max_players": _int(item, "maxplayers"),
        "playing_time": _int(item, "playingtime"),
    }
