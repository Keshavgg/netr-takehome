# Peakfuel — QuickShelf Analytics

**Netr Founding Engineer Take-Home** | Keshav Jindal | Deadline: Nov 30 2026

---

## What this does

Crawls the QuickShelf mock API (14 days × 12 stores × 12 keywords × up to 3 pages) and produces daily brand-visibility analytics for **Peakfuel**, answering the four questions a brand manager asks every morning:

1. **How visible were we yesterday, and is it going up or down?** → Weighted Visibility Score (WVS), day-over-day trend
2. **Where did we lose ground?** → keyword × store position breakdown, ranked by search volume
3. **Is that because of a competitor, our ads, or stock?** → organic/sponsored split, top competitor per keyword
4. **Is anything out of stock that shouldn't be?** → OOS flags per keyword × store

---

## Quick start

```bash
# 1. Start the mock server (Python 3.10+, stdlib only)
python quickshelf_mock.py          # → http://127.0.0.1:8765

# 2. Crawl all data (in a new terminal)
python crawler.py                  # writes data/raw_results.jsonl

# 3. Analyse and generate report
python analyse.py                  # writes data/metrics.json + reports/daily_summary.md

# 4. View the report
cat reports/daily_summary.md
```

No third-party dependencies. Pure Python 3.10+.

---

## Project structure

```
.
├── quickshelf_mock.py     # Mock server (provided)
├── QUICKSHELF_API.md      # API reference (provided)
├── BACKGROUND.md          # Brand context (provided)
│
├── crawler.py             # Resilient API crawler
├── analyse.py             # Metrics engine + report generator
├── README.md              # This file
│
├── data/
│   ├── raw_results.jsonl  # Raw page-level crawl output (generated)
│   ├── metrics.json       # Daily aggregate metrics per brand (generated)
│   └── keyword_store.json # Keyword × store breakdown (generated)
│
└── reports/
    └── daily_summary.md   # Morning brief (generated)
```

---

## Design decisions

### Metric: Weighted Visibility Score (WVS)

> WVS = Σ_keyword [ monthly_searches_k × Σ_store_appearances( 1 / position ) ]

- **Why position-discounted?** Position 1 is worth far more than position 20. Using `1/pos` is a simple, interpretable discount that matches how the brief describes shopper behaviour ("products the shopper never sees almost never get bought").
- **Why search-volume-weighted?** Losing rank on "protein bar" (92k searches/month) is 38× worse than losing rank on "matcha powder" (2.4k). A flat average hides this.
- **Organic vs Sponsored split is always kept separate.** A brand that only shows up in sponsored slots loses visibility the day the budget stops.

### Crawler resilience

| Problem | Handling |
|---------|----------|
| 429 rate-limit | Read `Retry-After` header, global pause, retry |
| 500 / 502 errors | Exponential back-off, up to 5 retries |
| Soft empty (200 OK, empty results) | Logged; `total` field determines if truly empty vs error |
| `total` field missing | Record flagged, combo skipped |
| Slow store (8s timeout) | `timeout=15` on each request |
| Concurrency | 4 threads — stays comfortably below the 12 req/s bucket |

### Data quality principle

> **A number they can't trust is worse than no number. If something wasn't measured, say so. Never show it as zero.**

Missing combos (from server errors or dropped requests) are counted and reported in the daily brief. They are never imputed as zero.

---

## Key findings from the data

After running the full crawl and analysis, the report at `reports/daily_summary.md` contains:

- Peakfuel's WVS trend over 14 days (Nov 1–14)
- Organic vs sponsored visibility split
- Keywords where Peakfuel lost ground, ranked by search volume
- Out-of-stock alerts
- Full competitor ranking by WVS

---

## Author

**Keshav Jindal**  
B.Tech CSE, MAIT Delhi (2027) | CGPA 7.78  
Prev: AI SWE @ Visa, AI SWE Voice AI @ Atlys  
GitHub: https://github.com/Keshavgg  
LinkedIn: https://www.linkedin.com/in/keshav-jindal-ai
