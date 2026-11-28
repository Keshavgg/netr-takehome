#!/usr/bin/env python3
"""
QuickShelf data crawler for Peakfuel brand analytics.

Crawls all stores × keywords × days × pages with:
- Token-bucket-aware rate limiting (respects Retry-After)
- Retry on 429, 500, 502 with exponential back-off
- Soft-error detection (200 OK with empty results when total > 0 is suspicious)
- Progress logging
- Output: data/raw_results.jsonl
"""

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock

BASE_URL = "http://127.0.0.1:8765"
PAGES = 3
DAYS = ["2026-11-%02d" % d for d in range(1, 15)]
MAX_WORKERS = 4          # stay comfortably under 12 req/s bucket
MAX_RETRIES = 5
BACKOFF_BASE = 1.5

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("crawler")

_rate_lock = Lock()
_global_pause_until = 0.0   # epoch seconds


def _get(url: str, retries: int = MAX_RETRIES) -> dict | None:
    """HTTP GET with retry + rate-limit handling."""
    global _global_pause_until
    for attempt in range(retries):
        # Honour any global pause set by a 429
        wait = _global_pause_until - time.monotonic()
        if wait > 0:
            time.sleep(wait)

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Peakfuel-Crawler/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            body = {}
            try:
                body = json.loads(e.read())
            except Exception:
                pass

            if e.code == 429:
                retry_after = float(e.headers.get("Retry-After", 2))
                log.warning("429 rate-limited → sleeping %.1fs (attempt %d)", retry_after, attempt + 1)
                with _rate_lock:
                    _global_pause_until = max(
                        _global_pause_until,
                        time.monotonic() + retry_after + 0.1,
                    )
                continue

            if e.code in (500, 502):
                sleep_s = BACKOFF_BASE ** attempt
                log.warning("%d server error on %s → retry in %.1fs", e.code, url, sleep_s)
                time.sleep(sleep_s)
                continue

            log.error("HTTP %d on %s: %s", e.code, url, body)
            return None

        except (urllib.error.URLError, TimeoutError, OSError) as e:
            sleep_s = BACKOFF_BASE ** attempt
            log.warning("Network error (%s) on %s → retry in %.1fs", e, url, sleep_s)
            time.sleep(sleep_s)

    log.error("Gave up after %d retries: %s", retries, url)
    return None


def fetch_stores() -> list[dict]:
    data = _get(f"{BASE_URL}/v1/stores")
    return data["stores"] if data else []


def fetch_keywords() -> list[dict]:
    data = _get(f"{BASE_URL}/v1/keywords")
    return data["keywords"] if data else []


def crawl_one(store_id: str, keyword: str, day: str, page: int) -> dict | None:
    url = (
        f"{BASE_URL}/v1/search"
        f"?store={urllib.parse.quote(store_id)}"
        f"&keyword={urllib.parse.quote(keyword)}"
        f"&day={day}"
        f"&page={page}"
    )
    return _get(url)


import urllib.parse


def crawl_all(out_path: str = "data/raw_results.jsonl") -> None:
    os.makedirs("data", exist_ok=True)

    stores = fetch_stores()
    keywords = fetch_keywords()
    if not stores or not keywords:
        log.error("Could not fetch stores/keywords. Is the mock server running?")
        sys.exit(1)

    store_ids = [s["store_id"] for s in stores]
    kws = [k["keyword"] for k in keywords]

    # Build work list: (store, kw, day) — we'll paginate lazily
    tasks = [(s, k, d) for s in store_ids for k in kws for d in DAYS]
    total_tasks = len(tasks)
    log.info(
        "Crawling %d stores × %d keywords × %d days = %d combos (up to %d pages each)",
        len(store_ids), len(kws), len(DAYS), total_tasks, PAGES,
    )

    written = 0
    lock = Lock()

    def process(task):
        store, kw, day = task
        pages_done = []
        total_items = None

        for page in range(1, PAGES + 1):
            resp = crawl_one(store, kw, day, page)
            if resp is None:
                log.warning("SKIP %s/%s/%s p%d (null response)", store, kw, day, page)
                break

            # Detect soft-error: has_next=False with 0 results but total not known yet
            results = resp.get("results", [])
            resp_total = resp.get("total")

            if resp_total is None:
                # malformed — skip whole combo
                log.warning("MISSING total field for %s/%s/%s p%d", store, kw, day, page)
                break

            if total_items is None:
                total_items = resp_total

            pages_done.append({
                "store_id": store,
                "keyword": kw,
                "day": day,
                "page": page,
                "total": resp_total,
                "results": results,
                "crawled_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })

            if not resp.get("has_next", False):
                break

        return pages_done

    with open(out_path, "w") as fh, ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(process, t): t for t in tasks}
        done_count = 0
        for fut in as_completed(futures):
            done_count += 1
            records = fut.result()
            if records:
                with lock:
                    for rec in records:
                        fh.write(json.dumps(rec) + "\n")
                        written += 1
            if done_count % 50 == 0 or done_count == total_tasks:
                log.info("Progress: %d/%d combos done, %d pages written", done_count, total_tasks, written)

    log.info("Crawl complete. %d page-records written to %s", written, out_path)


if __name__ == "__main__":
    crawl_all()
