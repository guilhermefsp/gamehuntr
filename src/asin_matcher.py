"""Match a store product (Amazon ASIN, Tray store item) by its title to a Ludopedia game.

Amazon titles carry publisher, player count, age, marketing text ("MeepleBR, Ito,
Party Game Cooperativo, ..."), so neither our DB nor Ludopedia's search finds them.
Flow, once per ASIN (result cached in asin_lookups; Game.asin used afterwards):
  1. Haiku extracts search terms from the title
  2. Ludopedia API search on each term -> candidate list
  3. Haiku picks one candidate id, or none
The pick is constrained to real candidate ids, so a hallucinated id is discarded.
"""
import asyncio
import html
import logging
import re
from typing import Literal

import anthropic
import httpx
from pydantic import BaseModel, Field

from src.config import settings
from src.names import norm as _norm
from src.scrapers import fetch, ludopedia

logger = logging.getLogger(__name__)

MODEL = "claude-haiku-5-5"
MAX_CANDIDATES = 12
SEARCH_PAUSE_S = 1.5  # Ludopedia API returns 429 on bursts


async def _search(term: str, tp_jogo: str) -> list[dict]:
    """Throttled Ludopedia search; backs off on 429 (Retry-After or 20s, 3 tries)."""
    for attempt in range(3):
        await asyncio.sleep(SEARCH_PAUSE_S)
        try:
            return await ludopedia.search_games(term, rows=5, tp_jogo=tp_jogo)
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 429 or attempt == 2:
                raise
            wait = float(e.response.headers.get("Retry-After") or 20)
            logger.info("Ludopedia 429, waiting %.0fs", wait)
            await asyncio.sleep(wait)
    return []

_client: anthropic.AsyncAnthropic | None = None


def is_available() -> bool:
    return bool(settings.anthropic_api_key)


def _get_client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    return _client


class Extraction(BaseModel):
    is_board_game: bool = Field(
        description="True for any tabletop game: hobby, party, card, dice, and mass-market "
        "family games (Estrela, Grow, Hasbro: Detetive, Banco Imobiliário, War), "
        "including ones with a companion app. False only for toys, electronic/handheld "
        "games, puzzles, RPG books, accessories (see is_accessory)."
    )
    is_accessory: bool = Field(
        description="True for an add-on that is not itself a game: sleeves, inserts/organizers, "
        "3D tokens ('3Ds'), upgrade/component kits, dashboards, playmats, metal coins, "
        "brindes (freebies). False for real expansions and promo packs listed as games, "
        "and for a game sold with a bonus (game + metal coins/sleeves): that is the game."
    )
    is_expansion: bool
    search_terms: list[str] = Field(
        description="1-3 game-name queries, most likely first: Brazilian title as printed, "
        "then original/English title if known. Expansions: include base game name. "
        "Accessories: the game the accessory is for. "
        "Name only: no publisher, player count, age, edition marketing."
    )


class Pick(BaseModel):
    ludopedia_id: int | None = Field(description="id of the matching candidate, or null if none matches")
    confidence: Literal["high", "low"]
    reason: str = Field(description="max 15 words")


_EXTRACT_SYSTEM = (
    "You extract board game names from Brazilian store product titles (Amazon, hobby "
    "game shops) so they can be "
    "searched on Ludopedia (Brazilian board game database). Titles mix publisher "
    "names (MeepleBR, Galápagos, Devir, Asmodee, Grok, PaperGames...), player counts, "
    "ages and marketing text; drop all of that."
)

_ACCESSORY_PICK_SYSTEM = (
    "The product is an accessory (sleeves, insert, 3D tokens, kit, brinde...) for a "
    "board game. Choose the Ludopedia candidate it is made for: the base game, not an "
    "entry for the accessory itself (Ludopedia lists some accessories as expansions). "
    "If unclear, return null."
)

_PICK_SYSTEM = (
    "You match a Brazilian store product to one entry of the Ludopedia board game "
    "database. Choose the candidate that is the same game as the product. A base game "
    "and its expansion are different games; pick the expansion entry only if the "
    "product is that expansion. Different editions of the same game (2nd edition, "
    "deluxe) count as the same game unless Ludopedia lists that edition separately "
    "and a candidate is it. Each candidate is labeled base game or expansion by "
    "Ludopedia; trust that label (a base game's full title can have a subtitle). A "
    "promo pack or bundle (base + expansion) is not the base game alone. If no "
    "candidate is the product, return null. Prefer null over a guess."
)


async def _parse(system: str, user: str, schema: type[BaseModel]) -> BaseModel | None:
    resp = await _get_client().messages.parse(
        model=MODEL,
        max_tokens=2048,
        output_config={"effort": "low"},
        system=system,
        messages=[{"role": "user", "content": user}],
        output_format=schema,
    )
    if resp.stop_reason == "refusal":
        logger.warning("Haiku refused: %s", resp.stop_details)
        return None
    return resp.parsed_output


_SEP_RE = re.compile(r":|\s[-–—]\s")
# Game page header: <p class="ludo-fh-expande">Expansão de <a href=".../jogo/wroth">Wroth</a></p>
_BASE_LINK_RE = re.compile(r'ludo-fh-expande">[^<]*<a href="https://ludopedia\.com\.br/jogo/([\w-]+)"[^>]*>([^<]+)</a>')


async def base_from_page(link: str | None) -> dict | None:
    """Base game named on the expansion's Ludopedia page (the API lacks it)."""
    res = await fetch.fetch(link) if link else None
    if not res:
        return None
    body = res.page.body if isinstance(res.page.body, str) else res.page.body.decode("utf-8", "replace")
    m = _BASE_LINK_RE.search(body)
    if not m:
        return None
    slug, name = m.group(1).lower(), html.unescape(m.group(2))
    for term in (name, slug.replace("-", " ")):
        for tp in ("b", "e"):  # a base can itself be an expansion
            for r in await _search(term, tp):
                if (r.get("link") or "").rstrip("/").lower().split("/")[-1] == slug:
                    return {**r, "_type": "base game" if tp == "b" else "expansion"}
    return None


async def base_from_name(exp: dict, candidates: dict[int, dict] | None = None) -> dict | None:
    """Base by name ("Base: Expansion"): a prefix before ':' or ' – ' (longest first) equal
    to a base game's nm_jogo/nm_original, among candidates, then via Ludopedia search."""
    for name in (exp.get("nm_jogo"), exp.get("nm_original")):
        for m in reversed(list(_SEP_RE.finditer(name or ""))):
            prefix = name[:m.start()].strip()
            want = _norm(prefix)
            hit = lambda pool: next((c for c in pool if want in (_norm(c["nm_jogo"]), _norm(c.get("nm_original")))), None)
            base = hit(c for c in (candidates or {}).values() if c["_type"] == "base game")
            if base is None:
                base = hit({**r, "_type": "base game"} for r in await _search(prefix, "b"))
            if base:
                return base
    return None


async def find_base(exp: dict, candidates: dict[int, dict] | None = None) -> dict | None:
    """Base game of a Ludopedia expansion: its page's "Expansão de" link, else by name."""
    try:
        if base := await base_from_page(exp.get("link")):
            return base
    except Exception as e:
        logger.warning("Base page lookup failed for %s: %s", exp.get("link"), e)
    return await base_from_name(exp, candidates)


async def match(title: str, source: str = "Amazon") -> dict:
    """-> {"status": "matched"|"accessory"|"no_match"|"not_game", "candidate": dict|None,
           "detail": str}. accessory: candidate = the game it is for (may be None).
    Raises on API errors (caller records status=error)."""
    ext = await _parse(_EXTRACT_SYSTEM, f"{source} title: {title}", Extraction)
    if ext is None:
        return {"status": "no_match", "candidate": None, "detail": "extract refused"}
    accessory = ext.is_accessory
    if not ext.is_board_game and not accessory:
        return {"status": "not_game", "candidate": None, "detail": "not a board game"}

    # Ludopedia search filters by type; expansions are invisible to a base search.
    # Search the likely type first, the other one too (Haiku can misjudge).
    types = ["e", "b"] if ext.is_expansion and not accessory else ["b", "e"]
    candidates: dict[int, dict] = {}
    # Next term only if earlier ones found nothing (saves API calls)
    for term in ext.search_terms[:3]:
        for tp in types:
            for r in await _search(term, tp):
                candidates.setdefault(r["id_jogo"], {**r, "_type": "expansion" if tp == "e" else "base game"})
        if candidates:
            break
    if not candidates:
        return {"status": "accessory" if accessory else "no_match", "candidate": None,
                "detail": f"no Ludopedia results for {ext.search_terms}"}

    lines = "\n".join(
        f"- id={c['id_jogo']} | {c['_type']} | {c['nm_jogo']} | original: {c.get('nm_original') or '-'} | {c.get('ano_publicacao') or '-'}"
        for c in list(candidates.values())[:MAX_CANDIDATES]
    )
    pick = await _parse(
        _ACCESSORY_PICK_SYSTEM if accessory else _PICK_SYSTEM,
        f"{source} title: {title}\nExpansion: {ext.is_expansion}\n\nLudopedia candidates:\n{lines}",
        Pick,
    )
    miss = "accessory" if accessory else "no_match"
    if pick is None or pick.ludopedia_id is None or pick.confidence != "high":
        why = pick.reason if pick else "pick refused"
        return {"status": miss, "candidate": None, "detail": why}
    chosen = candidates.get(pick.ludopedia_id)
    if chosen is None:  # id not among candidates -> discard
        return {"status": miss, "candidate": None, "detail": f"invalid id {pick.ludopedia_id}"}
    if accessory:  # belongs to the base game, even if Ludopedia lists the accessory as expansion
        base = await find_base(chosen, candidates) if chosen["_type"] == "expansion" else None
        return {"status": "accessory", "candidate": base or chosen, "detail": pick.reason}
    return {"status": "matched", "candidate": chosen, "detail": pick.reason}
