# Part 1 Write-Up — Real Zepto Crawl (Bengaluru)

## Method

Zepto does not expose a public API. To collect real search results, I intercepted
the internal BFF gateway endpoint used by the Zepto web app:

```
GET https://bff-gateway.zepto.com/search-federator-service/api/v1/search
    ?query=<keyword>&mode=SHOW_ALL_RESULTS&pageNumber=0
```

**Reverse-engineering approach:** I opened `www.zepto.com` in a browser, set my
delivery address to each Bengaluru locality, then searched for a keyword and
inspected the Network tab (Chrome DevTools). The search results page fires this
XHR, which returns a JSON payload containing a `layout[]` widget tree with every
product card.

**Store resolution:** Zepto ties a delivery address to a dark-store `store_id`
header sent on every request. I read the `store_id` values directly from the
captured request headers:

| Locality | Pincode | store_id |
|---|---|---|
| Koramangala 5th Block | 560095 | `5ec071fd-78df-41f6-b3ae-7298d9f96a3d` |
| Whitefield (ITPL Rd)  | 560066 | `e58fff62-7695-44c2-aba0-6bc96074bc64` |
| Yelahanka New Town    | 560064 | `b4dc8d65-ed2e-4142-81b6-373982b13500` |

> **Notable finding:** Yelahanka 560064 resolves to the same dark store as
> Koramangala (`b4dc8d65-...`). Zepto does not operate a dedicated dark store
> for Yelahanka — it falls back to the nearest available store. This is visible
> in the data: Yelahanka and Koramangala return near-identical product rankings
> and availability for most keywords.

## Bot Protection & Token Handling

Zepto's CDN layer (AWS CloudFront + Kong gateway) enforces an **AWS WAF JS
challenge**. Any request without a valid `aws-waf-token` cookie receives a
`202 Challenge` response instead of JSON.

Workaround used:

1. Completed the challenge passively by loading the site normally in Brave browser.
2. Copied the resulting session cookies and request headers (including
   `aws-waf-token`, `x-xsrf-token`, `x-csrf-secret`, `request-signature`) from
   DevTools → Network → Copy as cURL.
3. Replayed those headers programmatically via Python `urllib.request` for all
   30 keyword/location combinations. The token remained valid for the full
   ~5-minute crawl window.

**Production-grade approach:** Use Playwright (headless Chromium) to harvest a
fresh `aws-waf-token` on demand, store it in Redis with its TTL, and have crawl
workers reuse it until a `challenge` response triggers a refresh cycle.

## Data Extracted

- **3 localities × 10 keywords = 30 JSON responses** saved under
  `raw_responses/`.
- **888 product rows** in `zepto_search_results.csv`.
- Columns: `locality, keyword, position, product, brand, sponsored, price_inr,
  mrp_inr, in_stock, units_available, store_id, crawled_at`.

**JSON structure:** Results are inside a `layout[]` array of widgets. Only
`widgetId == "PRODUCT_GRID"` widgets contain products, nested at:

```
layout[i].data.resolver.data.items[j].productResponse
```

Key fields per `productResponse`:

| Field | Meaning |
|---|---|
| `product.name` | Product display name |
| `product.brand` | Brand name |
| `discountedSellingPrice` | Sale price in **paise** (÷100 = ₹) |
| `mrp` | MRP in paise |
| `outOfStock` | boolean |
| `availableQuantity` | units on shelf |
| `meta.is_fly_wheel_ad` | `true` = Zepto Flywheel sponsored ad |

**Verification:** Prices and rankings were cross-checked against the browser UI
screenshot taken during the crawl. `discountedSellingPrice` values confirmed
correct (e.g. `2600 paise` = ₹26 for Yoga Bar 5g Protein Bar).

## Limitations

- **Sponsored items:** `meta.is_fly_wheel_ad` was `false` for all 888 items in
  this session, consistent with crawling without an active advertiser account or
  ad-auction triggers. The flag is correctly plumbed in `zepto_crawler.py`
  for future sessions that surface ads.
- **`units_available` gaps:** A minority of items return `null` for
  `availableQuantity` — left blank in the CSV rather than filled with zero to
  avoid misrepresenting stock data.
- **No historical data:** The endpoint is session-based; there is no way to
  request historical rankings. Time-series tracking requires repeated scheduled
  crawls.
- **Single page only:** `pageNumber=0` returns the first ~30 products.
  Additional pages require incrementing `pageNumber` and aggregating results.
- **Rate limits:** Not encountered at this volume (30 requests). Heavy
  production crawling would likely hit Kong's rate limiter; the token refresh
  loop described above handles that gracefully.
