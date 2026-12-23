import asyncio
import re
import time

import httpx

from src.config import settings

BASE_URL = "https://ludopedia.com.br/api/v1"

# Batch jobs set these (bot keeps 0: no pacing, no long waits). Too many calls ->
# 429 "temporary_ban ... Tente novamente em N segundos".
MIN_INTERVAL = 0.0  # seconds between calls, process-wide
MAX_BAN_WAIT = 0.0  # wait out a ban up to this many seconds, then retry
_lock = asyncio.Lock()
_last = 0.0


def _headers() -> dict:
    return {"Authorization": f"Bearer {settings.ludopedia_access_token}"}


async def _get(path: str, params: dict | None = None) -> httpx.Response:
    global _last
    for _ in range(3):
        async with _lock:
            await asyncio.sleep(max(0.0, _last + MIN_INTERVAL - time.monotonic()))
            _last = time.monotonic()
        async with httpx.AsyncClient() as client:
            r = await client.get(f"{BASE_URL}{path}", params=params, headers=_headers())
        m = r.status_code == 429 and re.search(r"em (\d+) segundos", r.text)
        if not m or int(m.group(1)) > MAX_BAN_WAIT:
            break
        async with _lock:  # hold everyone during the ban
            await asyncio.sleep(int(m.group(1)) + 5)
    r.raise_for_status()
    return r


async def search_games(query: str, rows: int = 5, tp_jogo: str = "b") -> list[dict]:
    """tp_jogo: "b" base games, "e" expansions."""
    r = await _get("/jogos", {"search": query, "tp_jogo": tp_jogo, "rows": rows})
    return r.json().get("jogos", [])


async def get_game(ludopedia_id: int) -> dict:
    r = await _get(f"/jogos/{ludopedia_id}")
    return r.json()
