# Netr Founding Engineer Take-Home — Zepto Crawl (Part 1) & Peakfuel QuickShelf Pipeline (Part 2)

Built with **Python 3.10+ standard library only** (`sqlite3`, `http.server`, `urllib`, `concurrent.futures`) — **zero `pip install` required**.

---

## Part 1: Real Zepto Crawl (3 Bengaluru Localities × 10 Keywords)

Located in [`part1_zepto/`](part1_zepto/):
- [`part1_zepto/zepto_search_results.csv`](part1_zepto/zepto_search_results.csv) — **888 product rows** across Koramangala (560095), Whitefield (560066), and Yelahanka (560064) × 10 keywords (`protein bar`, `muesli`, `peanut butter`, `greek yogurt`, `dark chocolate`, `chips`, `energy drink`, `ice cream`, `paneer`, `cold coffee`).
- [`part1_zepto/raw_responses/`](part1_zepto/raw_responses/) — All 30 raw JSON responses captured from Zepto's internal BFF gateway (`bff-gateway.zepto.com/search-federator-service/api/v1/search`).
- [`part1_zepto/zepto_crawler.py`](part1_zepto/zepto_crawler.py) — Reusable stdlib crawler. Requires fresh session headers (`ZEPTO_COOKIE`, `ZEPTO_XSRF_TOKEN`, `ZEPTO_CSRF_SECRET`, `ZEPTO_REQUEST_SIG`) from a browser DevTools session to pass AWS WAF.
- [`part1_zepto/parse_to_csv.py`](part1_zepto/parse_to_csv.py) — Parses `raw_responses/*.json` into `zepto_search_results.csv`.
- [`part1_zepto/ZEPTO_WRITEUP.md`](part1_zepto/ZEPTO_WRITEUP.md) — Half-page write-up on endpoint discovery, AWS WAF handling, store ID resolution (including the Yelahanka → Koramangala dark-store fallback), data verification, and limitations.

### Running Part 1
```bash
cd part1_zepto

# Re-generate CSV from saved raw JSONs:
python3 parse_to_csv.py

# Or run a fresh crawl with browser-captured session tokens:
export ZEPTO_COOKIE="aws-waf-token=...; _session=..."
export ZEPTO_XSRF_TOKEN="..."
export ZEPTO_CSRF_SECRET="..."
export ZEPTO_REQUEST_SIG="..."
python3 zepto_crawler.py
```

---

## Part 2: Peakfuel QuickShelf Pipeline

### 1. Start the QuickShelf Mock Platform
```bash
python3 quickshelf_mock.py
# Serves http://127.0.0.1:8765
```

### 2. Run the Resumable Crawler
In a second terminal:
```bash
python3 crawler.py
# Persists checkpoints and SERP rows into data/quickshelf.db
```
**Test kill & resume:** Press `Ctrl+C` (or `kill`) halfway through, then run `python3 crawler.py` again. It reads `crawl_state` in `data/quickshelf.db` and resumes strictly from remaining pending/partial combos without re-fetching completed ones.

### 3. Run Data Quality & Trust Checks + CLI Summary
```bash
python3 checks.py    # Outputs JSON trust report & unmeasured gaps
python3 analyse.py   # Computes metrics & writes reports/daily_summary.md
```

### 4. Start the Morning Brief Web App & Ask-Box
Provide an LLM API key via environment variable (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, or `LLM_API_KEY`):
```bash
export GEMINI_API_KEY="your-key-here"   # or OPENAI_API_KEY / ANTHROPIC_API_KEY
python3 server.py --port 8000
```
Open **http://127.0.0.1:8000** in your browser.
*(If no API key is set, the Ask-Box still runs a deterministic read-only SQL fallback against `quickshelf.db` and displays the verified rows.)*

---

## Architecture & Main Choices

| Component | Choice | Why |
|-----------|--------|-----|
| **Storage (`storage.py`)** | SQLite (`data/quickshelf.db`) in **WAL mode** | Zero-setup, single-file relational DB; WAL allows `server.py` / `checks.py` to read concurrently while `crawler.py` writes checkpoints. |
| **Crawler (`crawler.py`)** | `ThreadPoolExecutor(4)` + global `Retry-After` pause lock + soft-error retries | Stays comfortably under the 12 req/s token bucket, handles 500/502s with exponential backoff, and retries silent `200 OK` responses missing the `total` field. |
| **Visibility Metric (`analyse.py`)** | `WVS = Σ [monthly_searches × (1 / position)]`, split **Organic vs Sponsored** | Captures both search demand ("protein bar" 92k vs "matcha powder" 2.4k) and screen decay (pos 1 = 1.0, pos 20 = 0.05), while keeping earned vs paid visibility strictly separate. |
| **Trust Gate (`checks.py`)** | Explicit pre-display audit (`TRUSTED` / `TRUSTED_WITH_CAVEATS` / `UNTRUSTED`) | Flags incomplete days (e.g. `bad_day` 502s), store coordinate aliases (`S03`/`S07`), and single-day SERP redirects. Missing combos are never imputed as zero. |
| **Ask-Box (`askbox.py`)** | **Two-step Text-to-SQL grounding** (`mode=ro`, `SELECT`-only) | The LLM never invents numbers from prompt context. It writes a read-only `SELECT` query, executes it on `quickshelf.db`, synthesizes the answer from the returned rows, and exposes an expandable **"Verify Answer (SQL & Raw Data)"** drawer. |

---

## What Was Left Out (and Why)

1. **Price & discount elasticity modeling:** `price` and `mrp` are stored in `serp_items`, but the morning page focuses on visibility, organic/paid split, and stockouts so a brand manager can scan it in 30 seconds.
2. **External charting / frontend frameworks:** Used inline SVG + vanilla JS so the entire app runs with zero build steps or CDN dependencies.
3. **Authentication & automated Slack/email alerts:** Out of scope for a single-brand local morning brief.

---

## Scaling to `40 stores × 150 keywords × 4 times a day`

At **40 × 150 = 6,000 combos per run** (~18,000 page requests × 4 runs/day = **72,000+ requests/day**, plus retries):

1. **Async Distributed Workers:** Replace `ThreadPoolExecutor` with `asyncio` (`httpx`) workers behind a task queue (Temporal / Celery + Redis) sharded by city/proxy pool, with per-edge-POP rate-limiters so a 429 on one store doesn't stall all 40 stores.
2. **Database & Partitioning:** Move from SQLite to **PostgreSQL (or ClickHouse) + S3** for raw JSON payload archival. Partition `serp_items` by `(crawl_date, run_slot)` where `run_slot` captures intra-day snapshots (`06:00`, `12:00`, `18:00`, `22:00`) to detect mid-day stockouts and ad-budget exhaustion.
3. **Materialized Rollups:** Pre-compute daily/slot `brand_keyword_metrics` and `brand_store_metrics` tables at the end of each crawl run so the Morning Brief and Ask-Box query aggregated tables (<50ms) rather than scanning millions of raw SERP rows.
4. **Automated Trust Gates & Paging:** Run `checks.py` as a DAG gate (Airflow/Prefect) before refreshing materialized views; page on-call if coverage drops below 95% or if a store-redirect anomaly persists across slots.

---

## Where I Disagreed With the AI's Code

1. **Hardcoded `MONTHLY_SEARCHES`:** The AI initially hardcoded the 12 keyword search volumes inside `analyse.py` instead of reading them from `/v1/keywords` (and later SQLite `keywords`). I challenged this and refactored it to fetch dynamically from the API/DB.
2. **Breaking out on silent soft-errors:** In the first crawler version, when QuickShelf returned `200 OK` with `results: []` and no `total` key, the AI logged a warning and `break`ed out of the combo — silently losing valid pages. I changed `crawler.py` to treat a missing `total` field as a retryable soft error just like HTTP 500/502.
3. **JSONL + Static Markdown vs. Resumable SQLite + Web Ask-Box:** The initial pass only wrote a flat `.jsonl` dump and a static `.md` file without resume checkpoints, SQLite storage, or an interactive Ask-Box. We replaced the pipeline with SQLite WAL checkpoints, pre-display trust checks, and a grounded Text-to-SQL web dashboard.
