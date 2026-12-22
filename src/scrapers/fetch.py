"""Shared tiered fetch helper for HTML scrapers.

Tier 1 is a plain HTTP request impersonating a real browser's TLS/JA3
fingerprint (via curl_cffi) — cheap and fast, and often enough to get past
naive bot detection that blocks bare httpx requests. Tier 2 is a full
Playwright-driven stealth browser (fingerprint spoofing, Cloudflare
challenge solving) for sites that block tier 1 outright.

This module only handles the fetch layer. It does not decide "the page
loaded but had zero matching items" — that's DOM-shape-specific and belongs
to each scraper, which should parse tier 1's result first and call
fetch(url, force_stealth=True) for one retry if it got nothing.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from urllib.parse import urlparse

from scrapling.engines.toolbelt.custom import Response
from scrapling.fetchers import AsyncFetcher, StealthyFetcher

from src.scrapers import adaptive  # noqa: F401 - side effect: configures shared adaptive storage

logger = logging.getLogger(__name__)

BLOCK_STATUS_CODES = {403, 503}
RATE_LIMIT_STATUS = 429
# 429 = "slow down", not "you're blocked": back off and retry tier-1, never escalate
# to the stealth browser to get around it.
RATE_LIMIT_RETRIES = 3
RATE_LIMIT_BACKOFF_S = 15

# Politeness: min seconds between request starts per host, shared by all concurrent
# callers (bulk export runs several games at once).
MIN_INTERVAL_S = {"ludopedia.com.br": 1.0, "amazon.com.br": 1.0}
# Tray stores (src.scrapers.tray): undocumented JSON API, be polite
TRAY_HOSTS = {"acrosstheboard.com.br", "alquimistasdosjogos.com.br", "engenhodejogos.com.br",
              "masmorra.com.br", "mosaicoloja.com.br", "placegames.com.br", "playeasy.com.br", "tabulerio.com.br",
              "tavernareal.com"}  # keep in sync with tray.STORES
NUVEMSHOP_HOSTS = {"caixinhaboardgames.com.br", "labordo.com.br", "ludostation.com.br",
                   "mundodosjogos.com.br", "toysforfans.com.br"}  # keep in sync with nuvemshop.STORES
MIN_INTERVAL_S.update({h: 1.0 for h in TRAY_HOSTS | NUVEMSHOP_HOSTS})
_host_locks: dict[str, asyncio.Lock] = {}
_host_last: dict[str, float] = {}


# Hosts where a block (403/503, e.g. a Cloudflare challenge) is respected: no
# stealth-browser fallback. Ludopedia challenges datacenter IPs (GitHub Actions,
# 2026-12-18) and its ToS cl. 19.2 needs express authorization for DB
# reproduction; until they answer the Phase 0 email we take no for an answer.
NO_STEALTH_HOSTS = {"ludopedia.com.br"} | TRAY_HOSTS | NUVEMSHOP_HOSTS
# After this many consecutive blocks, stop requesting the host for the rest of
# the process instead of knocking on every game's page.
BLOCK_TRIP_THRESHOLD = 5
_host_blocks: dict[str, int] = {}


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def host_blocked(url: str) -> bool:
    return _host_blocks.get(_host(url), 0) >= BLOCK_TRIP_THRESHOLD


def _record_block(url: str) -> None:
    host = _host(url)
    _host_blocks[host] = _host_blocks.get(host, 0) + 1
    if _host_blocks[host] == BLOCK_TRIP_THRESHOLD:
        logger.warning("%s blocked %d times in a row; skipping it for the rest of this run",
                       host, BLOCK_TRIP_THRESHOLD)


async def _throttle(url: str) -> None:
    host = _host(url)
    interval = MIN_INTERVAL_S.get(host)
    if not interval:
        return
    lock = _host_locks.setdefault(host, asyncio.Lock())
    async with lock:
        wait = _host_last.get(host, 0) + interval - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _host_last[host] = time.monotonic()


@dataclass
class FetchResult:
    page: Response
    tier: str  # "http" | "stealth"


async def fetch(
    url: str,
    *,
    force_stealth: bool = False,
    headers: dict | None = None,
    timeout: int = 20,
) -> FetchResult | None:
    """Tier-1 impersonated HTTP fetch, falling back to tier-2 headless browser
    when tier-1 errors or is blocked, or force_stealth is set. Never solves
    Cloudflare challenges, and never uses tier 2 for NO_STEALTH_HOSTS.
    Returns None if the applicable tiers fail or the host is blocked.
    """
    no_stealth = _host(url) in NO_STEALTH_HOSTS
    if host_blocked(url):
        return None
    if force_stealth and no_stealth:
        return None
    if not force_stealth:
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            await _throttle(url)
            try:
                page = await AsyncFetcher.get(
                    url,
                    impersonate="chrome",
                    stealthy_headers=True,
                    headers=headers,
                    timeout=timeout,
                    retries=1,
                )
            except Exception as e:
                if no_stealth:
                    logger.warning("Tier-1 fetch failed for %s: %s", url, e)
                    return None
                logger.warning("Tier-1 fetch failed for %s: %s, falling back to stealth", url, e)
                break
            if page.status == RATE_LIMIT_STATUS:
                if attempt == RATE_LIMIT_RETRIES:
                    logger.warning("Rate limited (429) for %s after %d retries; giving up", url, attempt)
                    return None
                delay = RATE_LIMIT_BACKOFF_S * (attempt + 1)
                logger.info("Rate limited (429) for %s, backing off %ds", url, delay)
                await asyncio.sleep(delay)
                continue
            if page.status not in BLOCK_STATUS_CODES:
                _host_blocks[_host(url)] = 0
                return FetchResult(page=page, tier="http")
            if no_stealth:
                logger.warning("Blocked (status %s) for %s; respecting it", page.status, url)
                _record_block(url)
                return None
            logger.warning("Tier-1 fetch blocked (status %s) for %s, falling back to stealth", page.status, url)
            break

    await _throttle(url)
    try:
        page = await StealthyFetcher.async_fetch(
            url,
            headless=True,
            network_idle=True,
            solve_cloudflare=False,
            timeout=timeout * 1000,
        )
        return FetchResult(page=page, tier="stealth")
    except Exception as e:
        logger.error("Tier-2 stealth fetch failed for %s: %s", url, e)
        return None
