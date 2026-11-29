#!/usr/bin/env python3
"""
SQLite storage layer for QuickShelf crawl & analytics pipeline.

Uses WAL mode so the dashboard and analyser can safely read while the
crawler writes checkpoints and SERP rows.
"""

import json
import os
import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = Path(os.environ.get("QUICKSHELF_DB", "data/quickshelf.db"))


def get_conn(db_path: Path = DEFAULT_DB_PATH, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        uri = f"file:{Path(db_path).resolve()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    else:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    conn = get_conn(db_path)
    with conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS stores (
                store_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                city TEXT NOT NULL,
                lat REAL,
                lng REAL
            );

            CREATE TABLE IF NOT EXISTS keywords (
                keyword TEXT PRIMARY KEY,
                monthly_searches INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS crawl_state (
                store_id TEXT NOT NULL,
                keyword TEXT NOT NULL,
                day TEXT NOT NULL,
                status TEXT NOT NULL, -- 'done', 'empty', 'partial', 'failed'
                pages_fetched INTEGER NOT NULL DEFAULT 0,
                total_expected INTEGER,
                error_note TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (store_id, keyword, day)
            );

            CREATE TABLE IF NOT EXISTS raw_pages (
                store_id TEXT NOT NULL,
                keyword TEXT NOT NULL,
                day TEXT NOT NULL,
                page INTEGER NOT NULL,
                total INTEGER,
                has_next INTEGER,
                payload_json TEXT NOT NULL,
                crawled_at TEXT NOT NULL,
                PRIMARY KEY (store_id, keyword, day, page)
            );

            CREATE TABLE IF NOT EXISTS serp_items (
                day TEXT NOT NULL,
                store_id TEXT NOT NULL,
                keyword TEXT NOT NULL,
                position INTEGER NOT NULL,
                product_id TEXT NOT NULL,
                title TEXT NOT NULL,
                brand TEXT NOT NULL,
                price INTEGER,
                mrp INTEGER,
                in_stock INTEGER NOT NULL,
                sponsored INTEGER NOT NULL,
                PRIMARY KEY (day, store_id, keyword, position)
            );

            CREATE INDEX IF NOT EXISTS idx_serp_brand_day ON serp_items(brand, day);
            CREATE INDEX IF NOT EXISTS idx_serp_kw_day ON serp_items(keyword, day);
            CREATE INDEX IF NOT EXISTS idx_serp_store_day ON serp_items(store_id, day);
            """
        )
    conn.close()


def upsert_stores(conn: sqlite3.Connection, stores: list[dict]) -> None:
    with conn:
        conn.executemany(
            """
            INSERT INTO stores (store_id, name, city, lat, lng)
            VALUES (:store_id, :name, :city, :lat, :lng)
            ON CONFLICT(store_id) DO UPDATE SET
                name=excluded.name, city=excluded.city, lat=excluded.lat, lng=excluded.lng
            """,
            stores,
        )


def upsert_keywords(conn: sqlite3.Connection, keywords: list[dict]) -> None:
    with conn:
        conn.executemany(
            """
            INSERT INTO keywords (keyword, monthly_searches)
            VALUES (:keyword, :monthly_searches)
            ON CONFLICT(keyword) DO UPDATE SET monthly_searches=excluded.monthly_searches
            """,
            keywords,
        )


def get_completed_combos(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    """Returns (store_id, keyword, day) combos that do not need to be re-crawled."""
    rows = conn.execute(
        "SELECT store_id, keyword, day FROM crawl_state WHERE status IN ('done', 'empty')"
    ).fetchall()
    return {(r["store_id"], r["keyword"], r["day"]) for r in rows}


def save_combo_result(
    conn: sqlite3.Connection,
    store_id: str,
    keyword: str,
    day: str,
    status: str,
    pages: list[dict],
    total_expected: int | None,
    error_note: str | None,
    updated_at: str,
) -> None:
    """Atomically saves raw pages, deduplicated SERP items, and crawl_state checkpoint."""
    seen_pos = set()
    serp_rows = []
    for pg in sorted(pages, key=lambda x: x["page"]):
        for item in pg.get("results", []):
            pos = item["position"]
            if pos in seen_pos:
                continue
            seen_pos.add(pos)
            serp_rows.append(
                (
                    day,
                    store_id,
                    keyword,
                    pos,
                    item["product_id"],
                    item["title"],
                    item["brand"],
                    item.get("price"),
                    item.get("mrp"),
                    1 if item.get("in_stock", True) else 0,
                    1 if item.get("sponsored", False) else 0,
                )
            )

    with conn:
        for pg in pages:
            conn.execute(
                """
                INSERT INTO raw_pages (store_id, keyword, day, page, total, has_next, payload_json, crawled_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(store_id, keyword, day, page) DO UPDATE SET
                    total=excluded.total,
                    has_next=excluded.has_next,
                    payload_json=excluded.payload_json,
                    crawled_at=excluded.crawled_at
                """,
                (
                    store_id,
                    keyword,
                    day,
                    pg["page"],
                    pg.get("total"),
                    1 if pg.get("has_next") else 0,
                    json.dumps(pg),
                    updated_at,
                ),
            )

        if serp_rows:
            conn.execute(
                "DELETE FROM serp_items WHERE day=? AND store_id=? AND keyword=?",
                (day, store_id, keyword),
            )
            conn.executemany(
                """
                INSERT INTO serp_items (
                    day, store_id, keyword, position, product_id, title, brand,
                    price, mrp, in_stock, sponsored
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                serp_rows,
            )

        conn.execute(
            """
            INSERT INTO crawl_state (
                store_id, keyword, day, status, pages_fetched, total_expected, error_note, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(store_id, keyword, day) DO UPDATE SET
                status=excluded.status,
                pages_fetched=excluded.pages_fetched,
                total_expected=excluded.total_expected,
                error_note=excluded.error_note,
                updated_at=excluded.updated_at
            """,
            (store_id, keyword, day, status, len(pages), total_expected, error_note, updated_at),
        )
