#!/usr/bin/env python3
"""
Peakfuel QuickShelf analytics engine (SQLite-backed).

Computes all morning-brief metrics directly from `data/quickshelf.db`:
- Weighted Visibility Score (WVS): search-volume weighted, 1/position discounted
- Strictly separated Organic (Owned) vs Sponsored (Rented) WVS
- First-screen (positions 1-8) share
- Day-over-day trend and city-level split
- Competitor displacement & surge detection
- Out-of-stock (OOS) alerts (checking stock before blaming competition)
- Pre-display trust & data-coverage gate via checks.py
"""

import json
from collections import defaultdict
from pathlib import Path

from checks import run_trust_checks
from storage import DEFAULT_DB_PATH, get_conn

BRAND = "Peakfuel"
TOP_N = 8


def pos_discount(pos: int) -> float:
    return 1.0 / pos


def compute_dashboard_payload(db_path: Path = DEFAULT_DB_PATH) -> dict:
    trust = run_trust_checks(db_path)
    if not Path(db_path).exists():
        return {"trust": trust, "ready": False}

    conn = get_conn(db_path, readonly=True)
    stores = {r["store_id"]: dict(r) for r in conn.execute("SELECT * FROM stores").fetchall()}
    keywords = {r["keyword"]: r["monthly_searches"] for r in conn.execute("SELECT * FROM keywords").fetchall()}
    days = [r["day"] for r in conn.execute("SELECT DISTINCT day FROM serp_items ORDER BY day").fetchall()]

    if not days:
        conn.close()
        return {"trust": trust, "ready": False}

    rows = conn.execute(
        """
        SELECT day, store_id, keyword, position, product_id, title, brand, in_stock, sponsored
        FROM serp_items
        """
    ).fetchall()
    conn.close()

    # Aggregate daily metrics
    daily_brands = defaultdict(lambda: defaultdict(lambda: {
        "wvs": 0.0, "wvs_organic": 0.0, "wvs_sponsored": 0.0,
        "appearances": 0, "top8": 0, "oos": 0, "pos_sum": 0,
    }))
    kw_daily = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: {
        "wvs": 0.0, "wvs_organic": 0.0, "wvs_sponsored": 0.0,
        "appearances": 0, "top8": 0, "oos": 0, "pos_sum": 0,
    })))
    store_daily = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: {
        "wvs": 0.0, "wvs_organic": 0.0, "wvs_sponsored": 0.0, "oos": 0, "appearances": 0,
    })))
    sku_oos_latest = defaultdict(lambda: {"title": "", "stores": set(), "appearances": 0, "oos": 0})

    latest_day = days[-1]
    prev_day = days[-2] if len(days) >= 2 else None

    for r in rows:
        d = r["day"]
        s = r["store_id"]
        kw = r["keyword"]
        pos = r["position"]
        brand = r["brand"]
        vol = keywords.get(kw, 1)
        contrib = vol * pos_discount(pos)

        bm = daily_brands[d][brand]
        bm["wvs"] += contrib
        bm["appearances"] += 1
        bm["pos_sum"] += pos
        if pos <= TOP_N:
            bm["top8"] += 1
        if r["sponsored"]:
            bm["wvs_sponsored"] += contrib
        else:
            bm["wvs_organic"] += contrib
        if not r["in_stock"]:
            bm["oos"] += 1

        km = kw_daily[d][kw][brand]
        km["wvs"] += contrib
        km["appearances"] += 1
        km["pos_sum"] += pos
        if pos <= TOP_N:
            km["top8"] += 1
        if r["sponsored"]:
            km["wvs_sponsored"] += contrib
        else:
            km["wvs_organic"] += contrib
        if not r["in_stock"]:
            km["oos"] += 1

        sm = store_daily[d][s][brand]
        sm["wvs"] += contrib
        sm["appearances"] += 1
        if r["sponsored"]:
            sm["wvs_sponsored"] += contrib
        else:
            sm["wvs_organic"] += contrib
        if not r["in_stock"]:
            sm["oos"] += 1

        if d == latest_day and brand == BRAND:
            sku = sku_oos_latest[r["product_id"]]
            sku["title"] = r["title"]
            sku["appearances"] += 1
            if not r["in_stock"]:
                sku["oos"] += 1
                sku["stores"].add(f"{s} ({stores.get(s, {}).get('name', s)})")

    # Build 14-day trend series
    trend_series = []
    for d in days:
        pf = daily_brands[d].get(BRAND, {})
        tot_wvs = sum(v["wvs"] for v in daily_brands[d].values()) or 1.0
        pf_wvs = pf.get("wvs", 0.0)
        trend_series.append({
            "day": d,
            "wvs": round(pf_wvs),
            "wvs_organic": round(pf.get("wvs_organic", 0.0)),
            "wvs_sponsored": round(pf.get("wvs_sponsored", 0.0)),
            "share_pct": round(pf_wvs / tot_wvs * 100, 1),
            "oos": pf.get("oos", 0),
            "top8": pf.get("top8", 0),
        })

    pf_now = daily_brands[latest_day].get(BRAND, {})
    pf_prev = daily_brands[prev_day].get(BRAND, {}) if prev_day else {}
    now_wvs = pf_now.get("wvs", 0.0)
    prev_wvs = pf_prev.get("wvs", 0.0)
    dod_pct = round((now_wvs - prev_wvs) / prev_wvs * 100, 1) if prev_wvs else 0.0

    week_ago_day = days[-8] if len(days) >= 8 else days[0]
    pf_wk = daily_brands[week_ago_day].get(BRAND, {})
    wk_wvs = pf_wk.get("wvs", 0.0)
    wow_pct = round((now_wvs - wk_wvs) / wk_wvs * 100, 1) if wk_wvs else 0.0

    all_wvs_now = sum(v["wvs"] for v in daily_brands[latest_day].values()) or 1.0
    all_org_now = sum(v["wvs_organic"] for v in daily_brands[latest_day].values()) or 1.0

    # Brand leaderboard
    leaderboard = []
    for brand, m in sorted(daily_brands[latest_day].items(), key=lambda x: -x[1]["wvs"]):
        wvs = m["wvs"]
        leaderboard.append({
            "brand": brand,
            "is_self": brand == BRAND,
            "wvs": round(wvs),
            "wvs_organic": round(m["wvs_organic"]),
            "wvs_sponsored": round(m["wvs_sponsored"]),
            "organic_pct": round(m["wvs_organic"] / wvs * 100, 1) if wvs else 0.0,
            "sponsored_pct": round(m["wvs_sponsored"] / wvs * 100, 1) if wvs else 0.0,
            "share_pct": round(wvs / all_wvs_now * 100, 1),
            "top8": m["top8"],
            "avg_pos": round(m["pos_sum"] / m["appearances"], 2) if m["appearances"] else None,
            "oos": m["oos"],
        })

    # Keyword movers (compare latest_day vs week_ago_day to catch multi-day shifts)
    kw_movers = []
    for kw, vol in sorted(keywords.items(), key=lambda x: -x[1]):
        cur = kw_daily[latest_day][kw].get(BRAND, {})
        base = kw_daily[week_ago_day][kw].get(BRAND, {})
        cur_wvs = cur.get("wvs", 0.0)
        base_wvs = base.get("wvs", 0.0)
        delta_pct = round((cur_wvs - base_wvs) / base_wvs * 100, 1) if base_wvs else 0.0
        cur_avg = round(cur["pos_sum"] / cur["appearances"], 1) if cur.get("appearances") else None

        # Top competitor on this keyword
        comp_name, comp_wvs = None, -1.0
        for b, bm in kw_daily[latest_day][kw].items():
            if b == BRAND:
                continue
            if bm["wvs"] > comp_wvs:
                comp_wvs = bm["wvs"]
                comp_name = b

        # Check why: competitor sponsored vs organic vs Peakfuel OOS
        comp_bm = kw_daily[latest_day][kw].get(comp_name, {}) if comp_name else {}
        comp_spon_ratio = (comp_bm.get("wvs_sponsored", 0) / comp_wvs * 100) if comp_wvs > 0 else 0
        driver = "Stockout" if cur.get("oos", 0) >= 3 else ("Competitor Ads" if comp_spon_ratio > 35 else "Organic Rank")

        kw_movers.append({
            "keyword": kw,
            "monthly_searches": vol,
            "wvs": round(cur_wvs),
            "delta_vs_week_pct": delta_pct,
            "avg_pos": cur_avg,
            "oos": cur.get("oos", 0),
            "top_competitor": comp_name,
            "driver": driver,
        })

    # Store-level breakdown (latest vs week ago)
    store_breakdown = []
    for s_id, s_info in sorted(stores.items()):
        cur = store_daily[latest_day][s_id].get(BRAND, {})
        base = store_daily[week_ago_day][s_id].get(BRAND, {})
        cur_wvs = cur.get("wvs", 0.0)
        base_wvs = base.get("wvs", 0.0)
        delta_pct = round((cur_wvs - base_wvs) / base_wvs * 100, 1) if base_wvs else 0.0
        store_breakdown.append({
            "store_id": s_id,
            "name": s_info["name"],
            "city": s_info["city"],
            "wvs": round(cur_wvs),
            "delta_vs_week_pct": delta_pct,
            "oos": cur.get("oos", 0),
        })

    # Top OOS SKUs
    oos_skus = []
    for pid, info in sorted(sku_oos_latest.items(), key=lambda x: -x[1]["oos"]):
        if info["oos"] > 0:
            oos_skus.append({
                "product_id": pid,
                "title": info["title"],
                "oos_count": info["oos"],
                "total_appearances": info["appearances"],
                "stores_affected": sorted(info["stores"]),
            })

    # Generate 1-sentence executive headline
    org_rank = next(
        (i + 1 for i, b in enumerate(sorted(leaderboard, key=lambda x: -x["wvs_organic"])) if b["is_self"]),
        1,
    )
    tot_rank = next((i + 1 for i, b in enumerate(leaderboard) if b["is_self"]), 1)
    worst_kw = min(kw_movers, key=lambda x: x["delta_vs_week_pct"])
    headline = (
        f"Peakfuel ranks #{tot_rank} overall ({round(now_wvs / all_wvs_now * 100, 1)}% share, {dod_pct:+.1f}% DoD) "
        f"and #{org_rank} in organic visibility ({round(pf_now.get('wvs_organic', 0) / (now_wvs or 1) * 100)}% earned); "
        f"biggest 7d drop is '{worst_kw['keyword']}' ({worst_kw['delta_vs_week_pct']:+.1f}%, driven by {worst_kw['driver']}), "
        f"with {pf_now.get('oos', 0)} out-of-stock slots today."
    )

    return {
        "ready": True,
        "brand": BRAND,
        "latest_day": latest_day,
        "prev_day": prev_day,
        "week_ago_day": week_ago_day,
        "headline": headline,
        "trust": trust,
        "kpis": {
            "wvs": round(now_wvs),
            "dod_pct": dod_pct,
            "wow_pct": wow_pct,
            "share_pct": round(now_wvs / all_wvs_now * 100, 1),
            "organic_share_pct": round(pf_now.get("wvs_organic", 0) / all_org_now * 100, 1),
            "wvs_organic": round(pf_now.get("wvs_organic", 0)),
            "wvs_sponsored": round(pf_now.get("wvs_sponsored", 0)),
            "organic_ratio_pct": round(pf_now.get("wvs_organic", 0) / (now_wvs or 1) * 100, 1),
            "top8_slots": pf_now.get("top8", 0),
            "avg_pos": round(pf_now["pos_sum"] / pf_now["appearances"], 2) if pf_now.get("appearances") else None,
            "oos_count": pf_now.get("oos", 0),
            "in_stock_rate_pct": round(
                (1 - pf_now.get("oos", 0) / pf_now["appearances"]) * 100, 1
            ) if pf_now.get("appearances") else None,
        },
        "trend": trend_series,
        "leaderboard": leaderboard,
        "keywords": kw_movers,
        "stores": store_breakdown,
        "oos_skus": oos_skus[:10],
    }


def write_markdown_summary(payload: dict, out_path: Path = Path("reports/daily_summary.md")) -> None:
    if not payload.get("ready"):
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    k = payload["kpis"]
    t = payload["trust"]
    lines = [
        f"# Peakfuel Morning Brief — {payload['latest_day']}",
        "",
        f"> **Headline:** {payload['headline']}",
        "",
        f"**Data Trust Status:** `{t['trust_status']}` — {t['reason']}",
        "",
        "## Headline KPIs",
        "| Metric | Value |",
        "|--------|-------|",
        f"| Weighted Visibility Score (WVS) | **{k['wvs']:,}** ({k['dod_pct']:+.1f}% DoD, {k['wow_pct']:+.1f}% 7d) |",
        f"| Market Visibility Share | {k['share_pct']}% |",
        f"| Owned (Organic) WVS | {k['wvs_organic']:,} ({k['organic_ratio_pct']}% of our visibility) |",
        f"| Rented (Sponsored) WVS | {k['wvs_sponsored']:,} ({round(100 - k['organic_ratio_pct'], 1)}%) |",
        f"| First-Screen Slots (pos ≤ 8) | {k['top8_slots']} |",
        f"| In-Stock Rate | {k['in_stock_rate_pct']}% ({k['oos_count']} OOS slots) |",
        "",
        "## Brand Leaderboard",
        "| Brand | Total WVS | Organic | Sponsored | Share | Avg Pos |",
        "|-------|-----------|---------|-----------|-------|---------|",
    ]
    for b in payload["leaderboard"]:
        mark = " 🎯" if b["is_self"] else ""
        lines.append(
            f"| {b['brand']}{mark} | {b['wvs']:,} | {b['wvs_organic']:,} | {b['wvs_sponsored']:,} | {b['share_pct']}% | {b['avg_pos']} |"
        )
    out_path.write_text("\n".join(lines))


if __name__ == "__main__":
    p = compute_dashboard_payload()
    write_markdown_summary(p)
    print(json.dumps({"ready": p.get("ready"), "headline": p.get("headline"), "trust": p.get("trust", {}).get("trust_status")}, indent=2))
