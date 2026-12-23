# Glossary

Terms as used in code. Flow: ARCHITECTURE.md.

- **game**: row in `games`, PK = Ludopedia id (`ludopedia_id`). All prices hang off it.
- **store**: row in `stores` (by name). Catalog-synced stores = `src/scrapers/stores.STORES` (Tray, Nuvemshop); also "Amazon BR", "Amazon BR (importado)", "Ludopedia C2C Novo/Usado".
- **catalog**: one store's full product list from its platform scraper (`StoreCatalog`; `offers` None = fetch failed / no fresh snapshot).
- **offer**: one product in a catalog, dict `id, name, brand, ean, price_brl, in_stock, url`.
- **snapshot**: `store_offers`, last complete catalog per store, written by `fetch()`, read by `match()`; stale after `SNAPSHOT_MAX_AGE` (12h).
- **lookup**: `product_lookups` row = cached match verdict for a store product (status, game_id, detail, attempts). Amazon equivalent: `asin_lookups`.
- **lookup key**: `lookup_key()`: `ean:<gtin14>` (shared by all stores) or `<platform>:<host>:<product id>` (`tray:` / `nuvemshop:`) when no usable EAN.
- **EAN**: barcode normalized to 14-digit GTIN (`src/ean.py`). `game_eans`: EAN → one game; many EANs per game. `source` = amazon / `tray:<host>` / `tray-title:<host>` / manual.
- **outlier EAN**: offer whose name differs from the typical name among offers sharing its EAN (`ean_outliers`); its EAN ignored, looked up by store key. No majority → all outliers.
- **title verdict**: `title_verdicts()`: norm product title → (status, game_id) when every cached lookup with that title agrees; reused for no-EAN offers in other stores.
- **pending**: offer not resolved without Haiku (`Resolution.pending`); count → `pending=` GH output → dispatches haiku-match.
- **matched**: lookup status; product is that game, gets listed. (`match()` = the Haiku job; `asin_matcher.match` = the matcher.)
- **conflict**: Haiku's game ≠ game already owning the EAN. Not retried; fix via `--link`/`--ignore`.
- **no_match**: board game but no confident candidate. Not retried.
- **not_game**: not a board game (or manual `--ignore`). Not retried.
- **error**: matcher exception; retried after `RETRY_AFTER` (6h).
- **accessory**: add-on, not a game (sleeves, inserts, 3D tokens, kits, brindes). Status `accessory`, game_id = game it's for; never listed. Also BGG `bgg_type=boardgameaccessory`.
- **listing**: `listings` row = one game's offer in one store, key (game, store, ean, used); Amazon keyed by ASIN. Has current price/stock, `matched_by` (ean/title/haiku/manual).
- **price history**: `price_history`, row per listing only on new / price / stock change.
- **lowest ever**: `prices.get_lowest_ever`: min `price_history` price of game across all stores (imports + used incl.; `lowest_ever_used` flags used → "(usado)" in bot), optional per EAN.
- **used**: listing flag from name regex (seminovo, usado, avariado, bazar, open box, caixa danificada).
- **C2C**: Ludopedia marketplace (user-to-user ads), `ludopedia_listings`; min Novo/Usado recorded as stores.
- **ASIN**: Amazon product id. `game_asins`: many per game (national + imported); `Game.asin` = primary.
- **expansion**: `is_expansion` = Ludopedia tp_jogo `e`; BGG `boardgameexpansion`.
- **base game**: `base_game_id`, game an expansion/accessory belongs to.
- **base_source**: where base came from: `bgg` (BGG parent link) > `ludopedia` (page "Expansão de") > `name-only` (title prefix).
- **base_conflict**: sources disagree (type or base) → manual review.
- **enriched**: `enriched_at` set by enrich_games (null = not yet).
- **Haiku**: Claude Haiku matcher in `src/asin_matcher.py` (extract terms → Ludopedia search → pick candidate id).
