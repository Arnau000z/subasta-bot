# Subasta Bot

A Telegram bot that reads the Spanish official auction portal so I don't have to, and tells me which Barcelona flats are worth a look.

Judicial auctions in Spain are all public on `subastas.boe.es`, but the portal is a wall of listings: shops, land, industrial units and homes from the whole country, mixed together. I only care about residential places near Barcelona with a small entry deposit. This bot does the filtering and then asks an LLM for a quick opinion on each one that's left.

## What it does

- Scrapes the portal with requests and BeautifulSoup
- Keeps only Barcelona city and nearby areas (Badalona, Hospitalet, Baix Llobregat, Garraf, Maresme, Vallès)
- Keeps only flats, houses and garages, dropping commercial premises, land and industrial units
- Keeps only auctions with an entry deposit of EUR 1,000 or less
- Asks an LLM to rate each one and explain the opportunity, then sends it as a Telegram alert
- Remembers which auctions it has already sent, and exports the interesting ones to a CSV

## The pipeline

```
subastas.boe.es  ->  scrape by auction ID range
                 ->  area filter
                 ->  property type filter
                 ->  deposit filter
                 ->  LLM rating
                 ->  Telegram alert
```

The cheap filters run first, so the LLM only sees a handful of auctions instead of hundreds.

## Run it

```bash
pip3 install requests beautifulsoup4 anthropic schedule
cp .env.example .env     # ANTHROPIC_API_KEY, TELEGRAM_TOKEN, TELEGRAM_CHAT_IDS
bash start.sh
tail -f bot.log
```

It runs on a schedule as a background process on a Linux VPS. Seen IDs live in a JSON file and the history in a CSV.

## Built with

Python, BeautifulSoup, Telegram Bot API, an LLM for the ratings.

## What I'd do next

- Choose the zones from Telegram instead of editing the code
- Estimate price per square metre
- Link straight to the cadastral record

© 2026 Arnau Mas
