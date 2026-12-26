# PriceCharting: data availability research

Checked 2026-12-25. No API call was made and no account was used.

Labels: **VERIFIED** = read on the cited primary source. **INFERRED** = conclusion drawn from verified facts. **UNKNOWN** = not stated in any source read.

Sources:

| Ref | URL | How it was read |
| --- | --- | --- |
| [API] | https://www.pricecharting.com/api-documentation | Page text |
| [TOS] | https://www.pricecharting.com/page/terms-of-service | Page text |
| [ROBOTS] | https://www.pricecharting.com/robots.txt | Full file |
| [METHOD] | https://www.pricecharting.com/page/methodology | Page text |
| [FAQ] | https://www.pricecharting.com/faq | Page text |
| [PRO] | https://www.pricecharting.com/pricecharting-pro | Page text |
| [BLOG] | https://blog.pricecharting.com/2021/10/pricecharting-has-premium-features-for.html | Via WebFetch summary |
| [CARD] | https://www.pricecharting.com/game/pokemon-base-set/charizard-4 | One product page, via WebFetch summary, first 100,000 of 208,929 characters |

## 1. Verdict: last ten ungraded sales

**Not available through any documented PriceCharting interface.**

- VERIFIED: the Prices API section says "Historic prices and historic sales are not supported." It limits both the API and the CSV to current values. [API] https://www.pricecharting.com/api-documentation
- VERIFIED: a 2021 staff reply on the official blog also says the API has current prices only. [BLOG] https://blog.pricecharting.com/2021/10/pricecharting-has-premium-features-for.html
- VERIFIED: the subscription page lists no sold-listing export in any tier. [PRO] https://www.pricecharting.com/pricecharting-pro
- VERIFIED: the website does display the data. The sampled card page had an "Ungraded" sold-listings tab of about 60 rows, with date, title and price. [CARD] https://www.pricecharting.com/game/pokemon-base-set/charizard-4
- INFERRED: getting those rows into the app automatically would mean scraping HTML, which no source read authorises. Use manual entry behind a provider interface, or get written permission.
- INFERRED: `loose-price` is one algorithmic estimate. It must not be shown as an average or median of ten sales.

## 2. Access and conventions

All from [API] https://www.pricecharting.com/api-documentation unless another source is given.

| Topic | Finding | Status |
| --- | --- | --- |
| Base URL | `https://www.pricecharting.com` + endpoint path | VERIFIED |
| Auth | 40-character token in query parameter `t`, from the Subscriptions page ("API/Download" button) | VERIFIED |
| Tier | Legendary, $49/month. Free and Collector ($6/month) have no API access. [PRO] https://www.pricecharting.com/pricecharting-pro | VERIFIED |
| Format | JSON | VERIFIED |
| Prices | Integer pennies (1732 = $17.32) | VERIFIED |
| Dates | `YYYY-MM-DD` | VERIFIED |
| Other types | Booleans are booleans; everything else, including `id`, is a string in the Prices API. The Marketplace sample shows `id` as a number. | VERIFIED |
| Success | HTTP 200, `"status": "success"` | VERIFIED |
| Error | HTTP 4xx or 5xx, `"status": "error"` and `error-message` | VERIFIED |
| Rate limit | 1 call per second; repeated excess can lose access | VERIFIED |
| CSV limit | 1 call per 10 minutes; files regenerate every 24 hours | VERIFIED |
| CSV | Legendary only; same column names as the API; USD with two decimals | VERIFIED |
| API currency | Examples are in dollars and the CSV is stated as USD. No currency field or parameter is documented. API values are therefore USD cents. | INFERRED |
| Error codes per case (bad token, no match, rate limited) | Not documented | UNKNOWN |
| Missing price: key omitted, null or 0 | Not documented | UNKNOWN |

The token travels in the query string, so HTTP client request logging must redact it (INFERRED).

## 3. Prices API

Source for this section: [API] https://www.pricecharting.com/api-documentation

### `GET /api/product` (one product) - VERIFIED

Parameters: `t`, plus one of:

- `id`: PriceCharting product ID
- `upc`: barcode
- `q`: full-text search over title and/or console; returns only the best match

Sample response from the documentation (a video game; there is no trading-card sample):

```json
{
  "status": "success",
  "cib-price": 42995,
  "console-name": "Super Nintendo",
  "id": "6910",
  "loose-price": 17244,
  "new-price": 53000,
  "product-name": "EarthBound",
  "release-date": "1995-06-05"
}
```

### `GET /api/products` (search) - VERIFIED

Parameters: `t` and `q`. Returns up to 20 matches; one documented example query is `charizard #4`. No paging parameter is documented.

```json
{
  "status": "success",
  "products": [
    {"console-name": "Playstation", "id": "4801", "product-name": "Tactics Ogre"}
  ]
}
```

The sample contains no prices, so fetch the chosen `id` with `/api/product` (INFERRED).

### Price keys for trading cards - VERIFIED

The names are video-game terms and are misleading for cards.

| Key | Meaning for cards |
| --- | --- |
| `loose-price` | **Ungraded** |
| `condition-9-price` | Grade 1 |
| `condition-10-price` | Grade 2 |
| `condition-13-price` | Grade 3 |
| `condition-14-price` | Grade 4 |
| `condition-15-price` | Grade 5 |
| `condition-16-price` | Grade 6 |
| `cib-price` | Grade 7 or 7.5 |
| `new-price` | Grade 8 or 8.5 |
| `graded-price` | Grade 9 |
| `box-only-price` | Grade 9.5 |
| `manual-only-price` | PSA 10 |
| `bgs-10-price` | BGS 10 |
| `condition-17-price` | CGC 10 |
| `condition-18-price` | SGC 10 |
| `condition-19-price` | CGC 10 Pristine |
| `condition-20-price` | BGS 10 Black |
| `condition-21-price` | TAG 10 |
| `condition-22-price` | ACE 10 |

### Other keys - VERIFIED

| Key | Meaning |
| --- | --- |
| `id`, `product-name` | Product ID and name |
| `console-name` | Documented as the console |
| `genre` | Single category; "Pokemon Card" is a documented example |
| `release-date` | Original release date |
| `sales-volume` | Units sold per year |
| `tcg-id` | TCGplayer ID, trading cards only |
| `epid`, `asin`, `upc` | eBay, Amazon and barcode identifiers |
| `retail-{loose,cib,new}-{buy,sell}` | Suggested retailer prices |
| `gamestop-price` | Video games only in practice |

- INFERRED: for cards `console-name` holds the set, because the product page puts the set where a console would be. [CARD] https://www.pricecharting.com/game/pokemon-base-set/charizard-4
- VERIFIED: no collector-number, language, variant or set-code field is documented. [API] https://www.pricecharting.com/api-documentation
- INFERRED: the collector number must be parsed from `product-name`, since page titles use the form `Charizard #4`. [CARD] https://www.pricecharting.com/game/pokemon-base-set/charizard-4

## 4. Marketplace API

Source for this section: [API] https://www.pricecharting.com/api-documentation

- VERIFIED: `GET /api/offers` requires `status` (`available`, `sold`, `ended`, `collection`). Optional filters: `id`, `seller`, `buyer`, `console`, `condition-id`, `genre`, `sort`. Limit: the same URL once per 5 minutes.
- VERIFIED: sold offers carry `price` and `sale-time`. `price` includes any international shipping premium.
- VERIFIED: it covers offers on PriceCharting's **own marketplace**. The docs describe it as a tool for sellers checking their sales, but also say other users' IDs can be used as filters.
- UNKNOWN: whether `status=sold&id=...` without `seller` returns every seller's sales. No documented statement either way.
- INFERRED: it is not a substitute for the sales shown on card pages, which came from eBay, TCGPlayer, Fanatics and Goldin on the sampled page. [CARD] https://www.pricecharting.com/game/pokemon-base-set/charizard-4
- VERIFIED: other documented endpoints are `GET /api/offer-details` and `POST /api/offer-publish`, `offer-feedback`, `offer-ship`, `offer-end`, `offer-refund`. They manage a seller's own offers, and this project does not need them.

## 5. From a `/game/<set>/<card>` URL to a product ID

- VERIFIED: the documented lookups are `id`, `upc` and `q`. A slug or URL is not among them. [API] https://www.pricecharting.com/api-documentation
- INFERRED: the documented automatic route is to turn the slugs into words and call `/api/products?q=...`.
- VERIFIED: a person can find the ID by hovering over the product title on the item page. [API] https://www.pricecharting.com/api-documentation
- VERIFIED: the documentation gives `https://www.pricecharting.com/game/{ID}` as a link format for attribution. [API] https://www.pricecharting.com/api-documentation
- INFERRED: accepting that numeric URL, or a pasted ID, gives an exact lookup with no search.

Mismatch risks:

- VERIFIED: `/api/product?q=` returns only the best match, so a wrong match would not be visible. [API] https://www.pricecharting.com/api-documentation
- INFERRED: variants are separate products. A search result title read `Togetic [Reverse Holo] #11`, at https://www.pricecharting.com/game/pokemon-dragon-frontiers/togetic-reverse-holo-11 (title seen in search results; page not opened).
- INFERRED: language can appear only in the set name, for example `pokemon-chinese-gem-pack` in https://www.pricecharting.com/game/pokemon-chinese-gem-pack/fire-energy-1805 (URL seen in search results; page not opened).
- UNKNOWN: how 1st Edition, Shadowless and similar variants are named, and how search ranks them.

Suggested handling (INFERRED): search with `/api/products`; slugify each result's `console-name` and `product-name`; accept only a single exact match with both URL slugs; otherwise have the user choose in Telegram. Store the confirmed URL-to-ID mapping. PriceCharting's slug rules are undocumented, so treat a failed match as "ask", not as "missing".

## 6. Terms that affect this project

| Topic | Paraphrase | Location | Status |
| --- | --- | --- | --- |
| Ownership | PriceCharting claims all price data, explicitly including historical prices | [TOS] "Price Data Acceptable Use" https://www.pricecharting.com/page/terms-of-service | VERIFIED |
| Business use | Internal business use needs a current Legendary subscription | Same section | VERIFIED |
| Personal use | The non-binding summary also allows personal use | Same section, "Summary" https://www.pricecharting.com/page/terms-of-service | VERIFIED |
| Third parties | No use in software that customers or the public can access without written permission | Same section | VERIFIED |
| API licence | Internal use only; sharing needs a commercial licence and written permission | [API] "Usage & Attribution" https://www.pricecharting.com/api-documentation | VERIFIED |
| Storage | Caching in your own database is encouraged | Same section | VERIFIED |
| Deletion | API and CSV data must be purged when the subscription ends | Same section | VERIFIED |
| Citing | External sites may reference prices with a citation and visible link | [TOS] "Price Data Acceptable Use" https://www.pricecharting.com/page/terms-of-service | VERIFIED |
| Scraping | The terms contain no clause naming scraping, bots or automated access | [TOS] https://www.pricecharting.com/page/terms-of-service | VERIFIED |
| robots.txt | For all agents, disallows only `/stripe-connect`, `/publish-offer` and `/buy`; `/game/` is not listed | [ROBOTS] https://www.pricecharting.com/robots.txt | VERIFIED |

What this means here (INFERRED, not legal advice):

- Silence on scraping is not permission. The data is claimed as property, and business use is tied to a subscription.
- Selling on eBay is plausibly business use, so plan on a Legendary subscription.
- A single-user, LAN-only app fits "internal use". Do not put PriceCharting prices or attribution in eBay listings, and do not share the workbook.
- Keep PriceCharting data out of AI prompts. Title and description generation does not need prices.
- Tag stored rows with their source so API data can be purged from SQLite and Excel if the subscription ends.

## 7. Where the sales come from

- VERIFIED: the methodology names eBay and PriceCharting's own marketplace. [METHOD] https://www.pricecharting.com/page/methodology
- VERIFIED: the sampled card page also showed TCGPlayer, Fanatics and Goldin. [CARD] https://www.pricecharting.com/game/pokemon-base-set/charizard-4
- UNKNOWN: which eBay country sites are included, and how non-USD sales are converted. Neither the methodology nor the FAQ says. [METHOD] https://www.pricecharting.com/page/methodology, [FAQ] https://www.pricecharting.com/faq
- VERIFIED: site prices default to USD, and the display currency can be changed. [FAQ] https://www.pricecharting.com/faq
- VERIFIED: prices exclude shipping and other transaction costs. [METHOD] https://www.pricecharting.com/page/methodology
- VERIFIED: the current price is a proprietary blend that considers latest sale, median, average, age weighting and outliers. [METHOD] https://www.pricecharting.com/page/methodology
- VERIFIED: ungraded means no grading service has graded the card. Listings noting issues such as off-center or stained are excluded. [METHOD] https://www.pricecharting.com/page/methodology
- INFERRED: `loose-price` is not split by raw condition (NM, LP, MP), and using it for eBay UK needs a separate USD to GBP rate.

## 8. Open questions

1. Will PriceCharting license or permit access to individual sales? Only they can answer; the terms page gives a contact address for permission requests.
2. How is a missing price returned, and what do real error responses look like?
3. What do real Pokemon responses contain, especially `console-name` and `product-name` for variants?
4. Does `/api/offers` return all sellers' sales when `seller` is omitted?
5. Which eBay sites feed the prices, and how is currency converted?

Questions 2 to 4 need a Legendary token. The documentation prints a demo token; it was not used, and whether it works is UNKNOWN.
