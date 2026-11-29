#!/usr/bin/env python3
"""
Data quality & trust verification checks for QuickShelf SQLite data.

Answers: "Before anything is shown, decide whether the data can be trusted,
and say what was and wasn't measured."
"""

import json
import sqlite3
from pathlib import Path
from storage import DEFAULT_DB_PATH, get_conn


def run_trust_checks(db_path: Path = DEFAULT_DB_PATH) -> dict:
    if not Path(db_path).exists():
        return {
            "trust_status": "UNTRUSTED",
            "reason": "Database does not exist yet. Run crawler.py first.",
            "coverage_pct": 0.0,
            "expected_combos": 0,
            "measured_combos": 0,
            "unmeasured_combos": 0,
            "anomalies": [],
            "day_health": [],
        }

    conn = get_conn(db_path, readonly=True)

    stores = [dict(r) for r in conn.execute("SELECT * FROM stores ORDER BY store_id").fetchall()]
    keywords = [dict(r) for r in conn.execute("SELECT * FROM keywords ORDER BY monthly_searches DESC").fetchall()]
    days = [r["day"] for r in conn.execute("SELECT DISTINCT day FROM crawl_state ORDER BY day").fetchall()]

    if not stores or not keywords or not days:
        conn.close()
        return {
            "trust_status": "UNTRUSTED",
            "reason": "Database is empty — no crawl checkpoints recorded.",
            "coverage_pct": 0.0,
            "expected_combos": 0,
            "measured_combos": 0,
            "unmeasured_combos": 0,
            "anomalies": [],
            "day_health": [],
        }

    expected_per_day = len(stores) * len(keywords)
    expected_total = expected_per_day * len(days)

    counts = dict(
        conn.execute(
            """
            SELECT
                SUM(CASE WHEN status IN ('done', 'empty') THEN 1 ELSE 0 END) AS ok_cnt,
                SUM(CASE WHEN status = 'partial' THEN 1 ELSE 0 END) AS partial_cnt,
                SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_cnt
            FROM crawl_state
            """
        ).fetchone()
    )
    ok_cnt = counts["ok_cnt"] or 0
    partial_cnt = counts["partial_cnt"] or 0
    failed_cnt = counts["failed_cnt"] or 0
    unmeasured = expected_total - ok_cnt
    coverage_pct = round((ok_cnt / expected_total) * 100, 1) if expected_total else 0.0

    # Day-by-day health
    day_rows = conn.execute(
        """
        SELECT
            day,
            SUM(CASE WHEN status IN ('done', 'empty') THEN 1 ELSE 0 END) AS ok_cnt,
            SUM(CASE WHEN status = 'partial' THEN 1 ELSE 0 END) AS partial_cnt,
            SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_cnt
        FROM crawl_state
        GROUP BY day
        ORDER BY day
        """
    ).fetchall()
    day_health = []
    anomalies = []

    for r in day_rows:
        d = r["day"]
        d_ok = r["ok_cnt"] or 0
        d_part = r["partial_cnt"] or 0
        d_fail = r["failed_cnt"] or 0
        d_cov = round((d_ok / expected_per_day) * 100, 1)
        day_health.append({
            "day": d,
            "ok": d_ok,
            "partial": d_part,
            "failed": d_fail,
            "expected": expected_per_day,
            "coverage_pct": d_cov,
        })
        if d_part > 0 or d_fail > 0 or d_ok < expected_per_day:
            anomalies.append({
                "type": "incomplete_day",
                "day": d,
                "message": f"{d}: {d_ok}/{expected_per_day} complete ({d_part} partial, {d_fail} failed). "
                           f"Missing pages are excluded from averages rather than imputed as zero.",
            })

    # Detect duplicate-coordinate / alias stores (e.g. S03 and S07)
    coord_groups = conn.execute(
        """
        SELECT lat, lng, GROUP_CONCAT(store_id || ' (' || name || ')', ', ') AS stores_list, COUNT(*) AS cnt
        FROM stores
        GROUP BY lat, lng
        HAVING cnt > 1
        """
    ).fetchall()
    for cg in coord_groups:
        anomalies.append({
            "type": "store_alias",
            "message": f"Stores sharing identical coordinates ({cg['lat']}, {cg['lng']}): {cg['stores_list']}. "
                       f"One may be an alias/rebranded dark store.",
        })

    # Detect moved-store anomalies (store A returning identical top-5 SERP to store B on a day)
    # Check most recent day and all days for identical SERPs across different store_ids
    serp_sigs = conn.execute(
        """
        SELECT day, store_id, GROUP_CONCAT(product_id, ',') AS sig
        FROM (
            SELECT day, store_id, product_id
            FROM serp_items
            WHERE keyword = 'protein bar' AND position <= 5
            ORDER BY day, store_id, position
        )
        GROUP BY day, store_id
        """
    ).fetchall()
    by_day_sig: dict[tuple[str, str], list[str]] = {}
    for row in serp_sigs:
        by_day_sig.setdefault((row["day"], row["sig"]), []).append(row["store_id"])
    for (d, _sig), s_list in by_day_sig.items():
        if len(s_list) > 1:
            # Exclude known coordinate alias if it happens every day; flag single-day shifts
            anomalies.append({
                "type": "identical_serp_across_stores",
                "day": d,
                "message": f"{d}: Stores {', '.join(s_list)} returned identical top-5 SERPs for 'protein bar' "
                           f"(possible store redirect/re-routing on that day).",
            })

    # List exact unmeasured / partial gaps (top 25 for display)
    gaps = [
        dict(r)
        for r in conn.execute(
            """
            SELECT day, store_id, keyword, status, pages_fetched, total_expected, error_note
            FROM crawl_state
            WHERE status NOT IN ('done', 'empty')
            ORDER BY day DESC, store_id, keyword
            LIMIT 25
            """
        ).fetchall()
    ]

    conn.close()

    if coverage_pct >= 98.0:
        trust_status = "TRUSTED"
        reason = f"{coverage_pct}% of expected store×keyword×day combos measured cleanly."
    elif coverage_pct >= 80.0:
        trust_status = "TRUSTED_WITH_CAVEATS"
        reason = (
            f"{coverage_pct}% measured ({ok_cnt}/{expected_total}). "
            f"{partial_cnt} partial + {failed_cnt} failed combos excluded from counts (never shown as zero)."
        )
    else:
        trust_status = "UNTRUSTED"
        reason = f"Only {coverage_pct}% measured ({ok_cnt}/{expected_total}). Crawl incomplete — resume crawler.py."

    return {
        "trust_status": trust_status,
        "reason": reason,
        "coverage_pct": coverage_pct,
        "expected_combos": expected_total,
        "measured_combos": ok_cnt,
        "partial_combos": partial_cnt,
        "failed_combos": failed_cnt,
        "unmeasured_combos": unmeasured,
        "anomalies": anomalies,
        "day_health": day_health,
        "sample_gaps": gaps,
    }


if __name__ == "__main__":
    print(json.dumps(run_trust_checks(), indent=2))
