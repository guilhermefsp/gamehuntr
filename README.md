# GameHuntr

Telegram bot for Brazilian board game price tracking. Send `/preço <jogo>` and get:

- **C2C price** — average of "Novo" listings on Ludopedia Marketplace
- **Amazon price** — current price + in-stock status
- **Lowest ever** — historical minimum price recorded

## Commands

| Command | Description |
|---------|-------------|
| `/preço <jogo>` | Search game and return current prices |
| `/preco <jogo>` | ASCII alias (works when `ç` is hard to type) |

> BotFather only supports ASCII command names for autocomplete. `/preço` works when typed manually; `/preco` shows in autocomplete.

## Architecture

```
User → Telegram → POST /webhook → Vercel (FastAPI, serverless)
                                        ↓
                               Neon PostgreSQL (free tier)
                                        ↓
                    Ludopedia API + Marketplace scraper (httpx)
                    Amazon PA API  ← or wishlist scraper (daily cron)
```

**Local dev** uses Docker Compose (Postgres) + polling mode.
**Production** runs on Vercel webhook, always on, zero cost. Pushes to `main` auto-deploy via the Vercel GitHub integration.

## Local Setup

**Requirements:** Python 3.11+, [uv](https://github.com/astral-sh/uv), Docker

```bash
# 1. Copy and fill in env vars
cp .env.example .env

# 2. Start local PostgreSQL
docker compose up -d

# 3. Run migrations
uv run alembic upgrade head

# 4. Start bot (polling mode)
uv run python main.py
```

## Deploy (Vercel + Neon)

```bash
# 1. Create a Neon project at neon.tech, copy the connection string

# 2. Run migrations against Neon
DATABASE_URL="<neon-url>" uv run alembic upgrade head

# 3. Import the GitHub repo in Vercel (auto-deploys on push to main)

# 4. Set all env vars in Vercel dashboard

# 5. Register the Telegram webhook
uv run python scripts/setup_webhook.py https://your-app.vercel.app
```

Vercel notes: code dir is read-only (only `/tmp` writable); no `rewrites` in `vercel.json` (Vercel routes all paths to FastAPI). Details in `.claude/instructions.md`.

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABASE_URL` | ✅ | PostgreSQL connection string |
| `TELEGRAM_BOT_TOKEN` | ✅ | From @BotFather |
| `LUDOPEDIA_ACCESS_TOKEN` | ✅ | Ludopedia API token |
| `AMAZON_ACCESS_KEY` | — | Amazon PA API key (optional until obtained) |
| `AMAZON_SECRET_KEY` | — | Amazon PA API secret |
| `AMAZON_PARTNER_TAG` | — | Amazon Associates tag |
| `WISHLIST_URL` | — | Amazon public wishlist URL(s) to scrape; several = comma-separated, merged by ASIN |
| `CRON_SECRET` | — | Auto-provided by Vercel for cron authentication |

## Wishlist Scraper

A bridge for Amazon prices until PA API credentials are available. Activates automatically
(no flag to flip) whenever `AMAZON_ACCESS_KEY`/`AMAZON_SECRET_KEY` aren't configured, and
turns itself off the moment they are.

- Scrapes a public Amazon wishlist daily at noon UTC
- Matches each item to a Ludopedia game by title
- Prices appear on the next `/preço` call

**Enable:** set `WISHLIST_URL=<your-wishlist-url>` in Vercel env vars.

## Common Commands

```bash
# Local bot (polling)
uv run python main.py

# Run migrations
uv run alembic upgrade head

# Test price lookup directly
uv run python scripts/test_preco.py "Castle Combo"

# Register Telegram webhook
uv run python scripts/setup_webhook.py https://your-app.vercel.app

# Deploy to production (Vercel auto-deploys main)
git push origin main
```
