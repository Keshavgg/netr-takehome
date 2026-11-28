#!/usr/bin/env python3
"""
Peakfuel QuickShelf analytics.

Reads data/raw_results.jsonl and produces:
- data/metrics.json        — daily aggregate metrics per brand
- data/keyword_store.json  — keyword × store breakdown for Peakfuel
- reports/daily_summary.md — human-readable morning brief

Key metrics computed
--------------------
- Weighted Visibility Score (WVS): search-volume-weighted, position-discounted visibility
  WVS = Σ_keyword [ monthly_searches_k × Σ_store_product_appearances(discount(pos)) ]
  discount(pos) = 1/pos  (position 1 = 1.0, position 20 ≈ 0.05)
- Organic vs Sponsored split
- In-stock rate (by store, keyword)
- Competitor share (top competitor per keyword)
- Day-over-day trend flag
"""

import json
import os
import urllib.request
from collections import defaultdict
from pathlib import Path

RAW = Path("data/raw_results.jsonl")
METRICS_OUT = Path("data/metrics.json")
KW_STORE_OUT = Path("data/keyword_store.json")
REPORT_OUT = Path("reports/daily_summary.md")

BRAND = "Peakfuel"
TOP_N = 8  # "first screen"
BASE_URL = "http://127.0.0.1:8765"

# Fallback cache in case the mock server is offline during offline analysis
FALLBACK_MONTHLY_SEARCHES = {
    "protein bar": 92000, "peanut butter": 71000, "oats": 64000, "muesli": 38000,
    "whey protein": 33000, "dark chocolate": 29000, "granola": 18000, "energy bar": 16000,
    "protein cookies": 9000, "trail mix": 7000, "protein shake": 6500, "matcha powder": 2400,
}


def fetch_monthly_searches() -> dict[str, int]:
    """Dynamically fetches keyword search volumes from QuickShelf /v1/keywords API,

    with fallback to static mapping if offline.
    """
    try:
        req = urllib.request.Request(f"{BASE_URL}/v1/keywords", headers={"User-Agent": "Peakfuel-Analyser/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
            return {k["keyword"]: k["monthly_searches"] for k in data.get("keywords", [])}
    except Exception as e:
        print(f"Note: Could not reach live /v1/keywords API ({e}). Using cached search volumes.")
        return FALLBACK_MONTHLY_SEARCHES


MONTHLY_SEARCHES = fetch_monthly_searches()


def pos_discount(pos: int) -> float:
    """Higher positions are worth exponentially more."""
    return 1.0 / pos


def load_raw() -> list[dict]:
    records = []
    with open(RAW) as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records

#pruning data
def build_serps(records: list[dict]) -> dict:
    """
    Returns nested dict: serps[day][store][keyword] = {total, results: [...]}
    Uses the LAST seen page data per combo (later pages append).
    Also reconstructs full result list across pages.
    """
    # =========================================================================
    # STEP 1: First Pass — Bikhre hue raw records ko organize karna
    # Structure: pages[day][store_id][keyword][page_num] = raw_page_data
    # =========================================================================
    pages: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    for rec in records:
        day, store, kw, page = rec["day"], rec["store_id"], rec["keyword"], rec["page"]
        pages[day][store][kw][page] = rec

    # =========================================================================
    # STEP 2: Second Pass — Pages ko jodna (Stitching) & Cleanup
    # -------------------------------------------------------------------------
    # DATA FLOW IN NESTED ITEMS:
    # 1. pages.items()  -> (day="2026-11-05", stores={"S01": ..., "S02": ...})
    # 2. stores.items() -> (store="S01", kws={"protein bar": ..., "oats": ...})
    # 3. kws.items()    -> (kw="protein bar", page_map={1: page1_json, 2: page2_json, 3: page3_json})
    # =========================================================================
    serps: dict = defaultdict(lambda: defaultdict(dict))
    
    for day, stores in pages.items():
        for store, kws in stores.items():
            for kw, page_map in kws.items():
                
                # --- A. Total results count uthana (Page 1 se) ---
                p1 = page_map.get(1, {})
                total = p1.get("total", 0)
                
                # --- B. Saare pages (1, 2, 3) ke products ko ek lambi list mein jodna ---
                all_results = []
                for pg in sorted(page_map):  # pg = 1, fir 2, fir 3
                    all_results.extend(page_map[pg].get("results", []))
                
                # --- C. Deduplication: Agar API glitch se same position/rank repeat ho jaye ---
                # Example: Page 1 aur Page 2 dono pe galti se pos=8 aa gaya toh ek hi rakho
                seen_pos = set()
                deduped = []
                for r in all_results:
                    if r["position"] not in seen_pos:  # r["position"] hi shelf pe Product ka Rank hai!
                        seen_pos.add(r["position"])
                        deduped.append(r)
                
                # --- D. Final SERP screen save karo (Poora 1 to 24 slots ka view) ---
                serps[day][store][kw] = {"total": total, "results": deduped}
                
    return serps


def compute_metrics(serps: dict) -> dict:
    """
    Returns metrics[day] = {
        brands: {brand: {wvs, wvs_organic, wvs_sponsored, appearances, top8_appearances,
                         oos_count, positions: [...]}},
        keyword_detail: {kw: {brand: {positions, oos}}},
        store_detail: {store: {brand: {wvs}}},
        data_quality: {covered_combos, missing_combos}
    }
    """
    all_days = sorted(serps.keys())
    all_stores = set()
    all_kws = set(MONTHLY_SEARCHES.keys())
    for day, stores in serps.items():
        all_stores.update(stores.keys())

    out = {}

    for day in all_days:
        day_data = serps[day]
        brands_metrics: dict = defaultdict(lambda: {
            "wvs": 0.0, "wvs_organic": 0.0, "wvs_sponsored": 0.0,
            "appearances": 0, "top8_appearances": 0, "oos_count": 0,
            "positions": [],
        })
        kw_detail: dict = defaultdict(lambda: defaultdict(lambda: {"positions": [], "oos": 0}))
        store_detail: dict = defaultdict(lambda: defaultdict(float))
        covered = 0
        missing = 0

        for store, kws in day_data.items():
            for kw, data in kws.items():
                covered += 1
                vol = MONTHLY_SEARCHES.get(kw, 1)
                for item in data["results"]:
                    brand = item["brand"]
                    pos = item["position"]
                    disc = pos_discount(pos)
                    contribution = vol * disc

                    brands_metrics[brand]["wvs"] += contribution
                    brands_metrics[brand]["appearances"] += 1
                    brands_metrics[brand]["positions"].append(pos)
                    kw_detail[kw][brand]["positions"].append(pos)
                    store_detail[store][brand] += contribution

                    if pos <= TOP_N:
                        brands_metrics[brand]["top8_appearances"] += 1

                    if item.get("sponsored"):
                        brands_metrics[brand]["wvs_sponsored"] += contribution
                    else:
                        brands_metrics[brand]["wvs_organic"] += contribution

                    if not item.get("in_stock", True):
                        brands_metrics[brand]["oos_count"] += 1
                        kw_detail[kw][brand]["oos"] += 1

        # Count missing combos (store x kw we expected but got nothing)
        for store in all_stores:
            for kw in all_kws:
                if kw not in day_data.get(store, {}):
                    missing += 1

        # Round floats for readability
        for brand, m in brands_metrics.items():
            m["wvs"] = round(m["wvs"], 1)
            m["wvs_organic"] = round(m["wvs_organic"], 1)
            m["wvs_sponsored"] = round(m["wvs_sponsored"], 1)
            avg_pos = sum(m["positions"]) / len(m["positions"]) if m["positions"] else None
            m["avg_position"] = round(avg_pos, 2) if avg_pos else None
            del m["positions"]  # don't bloat JSON

        out[day] = {
            "brands": {k: dict(v) for k, v in brands_metrics.items()},
            "keyword_detail": {
                kw: {brand: dict(d) for brand, d in brands.items()}
                for kw, brands in kw_detail.items()
            },
            "store_detail": {
                store: {brand: round(wvs, 1) for brand, wvs in brands.items()}
                for store, brands in store_detail.items()
            },
            "data_quality": {"covered_combos": covered, "missing_combos": missing},
        }

    return out


def top_competitor_per_kw(metrics: dict, day: str) -> dict:
    """Returns {kw: top_competitor_brand} for a given day, excluding Peakfuel."""
    kw_detail = metrics[day]["keyword_detail"]
    result = {}
    for kw, brands in kw_detail.items():
        best_brand, best_wvs = None, -1
        vol = MONTHLY_SEARCHES.get(kw, 1)
        for brand, data in brands.items():
            if brand == BRAND:
                continue
            wvs = sum(vol * pos_discount(p) for p in data["positions"])
            if wvs > best_wvs:
                best_wvs, best_brand = wvs, brand
        result[kw] = best_brand
    return result


def generate_report(metrics: dict) -> str:
    days = sorted(metrics.keys())
    if not days:
        return "No data available."

    latest_day = days[-1]
    prev_day = days[-2] if len(days) >= 2 else None

    pf = metrics[latest_day]["brands"].get(BRAND, {})
    pf_wvs = pf.get("wvs", 0)
    pf_org = pf.get("wvs_organic", 0)
    pf_spon = pf.get("wvs_sponsored", 0)
    pf_top8 = pf.get("top8_appearances", 0)
    pf_oos = pf.get("oos_count", 0)
    pf_avg_pos = pf.get("avg_position")

    # Day-over-day
    trend_str = ""
    if prev_day:
        pf_prev = metrics[prev_day]["brands"].get(BRAND, {})
        prev_wvs = pf_prev.get("wvs", 0)
        if prev_wvs:
            delta_pct = (pf_wvs - prev_wvs) / prev_wvs * 100
            arrow = "↑" if delta_pct >= 0 else "↓"
            trend_str = f"{arrow} {abs(delta_pct):.1f}% vs {prev_day}"

    # Total WVS across all brands
    all_wvs = sum(v.get("wvs", 0) for v in metrics[latest_day]["brands"].values())
    share_pct = (pf_wvs / all_wvs * 100) if all_wvs else 0

    # Keyword losses (keywords where Peakfuel dropped vs prev day)
    kw_losses = []
    if prev_day:
        kw_now = metrics[latest_day]["keyword_detail"]
        kw_prev = metrics[prev_day]["keyword_detail"]
        for kw, vol in sorted(MONTHLY_SEARCHES.items(), key=lambda x: -x[1]):
            now_pos = kw_now.get(kw, {}).get(BRAND, {}).get("positions", [])
            prev_pos = kw_prev.get(kw, {}).get(BRAND, {}).get("positions", [])
            avg_now = sum(now_pos) / len(now_pos) if now_pos else None
            avg_prev = sum(prev_pos) / len(prev_pos) if prev_pos else None
            if avg_now and avg_prev and avg_now > avg_prev + 1:
                kw_losses.append((kw, vol, avg_prev, avg_now))

    # Top competitors per keyword
    top_comp = top_competitor_per_kw(metrics, latest_day)

    # OOS keywords
    oos_kws = []
    kw_detail = metrics[latest_day]["keyword_detail"]
    for kw, brands in kw_detail.items():
        pf_kw = brands.get(BRAND, {})
        if pf_kw.get("oos", 0) > 0:
            oos_kws.append((kw, pf_kw["oos"]))

    # Data quality
    dq = metrics[latest_day]["data_quality"]

    lines = [
        f"# Peakfuel Morning Brief — {latest_day}",
        "",
        "## Headline",
        f"| Metric | Value |",
        f"|--------|-------|",
        f"| Weighted Visibility Score (WVS) | **{pf_wvs:,.0f}** {trend_str} |",
        f"| Visibility share (all brands) | {share_pct:.1f}% |",
        f"| Organic WVS | {pf_org:,.0f} ({pf_org/pf_wvs*100:.0f}% of total) |" if pf_wvs else "| Organic WVS | 0 |",
        f"| Sponsored WVS | {pf_spon:,.0f} ({pf_spon/pf_wvs*100:.0f}% of total) |" if pf_wvs else "| Sponsored WVS | 0 |",
        f"| First-screen appearances (pos ≤ 8) | {pf_top8} |",
        f"| Avg position | {pf_avg_pos:.1f} |" if pf_avg_pos else "| Avg position | n/a |",
        f"| Out-of-stock appearances | {pf_oos} |",
        "",
    ]

    # Keyword losses section
    if kw_losses:
        lines += [
            "## 📉 Where We Lost Ground (keyword avg position worsened)",
            "| Keyword | Volume | Prev avg pos | Today avg pos | Top competitor |",
            "|---------|--------|-------------|--------------|----------------|",
        ]
        for kw, vol, prev_p, now_p in sorted(kw_losses, key=lambda x: -x[1])[:8]:
            comp = top_comp.get(kw, "?")
            lines.append(f"| {kw} | {vol:,} | {prev_p:.1f} | {now_p:.1f} | {comp} |")
        lines.append("")
    else:
        lines += ["## ✅ No significant position losses vs yesterday", ""]

    # OOS section
    if oos_kws:
        lines += [
            "## ⚠️ Out-of-Stock Alerts",
            "| Keyword | Peakfuel OOS appearances |",
            "|---------|--------------------------|",
        ]
        for kw, cnt in sorted(oos_kws, key=lambda x: -MONTHLY_SEARCHES.get(x[0], 0)):
            lines.append(f"| {kw} | {cnt} |")
        lines.append("")
    else:
        lines += ["## ✅ No out-of-stock issues detected", ""]

    # Competitor table
    lines += [
        "## 🏆 Brand Visibility Ranking (WVS)",
        "| Rank | Brand | WVS | Organic | Sponsored | Avg Pos |",
        "|------|-------|-----|---------|-----------|---------|",
    ]
    brand_rows = sorted(
        metrics[latest_day]["brands"].items(),
        key=lambda x: -x[1].get("wvs", 0),
    )
    for rank, (brand, m) in enumerate(brand_rows, 1):
        marker = " 🎯" if brand == BRAND else ""
        lines.append(
            f"| {rank} | {brand}{marker} | {m.get('wvs',0):,.0f} | "
            f"{m.get('wvs_organic',0):,.0f} | {m.get('wvs_sponsored',0):,.0f} | "
            f"{m.get('avg_position') or 'n/a'} |"
        )
    lines.append("")

    # Data quality note
    lines += [
        "## Data Quality",
        f"- Covered store×keyword combos: **{dq['covered_combos']}**",
        f"- Missing / no-data combos: **{dq['missing_combos']}** (server errors, empty responses)",
        "> Numbers where data is missing are omitted — never shown as zero.",
        "",
        "---",
        "*Generated by Peakfuel QuickShelf analytics · Keshav Jindal*",
    ]

    return "\n".join(lines)


def main():
    if not RAW.exists():
        print("ERROR: data/raw_results.jsonl not found. Run crawler.py first.")
        return

    print("Loading raw data…")
    records = load_raw()
    print(f"  {len(records)} page-records loaded")

    print("Building SERPs…")
    serps = build_serps(records)
    print(f"  {len(serps)} days of data")

    print("Computing metrics…")
    metrics = compute_metrics(serps)

    os.makedirs("data", exist_ok=True)
    os.makedirs("reports", exist_ok=True)

    with open(METRICS_OUT, "w") as f:
        json.dump(metrics, f, indent=2)
    print(f"  Metrics written to {METRICS_OUT}")

    # Keyword×store detail — just Peakfuel for readability
    kw_store_summary = {}
    for day, data in metrics.items():
        kw_store_summary[day] = {
            "keyword": {
                kw: data["keyword_detail"][kw].get(BRAND, {})
                for kw in data["keyword_detail"]
            },
            "store": {
                store: data["store_detail"][store].get(BRAND, 0)
                for store in data["store_detail"]
            },
        }
    with open(KW_STORE_OUT, "w") as f:
        json.dump(kw_store_summary, f, indent=2)
    print(f"  Keyword/store detail written to {KW_STORE_OUT}")

    report = generate_report(metrics)
    with open(REPORT_OUT, "w") as f:
        f.write(report)
    print(f"  Report written to {REPORT_OUT}")

    # Print summary to stdout
    print("\n" + "=" * 60)
    days = sorted(metrics.keys())
    latest = days[-1]
    pf = metrics[latest]["brands"].get(BRAND, {})
    print(f"LATEST DAY: {latest}")
    print(f"Peakfuel WVS:     {pf.get('wvs', 0):,.0f}")
    print(f"  Organic:        {pf.get('wvs_organic', 0):,.0f}")
    print(f"  Sponsored:      {pf.get('wvs_sponsored', 0):,.0f}")
    print(f"  Top-8 slots:    {pf.get('top8_appearances', 0)}")
    print(f"  Avg position:   {pf.get('avg_position')}")
    print(f"  OOS appearances:{pf.get('oos_count', 0)}")
    print("=" * 60)


if __name__ == "__main__":
    main()
