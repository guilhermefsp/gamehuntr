# GameHuntr

**Board game prices in Brazil, in one message.**

GameHuntr is a Telegram bot that tells you what a board game really costs before you buy it. Ask for a game and it checks the main Brazilian sources at once:

- **Amazon BR**: current price and stock, national and imported
- **Specialist stores**: the cheapest in-stock offer at hobby shops like PlayEasy, Taverna Real and Mosaico
- **Ludopedia marketplace**: what players are asking for new and used copies
- **Lowest ever**: the best price we've recorded, so you know if today's deal is real

It also shows each game's BoardGameGeek rating and weight.

## Try it

Open **[@gamehuntrbot](https://t.me/gamehuntrbot)** on Telegram and send:

```
/preco Wingspan
```

You can also paste a Ludopedia or BoardGameGeek link instead of a name. If the bot picks the wrong Amazon listing, tap **"Resultado errado?"** to fix it, and the correction helps every other user.

A web version is on the way.

## How it works

Prices are collected all day. A daily job refreshes the most-searched and top-ranked games, and store catalogs sync every few hours. Your search adds a live check on top of that. Price history is kept for every game, which is how GameHuntr knows the lowest-ever price.

Built with Python, FastAPI and PostgreSQL. It runs serverless on Vercel, and GitHub Actions run the scheduled jobs.
