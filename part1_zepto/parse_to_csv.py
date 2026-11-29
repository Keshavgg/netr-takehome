#!/usr/bin/env python3
"""
parse_to_csv.py  —  Zepto Part 1
Parses 30 raw JSON search responses → zepto_search_results.csv

Usage:
    cd part1_zepto/
    python3 parse_to_csv.py
"""

import json
import csv
import glob
import os

LOCALITIES = {
    "koramangala": {
        "locality": "Koramangala 5th Block, Bengaluru 560095",
        "store_id": "5ec071fd-78df-41f6-b3ae-7298d9f96a3d",
    },
    "whitefield": {
        "locality": "Whitefield (ITPL Main Road), Bengaluru 560066",
        "store_id": "e58fff62-7695-44c2-aba0-6bc96074bc64",
    },
    "yelahanka": {
        "locality": "Yelahanka New Town, Bengaluru 560064",
        "store_id": "b4dc8d65-ed2e-4142-81b6-373982b13500",
    },
}

CRAWLED_AT = "2026-11-29T07:17:00Z"

FIELDNAMES = [
    "locality",
    "keyword",
    "position",
    "product",
    "brand",
    "sponsored",
    "price_inr",
    "mrp_inr",
    "in_stock",
    "units_available",
    "store_id",
    "crawled_at",
]


def paise_to_inr(paise):
    """Convert paise to INR. Zepto stores prices in paise (1 INR = 100 paise)."""
    if paise is None:
        return ""
    # Sanity: if already small (≤500) it may already be in INR — but Zepto is paise
    return round(paise / 100, 2)


def parse_items(data: dict) -> list:
    """Walk layout[] and collect every productResponse in PRODUCT_GRID widgets."""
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
            pr = it.get("productResponse", {})
            if not pr:
                continue

            meta = pr.get("meta", {}) or {}
            prod = pr.get("product", {}) or {}

            # Sponsored: Zepto uses Flywheel ad flag
            sponsored = "yes" if meta.get("is_fly_wheel_ad") else "no"

            # Price — stored in paise
            price_paise = pr.get("discountedSellingPrice") or pr.get("sellingPrice") or 0
            mrp_paise = pr.get("mrp", 0) or 0

            in_stock = "no" if pr.get("outOfStock") else "yes"
            units = pr.get("availableQuantity", "")

            all_items.append(
                {
                    "product": prod.get("name", "").strip(),
                    "brand": prod.get("brand", "").strip(),
                    "sponsored": sponsored,
                    "price_inr": paise_to_inr(price_paise),
                    "mrp_inr": paise_to_inr(mrp_paise),
                    "in_stock": in_stock,
                    "units_available": units if units is not None else "",
                }
            )
    return all_items


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    raw_dir = os.path.join(script_dir, "raw_responses")
    out_csv = os.path.join(script_dir, "zepto_search_results.csv")

    rows_written = 0

    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()

        for prefix, loc_info in LOCALITIES.items():
            pattern = os.path.join(raw_dir, f"{prefix}_*.json")
            files = sorted(glob.glob(pattern))

            if not files:
                print(f"WARNING: no files found for prefix '{prefix}'")
                continue

            for path in files:
                basename = os.path.basename(path)
                # Strip prefix + underscore + ".json"
                kw_raw = basename[len(prefix) + 1 : -5]
                keyword = kw_raw.replace("_", " ")

                with open(path, encoding="utf-8") as jf:
                    try:
                        data = json.load(jf)
                    except json.JSONDecodeError as e:
                        print(f"ERROR parsing {basename}: {e}")
                        continue

                items = parse_items(data)

                for pos, item in enumerate(items, start=1):
                    writer.writerow(
                        {
                            "locality": loc_info["locality"],
                            "keyword": keyword,
                            "position": pos,
                            "product": item["product"],
                            "brand": item["brand"],
                            "sponsored": item["sponsored"],
                            "price_inr": item["price_inr"],
                            "mrp_inr": item["mrp_inr"],
                            "in_stock": item["in_stock"],
                            "units_available": item["units_available"],
                            "store_id": loc_info["store_id"],
                            "crawled_at": CRAWLED_AT,
                        }
                    )
                    rows_written += 1

                print(f"  {prefix:15s} | {keyword:20s} → {len(items):3d} products")

    print(f"\n✅  CSV written: {out_csv}")
    print(f"   Total rows: {rows_written}")


if __name__ == "__main__":
    main()
