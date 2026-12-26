# Architecture review and API feasibility

Written 2026-12-25 for Phase 1. Sources and confidence labels are in [research/pricecharting.md](research/pricecharting.md) and [research/sold-data-and-ebay.md](research/sold-data-and-ebay.md). Nothing here has been tested against a live API. Licence points are a plain reading of the text, not legal advice.

## Update, 2026-12-26: Obscura replaces the PriceCharting API

The owner chose to read sales from PriceCharting's public card pages with Obscura. The bot uses that route, and the API client is no longer needed. This supersedes the manual-entry design below.

- The page lists dated, individual ungraded sales from eBay and TCGPlayer, in US dollars.
- PriceCharting's terms do not mention scraping, but they claim ownership of the data and tie business use to a subscription. This route has not been approved by PriceCharting.
- Many of the sales come from eBay, so the eBay licence question under "Decisions needed" still applies.
- A layout change stops the lookup with an error instead of producing a price.

## Phase 1 answer

**The last ten ungraded sales cannot be retrieved automatically from an authorised source that is open to this project.**

- PriceCharting's API and CSV give current values only. Its documentation says historic sales are not supported.
- eBay's sold-data API (Marketplace Insights) is closed to new users.
- Some paid services sell individual eBay UK sales, but none that was checked shows eBay's authorisation.

So sales are typed in by hand, behind an interface that a future authorised source can plug into. PriceCharting's ungraded estimate is shown separately and never counted as a sale.

## Decisions needed

### 1. Where may the hand-entered sales come from?

eBay's API licence bars using "eBay Content" to suggest or model prices for items listed on eBay without its written consent. The definition covers material stored by and retrieved from eBay, and is not limited to API calls. Publishing through the API means accepting that licence, so sold prices copied by hand from eBay may be covered.

The safest step is to ask eBay Developer Support in writing before Phase 6. Phases 2 to 5 do not need an eBay developer account. The pricing engine records a source for every sale, so any source can be excluded later.

### 2. Is a PriceCharting Legendary subscription worth it?

It was listed at $49 a month. It adds automatic card identification and one USD estimate, not sales. Without it, card details would have to be typed in. All API data must be purged when the subscription ends.

### 3. Is the eBay account private or business?

UK private sellers must use Simple Delivery for most items, and no evidence was found that the Inventory API supports it. This could block publishing. eBay requires business registration for anyone buying to resell.

## Feasibility by integration

| Integration | Feasible? | Main point |
| --- | --- | --- |
| PriceCharting card lookup | Yes, with a subscription | No URL lookup: the app searches and accepts only one exact match |
| PriceCharting current estimate | Yes, with a subscription | One USD figure, with no split by raw condition; GBP needs an exchange rate |
| Last ten ungraded sales | **Not automatically** | Manual entry |
| Telegram | Yes | Long polling needs no open port, so LAN-only still works |
| OpenRouter | Yes | Send card details and condition only, not PriceCharting or eBay data |
| Excel | Yes | Rebuilt from SQLite, so a locked workbook loses nothing |
| eBay publishing | Yes, with open questions | See below |

### eBay points that shape later phases

- **Photos:** the server can stay LAN-only. It uploads files with the Media API `createImageFromFile` and uses the eBay URL returned.
- **Condition:** four of the five conditions have documented eBay values. **Damaged has none**, so the app must block API publishing of Damaged cards unless eBay's live policy call returns a value.
- **Editing:** Inventory API listings cannot be edited in Seller Hub. The bot will need a withdraw action at least.
- **Duplicates:** save one SKU per workflow before the first eBay call. After any failed publish, look the SKU up with `getOffers` before retrying.
- **Sign-in:** consent lasts about 18 months, so a reminder is needed.
- **Sandbox:** image data there may be mocked, and UK postage rules may not be reproduced. A Sandbox pass is not proof for production.

## Architecture

One Python process in one container, with SQLite as the source of truth.

```
Telegram (long polling) ──> workflow state machine ──> SQLite
                                   │                     │
     PriceCharting client ─────────┤                     └──> Excel workbook
     Sales provider (manual) ──────┤
     Pricing engine ───────────────┤
     OpenRouter ───────────────────┤
     eBay (after approval only) ───┘
FastAPI :8085  /health
```

- **Transactions and estimates are different types.** An estimate cannot enter an average by mistake.
- **"No data" is a status with a reason**, never an empty list that looks like success.
- **Ambiguity goes to the user.** Reverse holo and other variants can differ greatly in price, so a near match is never chosen automatically.
- **Calls to PriceCharting are spaced 1.1 seconds apart.** The limit is one a second. Rate-limit replies are not retried.
- **Secrets are redacted from logs**, including PriceCharting's token, which travels in the URL.

## Directory structure

Built in Phase 1:

```
app/
  main.py, config.py, logging_config.py, cli.py
  domain/        models.py, pricecharting_url.py
  integrations/  pricecharting.py, pricecharting_mock.py
  sales/         provider.py
tests/
docs/
Dockerfile, docker-compose.yml, .env.example, requirements*.txt
```

Later phases add `pricing.py` and the database (2), the bot and workflow (3), `listing_generator.py` (4), `excel_tracker.py` (5) and `ebay.py` (6).

## Dependencies

- **Now:** fastapi, uvicorn, httpx, pydantic, pydantic-settings; pytest and pytest-asyncio for development.
- **Later:** python-telegram-bot (3), openpyxl (5). OpenRouter and eBay can use httpx.

## Required credentials

| Credential | Phase |
| --- | --- |
| PriceCharting API token (Legendary) | 1, live test only |
| Telegram bot token and your numeric user ID | 3 |
| OpenRouter API key | 4 |
| eBay Sandbox client ID, client secret and RuName | 6 |
| eBay production keys, business policies and inventory location | 8 |

All go in `.env` on the server, never in chat or source control.

## Known limitations

- No live PriceCharting response has been seen. How it sends missing prices, errors and variant names is undocumented, so the client may need adjusting.
- USD is inferred for the API: its CSV is documented as USD, but the API has no currency field.
- PriceCharting documents no fields for collector number or language. The number is read from the card name; language must be confirmed by the user.
- Manual sales are held in memory until Phase 2 adds the database.
