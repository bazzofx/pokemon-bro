# Sold-transaction data and eBay listing feasibility

Researched 2026-12-25 for a single-user, LAN-only app listing ungraded Pokémon cards on eBay UK (EBAY_GB, GBP). PriceCharting is out of scope here.

**How to read the marks**

- **VERIFIED**: the primary page or eBay's published OpenAPI spec was fetched. Pages were read through a fetch tool that answers questions about the page, not line by line. Nothing was tested against a live API.
- **INFERRED**: our reasoning, or a claim seen only in a search excerpt or forum post.
- **UNKNOWN**: not established.
- For third-party vendors, VERIFIED means only that the vendor says it. It does not mean the claim is true.

## 1. Findings that affect the design

1. No eBay API open to a new developer returns sold transactions. Manual entry has to be a permanent, first-class input.
2. **The eBay API licence bars using eBay Content to suggest prices without written consent.** This may include sales copied by hand. See A5.
3. **UK private sellers must use Simple Delivery for most items.** API support is unknown, which could block publishing from a private account. See B7.
4. "Damaged" has no documented API value for the card category. See B3.
5. Images must be pushed to eBay with the Media API `createImageFromFile`. The older Trading API upload call has been retired. See B4.

---

## A. Sold data

### A1. Marketplace Insights API

| Claim | Status | Source |
|---|---|---|
| It still exists as a published spec, with an `item_sales` search. | VERIFIED | https://developer.ebay.com/develop/api/spec/marketplace_insights_api.json |
| It covers listings that ended or completed in the last 90 days. | VERIFIED | same spec |
| Each record is a listing: `lastSoldDate`, `lastSoldPrice`, `totalSoldQuantity`, `condition`, `conditionId`, title, URL, buying options. | VERIFIED | same spec |
| For a multi-quantity listing, only the latest sale is itemised, so it is not a strict transaction log. | INFERRED from the fields | same spec |
| It needs the `buy.marketplace.insights` scope. Without access, calls return error 100017. | VERIFIED | same spec |
| eBay states it is "restricted and not open to new users at this time". | VERIFIED | https://developer.ebay.com/api-docs/buy/static/ref-buy-browse-filters.html |
| Buy APIs in general are limited release for approved eBay partners, with no guarantee of approval. | VERIFIED | https://developer.ebay.com/api-docs/buy/static/buy-requirements.html |
| Whether it covers EBAY_GB. | UNKNOWN: the spec does not list marketplaces, and the supported-marketplace page omits this API | https://developer.ebay.com/api-docs/buy/static/ref-marketplace-supported.html |

**Conclusion:** not realistically obtainable for this project.

### A2. Finding API (`findCompletedItems`)

| Claim | Status | Source |
|---|---|---|
| eBay scheduled the Finding and Shopping APIs for decommission on 5 February 2025 and named Browse as the replacement. | VERIFIED | https://developer.ebay.com/updates/newsletter/q1_2024 |
| The shutdown has taken effect. | INFERRED: search excerpt of a forum reply | https://community.ebay.com/forum/search-api-57966/topic/i-need-help-with-api-key-467073/ |

Treat it as gone.

### A3. Browse API

| Claim | Status | Source |
|---|---|---|
| Item search is supported on GB. | VERIFIED | https://developer.ebay.com/api-docs/buy/static/ref-marketplace-supported.html |
| The `lastSoldDate` filter belongs to Marketplace Insights only, and there is no "sold" filter. | VERIFIED | https://developer.ebay.com/api-docs/buy/static/ref-buy-browse-filters.html |
| Browse returns live listings only. | INFERRED: consistent with the filters, but no page read says it outright | same page, and https://developer.ebay.com/api-docs/buy/static/api-browse.html |
| Production use of Buy APIs is aimed at approved partners. | VERIFIED | https://developer.ebay.com/api-docs/buy/static/buy-requirements.html |
| Whether an ordinary production key can call Browse search without that approval. | UNKNOWN | - |

Browse could supply competing asking prices, never sales. Label them separately, and see A5 first.

### A4. Product Research (formerly Terapeak)

| Claim | Status | Source |
|---|---|---|
| It covers up to three years of sales and is free. | VERIFIED | https://community.ebay.co.uk/t5/Announcements/Using-eBay-Product-Research-to-make-confident-selling-decisions/ba-p/7947163/ |
| It shows individual sales with the price actually paid, including accepted Best Offers. Ordinary completed search goes back 90 days. | VERIFIED (US help page) | https://www.ebay.com/help/selling/selling-tools/terapeak?id=4853 |
| Desktop access on eBay UK needs Seller Hub, which needs at least one sale. | VERIFIED | https://www.ebay.co.uk/sellercentre/news/2024-october/product-research-tool |
| Export feature. | UNKNOWN: none of the three pages above mentions one | - |
| API for it. | UNKNOWN: none found | - |
| Whether results may be copied by hand into a private spreadsheet. | UNKNOWN: asked on eBay's developer forum, no reply when read | https://community.ebay.com/forum/ebay-developers-program-57950/topic/approved-export-or-manual-use-of-product-research-sold-results-472970/ |
| The UK user agreement bars bots, scrapers and similar automated access without eBay's prior express permission. Current version applies to existing users from 10 August 2026. | VERIFIED | https://www.ebay.co.uk/help/policies/member-behaviour-policies/user-agreement?id=4259 |

A person may view it. The app must not log in to it or scrape it.

### A5. eBay API licence and price suggestions

Read in full page text in a browser on 2026-12-25: https://developer.ebay.com/join/api-license-agreement. This is a reading of the text, not legal advice.

- VERIFIED: the "Restricted Activities" list bars using eBay Content, alone or combined with third-party data, to suggest or model prices for items listed on eBay, without eBay's prior written consent.
- VERIFIED: "eBay Content" is defined as material stored by and retrieved from eBay. Information lawfully obtained independently of eBay is excluded.
- VERIFIED: Restricted API data may go into pricing tools, or into a non-eBay AI model, only with eBay's prior written consent.
- VERIFIED: using eBay Content to train AI systems is barred, as is automatic repricing in response to third-party sites.
- INFERRED: the definition is not limited to API calls, so sold prices copied by hand from eBay's website or Product Research may count once the user has accepted this licence.
- UNKNOWN: how eBay would treat a private seller's own hand-entered notes, or eBay-derived sales read on a third-party site.

**Action for the user:** ask eBay Developer Support for a written answer before joining the programme with this pricing feature. Never feed eBay API data into the pricing engine or an AI prompt.

### A6. Third-party services with documented APIs

None of the vendors below shows evidence of eBay authorisation. Treat their data rights as unproven.

| Service | Individual sales? | UK / currency | Ungraded filter | Price for individual sales | Source and licence disclosures |
|---|---|---|---|---|---|
| **Flipzi** https://flipzi.io/api/ | Yes, `/v1/cards/{id}/sales`: date, native price, title, URL (VERIFIED) | UK marketplace, native currency (VERIFIED) | Yes: grade, plus NM/LP/MP/HP/DMG read from listing titles (VERIFIED) | Ultra, EUR 99/month ex VAT (VERIFIED: https://flipzi.io/api/pricing/) | Calls them completed eBay sales. No eBay affiliation statement seen on its home page. Paid use allows storage; redistribution is barred. Terms URL tried returned 404. |
| **CompSniper** https://compsniper.com/pokemon-card-price-api | Yes: sold price, currency, end date, condition, URL (VERIFIED) | ebay.co.uk, GBP (VERIFIED) | Keyword search, not card-matched, so raw needs our own filtering (INFERRED) | Free: 100 requests/month. Starter: $9 for 2,000 (VERIFIED: https://compsniper.com/pricing) | Says data comes from publicly available eBay listings and that it is not affiliated with eBay. No explicit data licence. (VERIFIED: https://compsniper.com/terms) |
| **PokeTrace** https://poketrace.com/docs/listings | Yes: title, sold date, price, grade (VERIFIED) | Includes eBay UK sales with original price and currency (VERIFIED) | UNKNOWN for listings | Scale, $98/month (VERIFIED: https://poketrace.com/pricing) | Not affiliated with eBay. Individual listings may not be shown to users or passed to third parties; AI training and evaluation are barred. (VERIFIED: https://poketrace.com/terms) |
| **PokemonPriceTracker** https://www.pokemonpricetracker.com/pokemon-card-pricing-api | Aggregates only on the page read (VERIFIED) | TCGplayer and Cardmarket (EUR) prices; no UK sales shown (VERIFIED) | Raw prices, not raw sales | Not applicable | Says it aggregates publicly available sources (VERIFIED) |
| **TCG API** https://tcgapi.dev/use-cases/ebay-sold-prices/ | Aggregates: 30-day median and count (INFERRED, search excerpt) | UNKNOWN | Raw median | Not applicable | Not read |

Two other options:

- **TCGplayer** is not granting new API access. VERIFIED: https://docs.tcgplayer.com/docs/getting-started
- **Cardmarket**: the documentation page returned HTTP 410, so its API status is UNKNOWN. https://api.cardmarket.com/ws/documentation

How Flipzi, CompSniper and PokeTrace collect eBay data is not disclosed on the pages read. Scraping is plausible given A1 (INFERRED). A user relying on them takes on continuity risk and possible terms risk.

### A7. Ranked recommendation for a UK hobby seller

1. **Manual entry from Product Research, viewed by the user.** **Subject to the licence question in A5.** First-party, free, three years, true Best Offer prices. Store date, price, currency, condition, title, source and an optional URL. Remaining doubt: eBay has not said whether hand-copied results may be kept.
2. **Manual entry from ordinary eBay UK sold search.** **Same licence question.** Same effort, but 90 days only. Best Offer prices may not be the amount paid (INFERRED).
3. **Marketplace Insights provider stub.** Correct source in principle, closed today. Keep the interface, build nothing.
4. **Optional paid provider, off by default, only if the user accepts the undisclosed sourcing.** CompSniper is cheapest and has GBP. Flipzi is better matched to cards and conditions but costs EUR 99/month. PokeTrace has tighter reuse terms at a similar price.
5. **Aggregate-only services.** Reference figures only. They cannot meet the ten-sales requirement and must never be stored as transactions.

Do not scrape eBay.

---

## B. eBay listing feasibility

### B1. Call sequence

VERIFIED: https://developer.ebay.com/api-docs/sell/static/inventory/inventory-item-to-offer.html

1. Once per account: `optInToProgram` with `SELLING_POLICY_MANAGEMENT`, then create payment, fulfilment and return policies.
2. Once per account: `createInventoryLocation`, which gives a `merchantLocationKey`.
3. Per card: `createOrReplaceInventoryItem`, then `createOffer` (returns `offerId`), then `publishOffer` (returns the listing ID).

Many fields are optional until publish. Publish needs quantity, condition, title, description, aspects, at least one image, marketplace, format, category, all three policies, location, price and duration. VERIFIED: https://developer.ebay.com/api-docs/sell/static/inventory/publishing-offers.html

A successful `createOffer` therefore does not prove the offer can publish. Validate everything locally before requesting approval.

### B2. Authentication and prerequisites

| Item | Status | Source |
|---|---|---|
| Inventory and Media API calls use the `sell.inventory` scope. | VERIFIED | https://developer.ebay.com/develop/api/spec/inventory_api.json and https://developer.ebay.com/develop/api/spec/media_api.json |
| Policy setup needs an Account API scope, probably `sell.account`. | INFERRED: spec URL tried returned 404 | - |
| Access token lasts 7,200 seconds (2 hours). Refresh token lasts 47,304,000 seconds (about 18 months). Both are sample-response values, so store the returned expiry. | VERIFIED | https://developer.ebay.com/support/knowledge-base/5075 |
| Refreshing does not issue a new refresh token, so consent must be repeated about every 18 months. | INFERRED from the sample response | same page |
| A changed eBay username or password, user revocation or eBay support action can invalidate the refresh token early (`invalid_grant`). | VERIFIED | https://developer.ebay.com/support/knowledge-base/5218 |
| `redirect_uri` is an eBay-issued RuName, not a raw URL. | VERIFIED | https://developer.ebay.com/support/knowledge-base/5075 |
| A LAN-only app can complete consent by having the user paste the final redirect URL or code, because the redirect happens in the browser. | INFERRED | - |
| Business policies apply per marketplace. | VERIFIED | https://developer.ebay.com/api-docs/sell/static/seller-accounts/business-policies.html |
| UK private accounts can still use business policies in a web browser, though not in the app. | VERIFIED | https://www.ebay.co.uk/sellercentre/postage/simple-delivery?targetgroup=C2C |

### B3. Category and condition

- Category **183454**, Collectible Card Games individual cards. VERIFIED as the category eBay names for the card rules: https://developer.ebay.com/updates/newsletter/q4_2023. eBay UK URLs for Pokémon singles also use 183454 (INFERRED: seen in search results; the category page returned 403).
- New listings accept only 2750 (Graded) or 4000 (Ungraded), with condition descriptors required. VERIFIED: https://developer.ebay.com/updates/newsletter/q4_2023
- In the Inventory API, ungraded is `condition: USED_VERY_GOOD` plus `conditionDescriptors`. VERIFIED: https://developer.ebay.com/develop/api/spec/inventory_api.json
- Descriptor name is `40001` (Card Condition). VERIFIED: https://developer.ebay.com/api-docs/user-guides/static/mip-user-guide/mip-enum-condition-descriptor-ids-for-trading-cards.html

| Our condition | eBay label | Value ID | Fit |
|---|---|---|---|
| Near Mint | Near Mint or Better | `400010` | Direct |
| Lightly Played | Lightly Played (Excellent) | `400015` | Direct |
| Moderately Played | Moderately Played (Very Good) | `400016` | Direct |
| Heavily Played | Heavily Played (Poor) | `400017` | Direct |
| Damaged | none documented for the API | none | **Gap** |

IDs VERIFIED on the descriptor page above. That page names no marketplaces, so validity on EBAY_GB is INFERRED. Values `400011` to `400013` are for the sports and non-sport categories, not 183454.

**The Damaged gap.** eBay UK's own guidelines define Damaged as a separate grade below Heavily Played for collectible card games. VERIFIED: https://pages.ebay.co.uk/cardconditions/. The API table has no matching ID. Either the table is out of date or the option is not offered to API callers (UNKNOWN).

**Design:** call the Metadata API `getItemConditionPolicies` for EBAY_GB, filtered to 183454, at setup and cache the allowed values. It returns condition descriptors with IDs where they apply. VERIFIED: https://developer.ebay.com/develop/api/spec/metadata_api.json. If no Damaged value comes back, refuse to publish Damaged cards through the API. Do not silently list them as Heavily Played, which eBay defines as a better grade.

Example payload (INFERRED from the documented fields):

```json
{
  "condition": "USED_VERY_GOOD",
  "conditionDescriptors": [{ "name": "40001", "values": ["400015"] }]
}
```

Required item specifics for 183454 on EBAY_GB are UNKNOWN. Fetch them with the Taxonomy API `getItemAspectsForCategory`; do not hardcode them.

### B4. Images

| Claim | Status | Source |
|---|---|---|
| Self-hosted image URLs are allowed, but must be HTTPS. | VERIFIED | https://developer.ebay.com/develop/api/spec/inventory_api.json |
| `createImageFromUrl` also needs an external HTTPS server that eBay can reach. | VERIFIED | https://developer.ebay.com/api-docs/sell/static/inventory/managing-image-media.html |
| `createImageFromFile` uploads a local file as multipart form data and returns an eBay-hosted URL for `product.imageUrls`. | VERIFIED | same page |
| Its host is `apim.ebay.com`, not `api.ebay.com`. POST calls are limited to 50 per 5 seconds per user. | VERIFIED | https://developer.ebay.com/develop/api/spec/media_api.json |
| Accepts JPG, GIF, PNG, BMP, TIFF, AVIF, HEIC and WEBP. The error examples show 12 MB, and height plus width of 15,000 px. | VERIFIED | https://developer.ebay.com/api-docs/sell/static/inventory/managing-image-media.html |
| Most categories allow up to 24 images. | VERIFIED | same page |
| Unused uploads are purged after 30 days. Images in an active listing stay available. | VERIFIED | https://developer.ebay.com/updates/newsletter/q2_2025 and https://developer.ebay.com/develop/api/spec/media_api.json |
| Images below 500 px on the longest side risk rejection. | INFERRED: search excerpt | https://developer.ebay.com/devzone/XML/docs/Reference/ebay/types/PictureDetailsType.html |
| Trading API `UploadSiteHostedPictures` was decommissioned on 30 September 2026. Some eBay docs, including the Inventory spec, still recommend it. | VERIFIED | https://developer.ebay.com/devzone/xml/docs/ReleaseNotes.html |

**Answer:** the server can stay LAN-only. It makes an outbound upload with `createImageFromFile`. Upload after approval, or store the expiry and re-upload if an approval waits too long.

### B5. Managing listings afterwards

- Listings created through the Inventory API cannot be edited in Seller Hub or other listing tools. Changes must go through the Inventory API. VERIFIED: https://developer.ebay.com/api-docs/sell/inventory/overview.html
- Whether the Trading API can revise them: INFERRED no, from the same statement.
- Each listing can be revised up to 250 times per calendar day. VERIFIED: https://developer.ebay.com/develop/api/spec/inventory_api.json
- `updateOffer` replaces the whole offer, so read, modify and send everything. VERIFIED: same spec
- `withdrawOffer` ends the listing and keeps the offer as unpublished. VERIFIED: same spec

The user cannot correct a typo in Seller Hub, so the bot needs at least withdraw, and ideally edit.

### B6. Avoiding duplicate publication

VERIFIED facts, all from https://developer.ebay.com/develop/api/spec/inventory_api.json:

- `getOffers` takes a required `sku` (50 characters maximum) and optional `marketplace_id` and `format`.
- Offer status is `PUBLISHED` or `UNPUBLISHED`. Published offers include `listing.listingId` and `listing.listingStatus` (ACTIVE, OUT_OF_STOCK, INACTIVE, ENDED, EBAY_ENDED, NOT_LISTED).
- The SKU, marketplace and format combination must be unique (error 25729, documented on `bulkCreateOffer`).

Recommended procedure (INFERRED):

1. Generate one SKU per workflow and save it before the first eBay call.
2. Save `offerId` as soon as `createOffer` returns.
3. Save state `PUBLISHING` before calling `publishOffer`.
4. After any timeout, 5xx or restart, call `getOffers` for the SKU. If published, save the listing ID and stop. If unpublished, retry with the same `offerId`. If there is no offer, create one.
5. If the check itself fails, do not retry. Alert the user.

UNKNOWN: the response of `getOffers` for a SKU with no offers (the spec lists a generic 404), the effect of publishing an already published offer, and any delay before a new listing appears. This check does not find listings the user made by hand.

### B7. Selling on eBay UK as a private seller

| Claim | Status | Source |
|---|---|---|
| Simple Delivery is the only delivery method for UK private sellers on eligible items up to GBP 750. | VERIFIED | https://www.ebay.co.uk/help/selling/posting-items/setting-postage-options/simple-delivery?id=5575 |
| It is optional for some trading-card sub-categories at GBP 20 or under, typically letter-sized and 100g or less. | VERIFIED | https://www.ebay.co.uk/sellercentre/postage/simple-delivery?targetgroup=C2C |
| Whether the Inventory API supports it, or accepts a private seller's own fulfilment policy above GBP 20. | UNKNOWN: neither eBay page mentions APIs. Forum excerpts suggest tool vendors struggled (INFERRED). | - |
| Anyone buying items to resell must register as a business seller. | VERIFIED | https://www.ebay.co.uk/help/policies/selling-policies/business-seller-policy?id=4710 |

Confirm the account type before Phase 6. For a private account, test one real, approved listing over GBP 20 early, because Sandbox may not reproduce this rule. A business account appears to avoid the issue, since both pages describe the requirement for private sellers only (INFERRED).

### B8. Sandbox limitations

- Known gaps include gallery images, Out of Stock Control, billing, order emails, missing catalogue products, and fees that may differ from Production. `ConditionDescription` is not displayed on item pages. VERIFIED (updated December 2024): https://developer.ebay.com/support/kb-article?KBid=684
- Media API Sandbox data is static and sometimes mocked. VERIFIED: https://developer.ebay.com/api-docs/commerce/media/static/overview.html. Whether image upload works end to end there is UNKNOWN.
- A user reported that a new Sandbox seller could not opt in to business policies in the UI, and that `optInToProgram` fixed it. The same user then hit an unresolved "Invalid ShippingPackage" error at publish. VERIFIED as a user report only: https://community.ebay.com/forum/account-inventory-catalog-and-compliance-57960/topic/cannot-opt-in-new-sandbox-user-to-business-policies-catch-22-468441/
- Whether trading-card descriptors validate on Sandbox EBAY_GB is UNKNOWN.

A Sandbox pass will not prove that production images, conditions or UK postage work.

---

## C. Pages that would not load

| Page | Result |
|---|---|
| https://developer.ebay.com/api-docs/buy/marketplace-insights/overview.html | Sign-in page; used the spec instead |
| https://developer.ebay.com/develop/get-started/api-deprecation-status | 403 |
| https://developer.ebay.com/join/api-license-agreement and https://developer.ebay.com/products/license | 403 to the fetch tool; the first was later read in a browser (A5) |
| https://developer.ebay.com/api-docs/buy/browse/overview.html and the Browse search method page | 403 |
| https://developer.ebay.com/develop/guides/sell/authorization, the OAuth guide pages, https://developer.ebay.com/develop/tools/sandbox | 403; used knowledge-base pages |
| https://api.cardmarket.com/ws/documentation | 410 |
| https://flipzi.io/terms | 404 |

## D. Checks still needed

1. User asks eBay whether hand-entered sold prices may inform the user's own listing prices (A5).
2. User confirms whether the eBay account is private or business.
3. With credentials: `getItemConditionPolicies` and `getItemAspectsForCategory` for 183454 on EBAY_GB.
4. With credentials: one `createImageFromFile` upload.
5. Whether publish succeeds on the user's account under Simple Delivery.
