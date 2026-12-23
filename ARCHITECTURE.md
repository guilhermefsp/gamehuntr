# Architecture

Terms: GLOSSARY.md. Per-file detail: module docstrings.

## Entry points
- Telegram bot: `api/index.py` → `src/api/webhook.py` (Vercel, `/webhook`); local polling `main.py`. Handlers `src/bot/handlers.py` → `services.get_price`.
- Vercel cron `0 12 * * *` → `/cron/scrape-wishlist` → `services.sync_wishlist_prices` (Bearer `CRON_SECRET`).
- GitHub Actions (below).

## Scheduled jobs (.github/workflows/)
| File | Cron (UTC) | Runs | Concurrency group |
|---|---|---|---|
| store-sync.yml | `30 */6 * * *` | `scripts.store_sync fetch --apply` | store-sync |
| haiku-match.yml | `15 * * * *` + dispatch | `scripts.store_sync match --apply --budget-min 45` | haiku-match |
| enrich-games.yml | `0 4 * * *` | `scripts.enrich_games --apply --budget-min 45` | enrich-games |
| export-prices.yml | `0 6 * * *` | `scripts/export_prices.py` (wishlist sync, C2C + Amazon for tracked + Ludopedia top-N) | none |

- All `cancel-in-progress: false`; manual `workflow_dispatch` on all.
- store-sync → haiku-match: script writes `pending=<left>` to `$GITHUB_OUTPUT`; next step `gh workflow run haiku-match.yml` if `pending != '0'`. Hourly cron = fallback.
- Different groups → fetch + match can overlap. Handled in `_save_store`: `pg_advisory_xact_lock(hashtext('store_sync:<store>'))` = one writer per store; skip if `store_offers` max `fetched_at` newer than catalog being saved (never old over new). `match()` reloads snapshot before listing.
- enrich at 04:00 off store-sync slots (Ludopedia bans bursts); before 06:00 export.
- export: keepalive step re-enables workflow (GitHub disables schedules after 60d idle). Time budget 45 min, 120 s/game cap.

## Store prices (Tray + Nuvemshop)
1. Catalogs: `src/scrapers/stores.py` registry (`PLATFORMS` tray/nuvemshop, each module `STORES` + `fetch_catalog(host)`). Tray = `/web_api/products` JSON (has EAN). Nuvemshop = `/produtos/?results_only=true` HTML + JSON-LD (no EAN). Prices ≤ 0 dropped; `store_sync.MIN_PRICE` (R$1) drops brindes.
2. `fetch()`: `_save_snapshot` replaces each store's `store_offers` rows (failed fetch → rows deleted).
3. `_resolve()` per offer, key = `lookup_key` (EAN outliers lose EAN first):
   1. EAN in `game_eans` → `ean`
   2. `product_lookups` row (non-error; error only after `RETRY_AFTER`) → `haiku`/`manual`
   3. no EAN + no row: title verdict (other store, same norm title, unanimous)
   4. exact norm title = exactly one `Game.title` → `title` (links EAN, source `tray-title:<host>`)
   5. else pending.
4. `match()`: loads snapshot (ignores stores older than `SNAPSHOT_MAX_AGE`), Haiku (`asin_matcher.match`) on pending, most-stores-first then in-stock; writes `product_lookups`; match links EAN (`tray:<host>`), EAN owned by other game → `conflict`.
5. `_save_listings` → `pick_offers` (1 per game+EAN+used, in-stock then cheapest) → `_save_store`: upsert `listings` (`matched_by`), `price_history` row only on new/price/stock change. Listings absent from complete catalog → out of stock, unless > max(20, 50% in-stock) missing (broken catalog guard).
- Manual review: `scripts.store_sync --review/--matches/--link/--ignore/--retry/--recheck-errors`.

### product_lookups.status
- `matched`: game_id = game; listed.
- `accessory`: game_id = game it's for (or null); never listed.
- `no_match`: game but no confident Ludopedia candidate; not retried.
- `not_game`: not a board game (Haiku or manual `--ignore`); not retried.
- `conflict`: Haiku game ≠ EAN owner; not retried; prices keep going to owner until `--link`/`--ignore`.
- `error`: exception; retried by `match()` after `RETRY_AFTER` (6h) or `--recheck-errors`.
- `detail='manual'` → `matched_by='manual'`. `--retry` deletes row + EAN link.
- `asin_lookups` (Amazon) same statuses minus conflict; errors retried every run.

## Amazon
`services.resolve_amazon_price`: Creators/PA API (`scrapers/amazon.py`, title plausibility check, saves ASIN) → stored DB price → live wishlist scrape (only if API off). Wishlist sync (`sync_wishlist_prices`, only while API off): `amazon_wishlist` scrape → new ASINs via Haiku (`match_new_wishlist_asins`, `asin_lookups`) → `amazon_product` page (buy box, imported flag, GTIN → `game_eans`) → `prices.record_price` to "Amazon BR" or "Amazon BR (importado)". Listing keyed by ASIN.

## Ludopedia C2C
`services.fetch_c2c_data`: `ludopedia_marketplace.scrape_listings` → `ludopedia_listings` (replaced each scrape) → min Novo/Usado → `prices.record_price` as stores "Ludopedia C2C Novo"/"Usado" (gives history).

## Game enrichment (`src/jobs/enrich_games.py`)
Games with `enriched_at` null, most searched first, budgeted.
- Ludopedia `get_game`: `is_expansion` (tp_jogo e), `original_title` (nm_original via search).
- `bgg.find_id` strict (same name, year ±1, unique) → `bgg_id` (skipped if other game owns it), `bgg_type`, rating, weight.
- Base game (if expansion or BGG expansion/accessory): BGG parents mapped to Ludopedia (`bgg`) > Ludopedia page "Expansão de" (`ludopedia`) > name prefix before `:`/` – ` (`name-only`) → `base_game_id`, `base_source`. Base created in `games` if missing.
- `base_conflict`: Ludopedia vs BGG type disagree, or sources' bases disagree → review.
- `enriched_at` set always (one try).

## Module map
- `api/index.py`: Vercel entry, imports FastAPI app.
- `main.py`: local polling bot.
- `src/api/webhook.py`: FastAPI `/webhook`, `/cron/scrape-wishlist`, `/`.
- `src/bot/main.py`: builds telegram Application. `handlers.py`: commands, replies, fix buttons.
- `src/config.py`: pydantic Settings (.env). `database.py`: async engine/session. `models.py`: ORM tables.
- `src/ean.py`: GTIN-14 normalize. `names.py`: name compare key.
- `src/asin_matcher.py`: Haiku title → Ludopedia game; `find_base`/`base_from_page`/`base_from_name`.
- `src/services.py`: `/preco` flow, Amazon, wishlist, C2C fetch. Uses catalog + prices.
- `src/catalog.py`: find/create game (name, Ludopedia/BGG link, EAN, ASIN), BGG enrich, ASIN/EAN links. No services/prices import.
- `src/prices.py`: price book: record price (dedup), C2C, store offers, lowest ever, stores. No services/catalog import.
- `src/jobs/store_sync.py`: store fetch/resolve/match/save.
- `src/jobs/store_review.py`: manual curation: review, list_matches, link_manually, mark_accessory, ignore, retry, recheck_errors (manual Haiku rerun of `error` rows, `--recheck-errors`).
- `src/jobs/enrich_games.py`: game enrichment. `price_export.py`: daily export run.
- `src/scrapers/`: `stores` registry, `tray`, `nuvemshop`, `amazon` (API), `amazon_wishlist`, `amazon_product`, `ludopedia` (API), `ludopedia_marketplace` (C2C), `ludopedia_ranking`, `bgg`, `bgg_ranks`, `fetch` (tiered HTTP/stealth, per-host rate+ban), `adaptive` (scrapling selector store).
- `scripts/`: CLIs (store_sync, enrich_games, export_prices, export_site, haiku_review, match_wishlist, tests).
