# Netr Take-Home — AI Collaboration Logs

This document contains the AI workflow, prompts, reasoning steps, and iterations used during the development of the Peakfuel QuickShelf crawler and analytics engine.

## 1. System Prompt & Strategy
- Objective: Extract the brief and mock server from Google Drive, understand brand manager priorities, build an end-to-end resilient crawler and analytics engine, and present clear morning insights.
- Constraint Awareness: Standard library only (Python 3.10+), no 3rd party dependencies, graceful handling of platform instability (429, 500, 502, soft errors).

## 2. Metric Design (WVS)
- Question explored: How to synthesize multi-store, multi-keyword visibility without hiding critical drop-offs?
- Formulation chosen: `WVS = Σ_keyword [ monthly_searches_k × Σ_store_appearances(1 / position) ]`
- Principle: Position 1 carries maximal intent; position 20 carries near zero. Organic vs sponsored visibility must never be merged into a single vanity number.

## 3. Crawler Resilience Iterations
- Issue: Mock server enforces token bucket rate-limiting (12 req/s) and injects deliberate 502 upstream errors and soft-error payloads.
- Resolution: Implemented thread-safe `_global_pause_until` driven by `Retry-After` headers, exponential backoff on 500/502, and SERP pagination stitching with position deduplication.

## 4. Key Business Takeaways Verified
- Total WVS: 3,345,459 (Rank #2).
- Earned/Organic WVS: 3,226,959 (Rank #1, 96% organic ratio vs Brawn's 61%).
- Inventory friction: 42 out-of-stock appearances flagged, concentrated in energy bars.
