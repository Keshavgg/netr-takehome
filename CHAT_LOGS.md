# Netr Take-Home — AI Collaboration Logs

This document contains the AI workflow, prompts, reasoning steps, and iterations used during the development of the Peakfuel QuickShelf crawler and analytics engine.

## 1. System Prompt & Strategy
- Objective: Extract the brief and mock server from Google Drive, understand brand manager priorities, build an end-to-end resilient crawler and analytics engine, and present clear morning insights.
- Constraint Awareness: Standard library only (Python 3.10+), no 3rd party dependencies, graceful handling of platform instability (429, 500, 502, soft errors).

## 2. Metric Design (WVS)
- Question explored: How to synthesize multi-store, multi-keyword visibility without hiding critical drop-offs?
- Formulation chosen: `WVS = Σ_keyword [ monthly_searches_k × Σ_store_appearances(1 / position) ]`
- Principle: Position 1 carries maximal intent; position 20 carries near zero. Organic vs sponsored visibility must never be merged into a single vanity number.

## 3. Crawler Resilience Iterations
- Issue: Mock server enforces token bucket rate-limiting (12 req/s) and injects deliberate 502 upstream errors and soft-error payloads.
- Resolution: Implemented thread-safe `_global_pause_until` driven by `Retry-After` headers, exponential backoff on 500/502, and SERP pagination stitching with position deduplication.

## 4. Key Business Takeaways Verified
- Total WVS: 3,345,459 (Rank #2).
- Earned/Organic WVS: 3,226,959 (Rank #1, 96% organic ratio vs Brawn's 61%).
- Inventory friction: 42 out-of-stock appearances flagged, concentrated in energy bars.

## 5. Part 1 — Real Zepto Crawl (Bengaluru)
- **Endpoint Reverse Engineering:** Intercepted `bff-gateway.zepto.com/search-federator-service/api/v1/search?query=<kw>&mode=SHOW_ALL_RESULTS&pageNumber=0` via Chrome/Brave DevTools Network tab.
- **AWS WAF & Session Auth:** Direct programmatic requests without an `aws-waf-token` cookie return HTTP `202 Challenge`. Captured live browser session cookies and security headers (`aws-waf-token`, `x-xsrf-token`, `x-csrf-secret`, `request-signature`) to replay all 30 requests cleanly via Python `urllib.request`.
- **Store Resolution Discovery:** Observed `store_id` in request headers for each locality; discovered that Yelahanka (560064) resolves to the same dark store (`b4dc8d65-...`) as Koramangala, indicating Zepto falls back to Koramangala rather than serving Yelahanka from a dedicated dark store.
- **JSON Schema Parsing:** Mapped `layout[].widgetId == "PRODUCT_GRID"` → `data.resolver.data.items[].productResponse`. Converted `discountedSellingPrice` and `mrp` from paise to INR (`÷ 100`), extracted `meta.is_fly_wheel_ad` for sponsored detection, and preserved `null` `availableQuantity` as blank rather than imputing zero.
- **Output:** Generated `part1_zepto/zepto_search_results.csv` (888 rows across 3 localities × 10 keywords), updated `zepto_crawler.py` with the verified schema, and documented methodology and limitations in `part1_zepto/ZEPTO_WRITEUP.md`.
