#!/usr/bin/env python3
"""
Resumable QuickShelf crawler.

Features:
- Persists every completed (store, keyword, day) combo to SQLite (`data/quickshelf.db`).
- If killed halfway (SIGINT/SIGTERM/SIGKILL) and restarted, resumes only pending,
  partial, or failed combos without re-fetching completed ones.
- Respects HTTP 429 Retry-After via a thread-safe global pause.
- Retries 500/502 errors AND silent soft-errors (200 OK missing 'total' field).
- Handles slow stores (timeout=15s).
"""

import argparse
import json
import logging
import os
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Event, Lock

from storage import (
    DEFAULT_DB_PATH,
    get_completed_combos,
    get_conn,
    init_db,
    save_combo_result,
    upsert_keywords,
    upsert_stores,
)

BASE_URL = os.environ.get("QUICKSHELF_URL", "http://127.0.0.1:8765")
PAGES = 3
DAYS = [f"2026-11-{d:02d}" for d in range(1, 15)]
MAX_WORKERS = 4
MAX_RETRIES = 5
BACKOFF_BASE = 1.5

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("crawler")

_rate_lock = Lock()
_global_pause_until = 0.0
_stop_event = Event()


def _handle_signal(signum, _frame):
    log.warning("Received signal %d — stopping gracefully after in-flight requests…", signum)
    _stop_event.set()


signal.signal(signal.SIGINT, _handle_signal)
signal.signal(signal.SIGTERM, _handle_signal)


def _get(url: str, retries: int = MAX_RETRIES, expect_total: bool = False) -> tuple[dict | None, str | None]:
    """HTTP GET with retry, 429 global pause, and soft-error detection."""
    global _global_pause_until
    last_err = None

    for attempt in range(retries):
        if _stop_event.is_set():
            return None, "interrupted"

        wait = _global_pause_until - time.monotonic()
        if wait > 0:
            time.sleep(min(wait, 5.0))

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Peakfuel-Crawler/2.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read())

            # Detect QuickShelf soft-error: 200 OK with empty results and missing 'total'
            if expect_total and data.get("total") is None:
                last_err = "soft_error_missing_total"
                sleep_s = BACKOFF_BASE ** attempt
                log.warning("Soft error (missing 'total') on %s → retry in %.1fs", url, sleep_s)
                time.sleep(sleep_s)
                continue

            return data, None

        except urllib.error.HTTPError as e:
            if e.code == 429:
                retry_after = float(e.headers.get("Retry-After", 2))
                last_err = "http_429"
                log.warning("429 rate-limited → sleeping %.1fs (attempt %d)", retry_after, attempt + 1)
                with _rate_lock:
                    _global_pause_until = max(
                        _global_pause_until,
                        time.monotonic() + retry_after + 0.1,
                    )
                continue

            if e.code in (500, 502, 503):
                last_err = f"http_{e.code}"
                sleep_s = BACKOFF_BASE ** attempt
                log.warning("%d server error on %s → retry in %.1fs", e.code, url, sleep_s)
                time.sleep(sleep_s)
                continue

            last_err = f"http_{e.code}"
            log.error("HTTP %d on %s", e.code, url)
            return None, last_err

        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = f"network_{type(e).__name__}"
            sleep_s = BACKOFF_BASE ** attempt
            log.warning("Network error (%s) on %s → retry in %.1fs", e, url, sleep_s)
            time.sleep(sleep_s)

    log.error("Gave up after %d retries (%s): %s", retries, last_err, url)
    return None, last_err


def crawl_combo(store_id: str, keyword: str, day: str) -> tuple[str, list[dict], int | None, str | None]:
    """Fetches all pages for a single (store, keyword, day) combo."""
    pages_done: list[dict] = []
    total_expected: int | None = None
    last_error: str | None = None

    for page in range(1, PAGES + 1):
        if _stop_event.is_set():
            return "partial" if pages_done else "failed", pages_done, total_expected, "interrupted"

        url = (
            f"{BASE_URL}/v1/search"
            f"?store={urllib.parse.quote(store_id)}"
            f"&keyword={urllib.parse.quote(keyword)}"
            f"&day={day}"
            f"&page={page}"
        )
        resp, err = _get(url, expect_total=True)
        if resp is None:
            last_error = err
            status = "partial" if pages_done else "failed"
            return status, pages_done, total_expected, last_error

        if total_expected is None:
            total_expected = resp.get("total")

        pages_done.append(resp)
        if not resp.get("has_next", False):
            break

    if total_expected == 0:
        return "empty", pages_done, 0, None
    return "done", pages_done, total_expected, None


def run_crawl(db_path=DEFAULT_DB_PATH, retry_partial: bool = True) -> None:
    init_db(db_path)
    conn = get_conn(db_path)
    db_lock = Lock()

    stores_resp, err = _get(f"{BASE_URL}/v1/stores")
    kw_resp, kw_err = _get(f"{BASE_URL}/v1/keywords")
    if not stores_resp or not kw_resp:
        log.error("Could not fetch stores/keywords (%s / %s). Is quickshelf_mock.py running?", err, kw_err)
        sys.exit(1)

    stores = stores_resp["stores"]
    keywords = kw_resp["keywords"]
    upsert_stores(conn, stores)
    upsert_keywords(conn, keywords)

    all_combos = [(s["store_id"], k["keyword"], d) for s in stores for k in keywords for d in DAYS]
    completed = get_completed_combos(conn)
    pending = [c for c in all_combos if c not in completed]

    log.info(
        "Crawl state: %d/%d already complete. %d combos remaining to crawl.",
        len(completed),
        len(all_combos),
        len(pending),
    )
    if not pending:
        log.info("Nothing to do — all combos already complete!")
        conn.close()
        return

    done_now = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(crawl_combo, s, k, d): (s, k, d) for (s, k, d) in pending}
        for fut in as_completed(futures):
            s, k, d = futures[fut]
            if _stop_event.is_set():
                continue
            status, pages, total_exp, err_note = fut.result()
            ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            with db_lock:
                save_combo_result(conn, s, k, d, status, pages, total_exp, err_note, ts)
                done_now += 1
                if done_now % 50 == 0 or done_now == len(pending):
                    log.info("Progress: %d/%d remaining combos processed (%d/%d total)",
                             done_now, len(pending), len(completed) + done_now, len(all_combos))

    conn.close()
    log.info("Crawl finished (or paused cleanly). Processed %d combos in this run.", done_now)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Resumable QuickShelf crawler")
    ap.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite DB path")
    args = ap.parse_args()
    run_crawl(args.db)
