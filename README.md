# showy

A home-screen app for hunting cards at shows: Expedition, Aquapolis, Skyridge, WotC Black Star Promos, and the Japanese Vending and VS series. For every card it shows TCGplayer's market price, the cheapest copy listed right now, and the most recent sale, for every printing (Normal, Reverse, Holo, 1st Edition) and condition (NM, LP, MP, HP, DMG). Its mascot is a smug, slightly tsundere chibi showgirl magician who does a different trick for every condition. Everything is saved on the phone, so it keeps working with no signal.

A GitHub Actions job pulls fresh TCGplayer data every 4 hours and republishes the app on GitHub Pages. Whenever the phone is online, the app picks up the newest data; when it isn't, it uses what it saved and says how old it is.

Live at **https://oozetresscaps-afk.github.io/price-check/**

## On your phone

1. Open the link in Chrome on Android and tap **⋮ → Install app**.
2. Open it on Wi-Fi and wait until the speech bubble says everything's saved for offline.
3. Before a show, turn on airplane mode and open it once to be sure.

## What's in it

- **Search** by name or number (`33`, `33/165`, `h12`, `74a`).
- **Set chips** at the top, **condition** at the bottom. Every printing is listed, with reverse holos, holos and 1st Editions tinted so they stand out. Each card shows market price, 🛒 the cheapest listing on TCGplayer, and 🏷️ the last sale for that exact printing and condition.
- **Tap a card** for every condition side by side, recent sales, and a **🏪 Table price** box. Type what the vendor is asking and it tells you whether that beats buying online (with shipping) and what percent of market it is.
- **🤝 hagl** (top right): **Quick %** turns a vendor's price into 85%, 90% and 95% offers. **Cart** holds the cards on a vendor's table, each with its own condition and sticker price, and totals market, the cost of buying them all on TCGplayer at the lowest listing (with shipping), their stickers or a lot price, plus 85/90/95% offers on the lot. Add cards by searching in the cart or with **Add to hagl cart** on any card. The cart is saved on the phone.
- **📚 Your collection**: import your Collectr CSV export and owned cards get a ✓ badge. The **🎯 Need** and **✅ Have** chips filter to what you're missing or already own, per printing. The collection stays on the phone; it is never uploaded.

## How the data works

- **Market** comes from TCGplayer's set price guide, per printing and condition.
- **Lowest** is the cheapest live English listing in that condition, with its shipping to the US, from the 50 cheapest listings for the card. Listings change constantly, so for a big buy, tap **See it live on TCGplayer** when you have signal.
- **Sold** comes from TCGplayer's latest sales for the card. It's the item price without shipping.
- These are TCGplayer's public website feeds, not an official API, so they can change without notice. If part of a refresh fails, the job keeps the previous data so the app never goes blank. The job log in the Actions tab shows how many cards were updated.
- To refresh right before a show, open **Actions → Refresh prices and publish app → Run workflow**. A run takes about 10 to 15 minutes.

## kira: the Japanese-exclusives app

A second app lives in `app/kira/`, at **https://oozetresscaps-afk.github.io/price-check/kira/**. It covers Japanese-exclusive vintage cards TCGplayer sells (Vending, VS, web, Japanese promos and decks) with card images, TCGplayer market, cheapest listing and last sold, and the cheapest eBay Buy It Now once eBay is turned on.

- Cards turn **green** when the cheapest TCGplayer copy, shipping included, is at least 2% (and 25¢) under market in the condition you picked. **🔥 Deals** shows only those; **Sort: Best deal** puts the biggest discounts first.
- **Compare** is a cart: add the cards you're eyeing on TCGplayer and it totals TCGplayer (after your store credit, 10% by default), eBay, market, and the best mix, and says where each card is cheaper.
- Install it like showy: open the link in Chrome, **⋮ → Install app**.

The same job refreshes it every 4 hours (`PROFILE=kira` writes `app/kira/data/prices.json` and `app/kira/img/`). Its sets are in the `PROFILE == "kira"` block at the top of `scripts/update_prices.py`.

### Turning on eBay prices in kira

1. Sign in at **developer.ebay.com** with your eBay account and create an application keyset under **Production** (it's free).
2. Copy the **App ID (Client ID)** and **Cert ID (Client Secret)**.
3. In this repo, open **Settings → Secrets and variables → Actions → New repository secret** and add `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`.
4. Run **Actions → Refresh prices and publish app → Run workflow**.

eBay is checked every 12 hours to stay under its 5,000 searches a day. eBay doesn't give out sold prices through its API, so kira shows current listings and links to eBay's sold search. The job log line starting with `eBay:` says how many cards found a match.

## Making changes

Every push to `main` refreshes the data and republishes the app. Installed copies update themselves: open the app once with a connection, close it, and reopen it. When changing app files, bump `VERSION` in `app/sw.js` so phones drop the old saved copy.

```
app/                     the app (what GitHub Pages serves)
  index.html, app.js, styles.css
  sw.js                  offline support
  data/prices.json       written by the refresh job
  img/                   card images, written by the refresh job
scripts/update_prices.py the refresh job (Python, standard library only)
.github/workflows/refresh.yml
design/showgirl/         the showgirl mascot generator (not part of the app)
design/mascot/           bagl, the earlier money-bag mascot, kept for reference
```

To add sets, add their TCGplayer set IDs to `SETS` in `scripts/update_prices.py`. To change how often it refreshes, edit the `cron` line in the workflow.

Fonts: Atkinson Hyperlegible and Baloo 2, both under the SIL Open Font License.
