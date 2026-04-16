# Subasta Bot

Telegram bot that monitors the Spanish Official Gazette (BOE) for residential real estate auctions in the Barcelona area — and uses Claude AI to evaluate whether each one is worth attending.

## Motivation

Judicial auctions in Spain are publicly listed on `subastas.boe.es` but the portal is overwhelming: hundreds of listings mixing commercial premises, land, industrial units, and residential properties across the whole country. This bot filters down to only the residential properties near Barcelona with a deposit under €1,000, and then asks Claude to rate each one.

## Features

- Automated scraping of `subastas.boe.es` (BeautifulSoup)
- **Geographic filter**: Barcelona city + Badalona, Hospitalet, Baix Llobregat, Garraf, Maresme, Vallès
- **Property type filter**: flats, houses, garages — excludes commercial premises, land, industrial
- **Economic filter**: entry deposit ≤ €1,000
- **Claude AI analysis**: rates each filtered auction and explains the opportunity
- Telegram alerts with auction details and Claude's assessment
- Deduplication: tracks already-seen auction IDs to avoid repeat alerts
- CSV export of all interesting auctions found

## Stack

| Layer | Technology |
|---|---|
| Bot | Python + Telegram Bot API |
| Scraping | requests + BeautifulSoup4 |
| AI analysis | Anthropic Claude Haiku |
| Scheduling | `schedule` library |
| Storage | JSON (seen IDs) + CSV (history) |
| Runtime | Linux VPS, nohup background process |

## How it works

```
subastas.boe.es
    ↓ scrape auctions by ID range
    ↓ geographic filter (Barcelona area)
    ↓ property type filter (residential only)
    ↓ deposit filter (≤ €1,000)
    ↓ Claude AI rates the auction
    ↓ Telegram alert if interesting
```

## Setup

```bash
pip3 install requests beautifulsoup4 anthropic schedule
cp .env.example .env
# Fill in your credentials in .env
bash start.sh
tail -f bot.log
```

**Required environment variables** (see `.env.example`):
```
ANTHROPIC_API_KEY=sk-ant-...
TELEGRAM_TOKEN=...
TELEGRAM_CHAT_IDS=your_telegram_id
```

## Status

> **Work in progress.** Running live, monitoring BOE daily.
> Planned improvements: configurable zones via Telegram commands, price/m² estimation, direct links to cadastral records.
