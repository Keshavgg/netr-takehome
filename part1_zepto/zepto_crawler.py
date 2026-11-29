#!/usr/bin/env python3
"""
zepto_crawler.py  —  Part 1  (Netr Take-Home)
==============================================
Reusable script that crawls Zepto's internal BFF search endpoint and writes
results to zepto_search_results.csv.

REQUIREMENTS
------------
- Python 3.8+  (stdlib only, no pip installs)
- A valid browser session captured from www.zepto.com DevTools (see SETUP below)

SETUP
-----
1.  Open www.zepto.com in Chrome/Brave.
2.  Set your delivery address to the target locality.
3.  Search for any keyword → open DevTools → Network tab.
4.  Find a "search?query=..." request.
5.  Right-click → Copy → Copy as cURL (bash).
6.  Extract the following values from that cURL command and paste them below
    (or export them as environment variables):

        ZEPTO_COOKIE          full Cookie: header value
        ZEPTO_XSRF_TOKEN      x-xsrf-token header value
        ZEPTO_CSRF_SECRET     x-csrf-secret header value
        ZEPTO_REQUEST_SIG     request-signature header value
        ZEPTO_STORE_ID        store_id header value

USAGE
-----
    # Using environment variables (recommended):
    export ZEPTO_COOKIE="aws-waf-token=...; _session=..."
    export ZEPTO_STORE_ID="5ec071fd-78df-41f6-b3ae-7298d9f96a3d"
    python3 zepto_crawler.py

    # Or set HARDCODED_SESSION below and run directly.
"""

import csv
import json
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# CONFIGURATION — fill these in or export as env vars
# ---------------------------------------------------------------------------

HARDCODED_SESSION = {
    # Paste values from DevTools here, or leave empty and use env vars.
    "cookie": "",
    "xsrf_token": "",
    "csrf_secret": "",
    "request_signature": "",
}

LOCALITIES = [
    {
        "name": "Koramangala 5th Block",
        "locality": "Koramangala 5th Block, Bengaluru 560095",
        "store_id": "5ec071fd-78df-41f6-b3ae-7298d9f96a3d",
    },
    {
        "name": "Whitefield ITPL",
        "locality": "Whitefield (ITPL Main Road), Bengaluru 560066",
        "store_id": "e58fff62-7695-44c2-aba0-6bc96074bc64",
    },
    {
        "name": "Yelahanka New Town",
        "locality": "Yelahanka New Town, Bengaluru 560064",
        "store_id": "b4dc8d65-ed2e-4142-81b6-373982b13500",
    },
]

KEYWORDS = [
    "protein bar",
    "muesli",
    "peanut butter",
    "greek yogurt",
    "dark chocolate",
    "chips",
    "energy drink",
    "ice cream",
    "paneer",
    "cold coffee",
]

OUTPUT_CSV = "zepto_search_results.csv"
DELAY_BETWEEN_REQUESTS = 1.5   # seconds — be a polite crawler
MAX_RETRIES = 3
BASE_URL = "https://bff-gateway.zepto.com/search-federator-service/api/v1/search"

FIELDNAMES = [
    "locality", "keyword", "position", "product", "brand",
    "sponsored", "price_inr", "mrp_inr", "in_stock",
    "units_available", "store_id", "crawled_at",
]

# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------

def get_session() -> dict:
    """Return session credentials from env vars or hardcoded fallback."""
    return {
        "cookie":             os.environ.get("ZEPTO_COOKIE",       HARDCODED_SESSION["cookie"]),
        "xsrf_token":         os.environ.get("ZEPTO_XSRF_TOKEN",   HARDCODED_SESSION["xsrf_token"]),
        "csrf_secret":        os.environ.get("ZEPTO_CSRF_SECRET",  HARDCODED_SESSION["csrf_secret"]),
        "request_signature":  os.environ.get("ZEPTO_REQUEST_SIG",  HARDCODED_SESSION["request_signature"]),
    }


def build_headers(session: dict, store_id: str) -> dict:
    return {
        "accept":               "application/json, text/plain, */*",
        "accept-encoding":      "gzip, deflate, br",
        "accept-language":      "en-GB,en-US;q=0.9,en;q=0.8",
        "app_sub_platform":     "WEB",
        "app_version":          "18.2.11",
        "appversion":           "18.2.11",
        "auth_from_cookie":     "true",
        "auth_revamp_flow":     "v2",
        "cookie":               session["cookie"],
        "origin":               "https://www.zepto.com",
        "referer":              "https://www.zepto.com/",
        "store_id":             store_id,
        "user-agent":           (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "x-csrf-secret":        session["csrf_secret"],
        "x-xsrf-token":         session["xsrf_token"],
        "request-signature":    session["request_signature"],
    }

# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def fetch_search(keyword: str, store_id: str, session: dict, page: int = 0) -> dict:
    """Fetch a single search results page. Returns parsed JSON dict."""
    import urllib.parse
    params = urllib.parse.urlencode({
        "query": keyword,
        "mode": "SHOW_ALL_RESULTS",
        "pageNumber": str(page),
    })
    url = f"{BASE_URL}?{params}"
    headers = build_headers(session, store_id)

    for attempt in range(1, MAX_RETRIES + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read()
                # Content-Encoding: gzip is handled transparently by urllib
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 202:
                print(f"  ⚠ WAF challenge (202) on attempt {attempt}. "
                      "Refresh your aws-waf-token cookie and re-run.")
                sys.exit(1)
            elif e.code in (429, 503) and attempt < MAX_RETRIES:
                wait = 5 * attempt
                print(f"  Rate-limited ({e.code}), waiting {wait}s…")
                time.sleep(wait)
            else:
                raise
        except Exception as e:
            if attempt < MAX_RETRIES:
                time.sleep(2 * attempt)
            else:
                raise

# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def paise_to_inr(paise):
    if paise is None:
        return ""
    return round(paise / 100, 2)


def parse_items(data: dict) -> list:
    """
    Walk layout[] and collect every productResponse in PRODUCT_GRID widgets.

    Widget structure:
        layout[i].widgetId == "PRODUCT_GRID"
            .data.resolver.data.items[j].productResponse
                .product.name
                .product.brand
                .discountedSellingPrice   (paise)
                .mrp                      (paise)
                .outOfStock               (bool)
                .availableQuantity        (int | null)
                .meta.is_fly_wheel_ad     (bool) — sponsored = True
    """
    all_items = []
    for widget in data.get("layout", []):
        if widget.get("widgetId") != "PRODUCT_GRID":
            continue
        items = (
            widget.get("data", {})
            .get("resolver", {})
            .get("data", {})
            .get("items", [])
        )
        for it in items:
            pr = it.get("productResponse")
            if not pr:
                continue

            meta = pr.get("meta") or {}
            prod = pr.get("product") or {}

            # Sponsored flag — Zepto Flywheel ad system
            sponsored = "yes" if meta.get("is_fly_wheel_ad") else "no"

            price_paise = pr.get("discountedSellingPrice") or pr.get("sellingPrice") or 0
            mrp_paise   = pr.get("mrp") or 0
            units       = pr.get("availableQuantity")

            all_items.append({
                "product":         prod.get("name", "").strip(),
                "brand":           prod.get("brand", "").strip(),
                "sponsored":       sponsored,
                "price_inr":       paise_to_inr(price_paise),
                "mrp_inr":         paise_to_inr(mrp_paise),
                "in_stock":        "no" if pr.get("outOfStock") else "yes",
                "units_available": units if units is not None else "",
            })
    return all_items

# ---------------------------------------------------------------------------
# Main crawl loop
# ---------------------------------------------------------------------------

def main():
    session = get_session()
    if not session["cookie"]:
        print(
            "ERROR: No session cookie found.\n"
            "Set ZEPTO_COOKIE env var or fill HARDCODED_SESSION in this script.\n"
            "See SETUP section at the top of this file."
        )
        sys.exit(1)

    crawled_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    total_rows = 0

    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()

        for loc in LOCALITIES:
            for keyword in KEYWORDS:
                print(f"⏳  {loc['name']:25s} | {keyword}")
                try:
                    data = fetch_search(keyword, loc["store_id"], session)
                except Exception as e:
                    print(f"  ✗ FAILED: {e}")
                    continue

                items = parse_items(data)

                for pos, item in enumerate(items, start=1):
                    writer.writerow({
                        "locality":        loc["locality"],
                        "keyword":         keyword,
                        "position":        pos,
                        "product":         item["product"],
                        "brand":           item["brand"],
                        "sponsored":       item["sponsored"],
                        "price_inr":       item["price_inr"],
                        "mrp_inr":         item["mrp_inr"],
                        "in_stock":        item["in_stock"],
                        "units_available": item["units_available"],
                        "store_id":        loc["store_id"],
                        "crawled_at":      crawled_at,
                    })
                    total_rows += 1

                print(f"  ✓  {len(items)} products written")
                time.sleep(DELAY_BETWEEN_REQUESTS)

    print(f"\n✅  Done! {total_rows} rows → {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
