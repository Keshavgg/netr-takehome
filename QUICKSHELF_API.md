# QuickShelf API

QuickShelf is a fake quick-commerce platform. Start it with `python quickshelf_mock.py` (default `http://127.0.0.1:8765`). All data is synthetic.

It simulates 14 days of search results, **2026-11-01 to 2026-11-14**, for a set of stores in two cities. You ask for a past day with the `day` parameter.

The brand you are building for is **Peakfuel**. New to quick commerce? `BACKGROUND.md` explains how our clients think about this data.

## Endpoints

### `GET /v1/stores`
```json
{"stores": [{"store_id": "S01", "name": "Koramangala", "city": "Bengaluru", "lat": 12.9352, "lng": 77.6245}, ...]}
```

### `GET /v1/keywords`
Keywords to track, with monthly search volume.
```json
{"keywords": [{"keyword": "protein bar", "monthly_searches": 92000}, ...]}
```

### `GET /v1/search?store=S01&keyword=protein%20bar&day=2026-11-05&page=1`
One page (up to 8 results) of what a shopper at that store saw when searching that keyword on that day.
```json
{
  "store_id": "S01", "keyword": "protein bar", "day": "2026-11-05",
  "page": 1, "total": 20, "has_next": true,
  "results": [
    {"position": 1, "product_id": "P014", "title": "...", "brand": "Cocobloom",
     "price": 85, "mrp": 95, "in_stock": true, "sponsored": true},
    ...
  ]
}
```
- `total` is the number of results across all pages for that search. It is always present on a valid response.
- `position` is the slot on screen (1 = top), counting sponsored and organic results together.
- A search can legitimately have no results (`total: 0`).
- Pages run 1 to 3 at most.

### `GET /health`
Server status and request counters. Not rate limited.

## Behaviour
- The server is rate limited. Over the limit it returns `429` with a `Retry-After` header (seconds).
- Like any real platform, it sometimes fails, and not always loudly. Your crawler and your data checks should assume that.
