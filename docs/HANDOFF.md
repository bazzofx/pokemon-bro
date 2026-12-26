# Handoff: where the project stands

Last updated 2026-12-26. Phases 1 to 5 of 8 are built. The eBay developer account is approved and Phase 6 has started: Sandbox sign-in and a read-only check are built, but not yet run with real keys. **Live API publishing is blocked by an eBay rule for private sellers** (see Phase 6). Approved cards can be uploaded to eBay as drafts with a CSV file.

## What works

The Telegram bot (`pokebro2027bot`) takes a card from link to approved listing:

1. You send a PriceCharting card link.
2. Obscura reads the card page. The bot replies with the average, median, range and three suggested prices from the ten newest ungraded sales. If PriceCharting shows a bot check, the bot names the card from its link and asks you for the price in pounds.
3. You choose the condition and send front and back photos.
4. AI (OpenRouter) writes the eBay title and description. The app rejects text with wrong details or claims it can't verify.
5. The card is added to `data/Pokemon_eBay_Sales_Tracker.xlsx` as "On queue".
6. You edit the title, description or price, then approve or cancel. Approved cards stay "On queue". Nothing is sent to eBay.
7. `/csv` sends a file of approved cards to upload in Seller Hub Reports as drafts. Steps are in the [README](../README.md#upload-to-ebay-with-a-csv-file).

## How far it has been tested

| Part | Status |
| --- | --- |
| Automated tests | 340 pass, with Telegram, OpenRouter, BasePic and eBay mocked |
| Link, prices, condition and photos | Confirmed by the owner in the real bot. **Since 2026-12-26 17:46 PriceCharting shows Obscura a Cloudflare bot check**, so the bot asks for the price. That path was run with the real Metapod link and real AI on a copy of the database, with Telegram faked |
| AI title and description | Real calls work with `deepseek/deepseek-v4.1-flash-1214` (4 of 4); not yet tried from the bot. The free Intellect 4 model was busy half the time |
| Excel sheet | Checked by the tests; not yet opened in Excel itself |
| eBay CSV | Built from the real Squirtle card and read back correctly; **never uploaded to eBay**. The UK header is inferred from eBay's US template |
| Photo links from BasePic | One generated picture uploaded to the real service and opened as a JPEG on 2026-12-26; no real card photo sent, not tried from the bot, and eBay has not fetched one |
| Photo links from own server | Real upload with test pictures works (about 3 seconds) and the links open publicly; eBay has not fetched one yet. The server was down (Cloudflare error 522) later on 2026-12-26 |
| eBay Sandbox sign-in and check | Mocked tests only; eBay's real server rejected made-up keys as expected |
| Docker image and Unraid | Never built; Docker was not running on the development PC |

## To do before Phase 6

- [x] Add `OPENROUTER_API_KEY` to `.env`.
- [ ] Optionally set `USD_TO_GBP_RATE`.
- [ ] Restart the app, send `/queue` and tap "Write listing for card 1" to finish the Squirtle test card.
- [ ] Save eBay UK's own drafts template as `data/ebay_draft_template.csv`, then upload a one-card `/csv` file as the first test.
- [ ] If eBay drafts arrive without photos, add a Cloudflare rule that skips Browser Integrity Check and bot checks for `cybersamurai.co.uk/cards/*`. A request calling itself Java got HTTP 403 there.
- [ ] **Urgent, server security:** on 2026-12-26 two website containers on the photo server were found compromised (`xheaders_v2`: crypto miner; `girasolsocial_v1.4`: open remote shells). Contain and rebuild them, and turn off root password logins.
- [ ] Before moving to Unraid: the Docker image needs `openssh-client`, the bot's key (`pokebro_photos`) and a `known_hosts` file.
- [ ] Open the Excel sheet and check the Dashboard totals.
- [ ] Ask eBay whether sold prices may inform your own listing prices. Its API licence bars using eBay content to suggest prices without written consent. See [architecture-and-feasibility.md](architecture-and-feasibility.md).
- [ ] Put the project in git. There is no version history or backup yet.

## Phase 6: eBay

- **Owner's decision, 2026-12-26:** use the CSV upload for now; API work is paused. `/csv` uploads photos to BasePic (`PHOTO_HOST=basepic`). Without `BASEPIC_API_KEY`, its terms delete them after 15 days. Pasted links still work: `/csv 1 FRONT-LINK BACK-LINK`.
- **Private or business:** eBay UK's [business seller policy](https://www.ebay.co.uk/help/policies/selling-policies/business-seller-policy?id=4710) says "Only business sellers are eligible to benefit from the use of third-party tools and APIs" (read on the live page 2026-12-26). The seller account is private, so do not publish through the live API unless it becomes a business account or eBay agrees in writing. The page does not say whether Seller Hub's own CSV upload counts as a third-party tool. No publishing code is written, and the client only knows the Sandbox hosts.
- **Developer account:** approved 2026-12-26. Put the Sandbox client ID, client secret and RuName in `.env`, never in chat, then follow [the README](../README.md#connect-to-ebays-sandbox).
- **Next:** run `signin` and `check`. Then build Sandbox publishing: program opt-in, policies, location, photo, offer, publish.
- **Before any live key works:** eBay requires each app to subscribe to [account deletion notices](https://developer.ebay.com/marketplace-account-deletion) or claim an exemption for not storing eBay user data.
- **Seller account:** private. UK private sellers must use Simple Delivery for most items, and it is unknown whether the Inventory API supports it. It is optional for some trading cards at £20 or under, so test one of those first. One [developer's report](https://ad-nav.co.uk/blog/sotheby-policy-and-the-listing) (June 2026) says Inventory API listings showed Simple Delivery once a placeholder postage policy had been made by hand in Seller Hub; policies naming carriers replaced it, and calculated postage was refused. Anyone buying cards to resell must register as a business.
- **Photo server:** `/srv/cardphotos/cards` on the owner's Linode, linked from `/var/www/cybersamurai.co.uk/cards` and served at `https://cybersamurai.co.uk/cards/`. The bot logs in as `cardphotos`, which can add photos but not list, read, delete, open a shell or tunnel (`/etc/ssh/sshd_config.d/cardphotos.conf`). Its disk was 95% full (1.3 GB free) on 2026-12-26.
- **Photos:** upload with the Media API `createImageFromFile`; the server can stay LAN-only.
- **Damaged cards:** no documented condition value, so block them unless eBay's live policy call returns one.
- **CSV drafts:** a card already uploaded by CSV may exist on eBay as a draft or listing. Do not also publish it through the API; `listings.exported_at` shows which cards were exported.
- **Duplicates:** the SKU is already saved per card. After any failed publish, check `getOffers` for it before retrying.

Details and sources: [research/sold-data-and-ebay.md](research/sold-data-and-ebay.md).

## Start the app

```powershell
cd C:\_web_apps_2025\pokemon_ebay_autolisting; .venv\Scripts\python -m uvicorn app.main:app --port 8085
```

## Where things are

| Path | Purpose |
| --- | --- |
| `app/telegram_bot.py` | The bot and the card workflow |
| `app/integrations/pricecharting_page.py` | Reads PriceCharting pages with Obscura |
| `app/pricing.py`, `app/listing_generator.py`, `app/excel_tracker.py`, `app/ebay_csv.py`, `app/photo_links.py` | Prices, AI text, Excel, eBay upload file, photo links |
| `app/integrations/ebay.py`, `app/ebay_cli.py` | eBay Sandbox sign-in, and the check of conditions, item specifics and account |
| `app/store.py` | SQLite database and workflow states |
| `app/integrations/pricecharting.py`, `pricecharting_mock.py`, `app/cli.py` | Phase 1 API client and demo, replaced by Obscura; can be removed |
| `data/` | Database, photos, logs, the Excel sheet and the eBay sign-in (`ebay_sandbox_token.json`, keep private). Back this up |
