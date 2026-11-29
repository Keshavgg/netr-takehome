#!/usr/bin/env python3
"""
Grounded AI Ask-Box for Peakfuel's Morning Brief.

How we know its answers are right:
1. Two-step Text-to-SQL grounding: the LLM never guesses metrics from memory.
   It generates a read-only SQLite SELECT query against `data/quickshelf.db`.
2. We validate the SQL (SELECT/WITH only, read-only SQLite URI `mode=ro`), execute
   it against the real database, and feed the exact returned rows back to the LLM.
3. Every response returns the plain-English answer PLUS the exact SQL query
   and raw rows so the brand manager can verify every number directly.

Reads the model API key from environment variables:
- GEMINI_API_KEY (or GOOGLE_API_KEY)
- OPENAI_API_KEY
- ANTHROPIC_API_KEY
- LLM_API_KEY (auto-detected or paired with LLM_PROVIDER=openai|gemini|anthropic)
"""

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from checks import run_trust_checks
from storage import DEFAULT_DB_PATH, get_conn

SCHEMA_DOC = """
SQLite Schema (read-only):
1. stores(store_id TEXT PK, name TEXT, city TEXT, lat REAL, lng REAL)
   -- Cities: 'Bengaluru', 'Pune'
2. keywords(keyword TEXT PK, monthly_searches INTEGER)
   -- e.g. 'protein bar' (92000), 'peanut butter' (71000), 'oats' (64000), ...
3. serp_items(day TEXT, store_id TEXT, keyword TEXT, position INTEGER, product_id TEXT,
              title TEXT, brand TEXT, price INTEGER, mrp INTEGER, in_stock INTEGER, sponsored INTEGER)
   -- day: '2026-11-01' through '2026-11-14'
   -- brands: 'Peakfuel' (our brand), 'Brawn', 'Nutrova', 'Grainly', 'Cocobloom', 'FitFolk'
   -- position: 1 is top of screen; 1..8 is first screen
   -- in_stock: 1=in stock, 0=out of stock
   -- sponsored: 1=paid ad, 0=organic
   -- Weighted Visibility Score (WVS) formula: SUM(k.monthly_searches * (1.0 / s.position))
4. crawl_state(store_id TEXT, keyword TEXT, day TEXT, status TEXT, pages_fetched INTEGER,
               total_expected INTEGER, error_note TEXT, updated_at TEXT)
   -- status: 'done', 'empty', 'partial', 'failed'
"""

FORBIDDEN_SQL = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX)\b",
    re.IGNORECASE,
)


def _detect_provider() -> tuple[str | None, str | None]:
    if os.environ.get("OPENAI_API_KEY"):
        return "openai", os.environ["OPENAI_API_KEY"]
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini", os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic", os.environ["ANTHROPIC_API_KEY"]
    key = os.environ.get("LLM_API_KEY")
    if key:
        prov = os.environ.get("LLM_PROVIDER", "").lower()
        if prov in ("openai", "gemini", "anthropic"):
            return prov, key
        if key.startswith("AIza"):
            return "gemini", key
        if key.startswith("sk-ant-"):
            return "anthropic", key
        return "openai", key
    return None, None


def _call_llm(system_prompt: str, user_prompt: str) -> str:
    provider, key = _detect_provider()
    if not provider or not key:
        raise RuntimeError("NO_API_KEY")

    if provider == "openai":
        model = os.environ.get("LLM_MODEL", "gpt-4o-mini")
        body = json.dumps({
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }).encode()
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        return data["choices"][0]["message"]["content"].strip()

    if provider == "gemini":
        model = os.environ.get("LLM_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0},
        }).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()

    if provider == "anthropic":
        model = os.environ.get("LLM_MODEL", "claude-3-5-haiku-latest")
        body = json.dumps({
            "model": model,
            "max_tokens": 1024,
            "temperature": 0,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=body,
            headers={
                "Content-Type": "application/json",
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        return data["content"][0]["text"].strip()

    raise RuntimeError(f"Unsupported provider: {provider}")


def _extract_sql(text: str) -> str:
    m = re.search(r"```sql\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if m:
        sql = m.group(1).strip()
    else:
        m2 = re.search(r"```\s*(.*?)```", text, re.DOTALL)
        sql = m2.group(1).strip() if m2 else text.strip()
    # Strip trailing semicolon
    sql = sql.rstrip(";").strip()
    return sql


def execute_safe_sql(sql: str, db_path: Path = DEFAULT_DB_PATH) -> list[dict]:
    cleaned = sql.strip()
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        raise ValueError("Only SELECT/WITH queries are permitted.")
    if ";" in cleaned:
        raise ValueError("Multiple SQL statements are not permitted.")
    if FORBIDDEN_SQL.search(cleaned):
        raise ValueError("Query contains forbidden SQL keywords.")

    conn = get_conn(db_path, readonly=True)
    try:
        cur = conn.execute(cleaned)
        rows = [dict(r) for r in cur.fetchmany(60)]
        return rows
    finally:
        conn.close()


def _fallback_sql(question: str) -> str:
    """Deterministic SQL fallback when no LLM API key is configured in env."""
    q = question.lower()
    if "stock" in q or "oos" in q:
        return (
            "SELECT s.day, st.city, st.name AS store, s.keyword, s.title, COUNT(*) AS oos_slots "
            "FROM serp_items s JOIN stores st ON s.store_id = st.store_id "
            "WHERE s.brand = 'Peakfuel' AND s.in_stock = 0 "
            "GROUP BY s.day, st.city, st.name, s.keyword, s.title "
            "ORDER BY s.day DESC, oos_slots DESC LIMIT 25"
        )
    if "competitor" in q or "brawn" in q or "who" in q:
        return (
            "SELECT s.brand, "
            "ROUND(SUM(k.monthly_searches * (1.0 / s.position)), 0) AS total_wvs, "
            "ROUND(SUM(CASE WHEN s.sponsored = 0 THEN k.monthly_searches * (1.0 / s.position) ELSE 0 END), 0) AS organic_wvs, "
            "ROUND(SUM(CASE WHEN s.sponsored = 1 THEN k.monthly_searches * (1.0 / s.position) ELSE 0 END), 0) AS sponsored_wvs "
            "FROM serp_items s JOIN keywords k ON s.keyword = k.keyword "
            "WHERE s.day = (SELECT MAX(day) FROM serp_items) "
            "GROUP BY s.brand ORDER BY total_wvs DESC"
        )
    # Check if a specific keyword is mentioned
    for kw in [
        "protein bar", "peanut butter", "oats", "muesli", "whey protein",
        "dark chocolate", "granola", "energy bar", "protein cookies",
        "trail mix", "protein shake", "matcha powder",
    ]:
        if kw in q:
            return (
                f"SELECT s.day, s.brand, "
                f"ROUND(SUM(k.monthly_searches * (1.0 / s.position)), 0) AS wvs, "
                f"ROUND(AVG(s.position), 2) AS avg_pos, "
                f"SUM(CASE WHEN s.in_stock = 0 THEN 1 ELSE 0 END) AS oos_slots "
                f"FROM serp_items s JOIN keywords k ON s.keyword = k.keyword "
                f"WHERE s.keyword = '{kw}' "
                f"GROUP BY s.day, s.brand "
                f"HAVING s.day >= '2026-11-08' AND s.brand IN ('Peakfuel', 'Brawn', 'Nutrova') "
                f"ORDER BY s.day DESC, wvs DESC"
            )
    return (
        "SELECT s.day, "
        "ROUND(SUM(k.monthly_searches * (1.0 / s.position)), 0) AS total_wvs, "
        "ROUND(SUM(CASE WHEN s.sponsored = 0 THEN k.monthly_searches * (1.0 / s.position) ELSE 0 END), 0) AS organic_wvs, "
        "ROUND(SUM(CASE WHEN s.sponsored = 1 THEN k.monthly_searches * (1.0 / s.position) ELSE 0 END), 0) AS sponsored_wvs, "
        "SUM(CASE WHEN s.in_stock = 0 THEN 1 ELSE 0 END) AS oos_slots "
        "FROM serp_items s JOIN keywords k ON s.keyword = k.keyword "
        "WHERE s.brand = 'Peakfuel' GROUP BY s.day ORDER BY s.day DESC LIMIT 14"
    )


def answer_question(question: str, db_path: Path = DEFAULT_DB_PATH) -> dict:
    question = (question or "").strip()
    if not question:
        return {"error": "Please enter a question."}

    trust = run_trust_checks(db_path)
    provider, _ = _detect_provider()

    if provider:
        sql_system = (
            "You are a SQLite analyst for Peakfuel on QuickShelf. "
            "Given the user's question and the schema below, return ONLY a single valid SQLite SELECT query "
            "(inside ```sql ... ```) that answers the question accurately. "
            "Always separate organic (sponsored=0) and sponsored (sponsored=1) when visibility is asked. "
            "Never invent columns.\n" + SCHEMA_DOC
        )
        try:
            raw_sql_resp = _call_llm(sql_system, f"Question: {question}")
            sql = _extract_sql(raw_sql_resp)
            rows = execute_safe_sql(sql, db_path)
        except Exception as e:
            # Retry once or fall back cleanly with error visible
            sql = _fallback_sql(question)
            rows = execute_safe_sql(sql, db_path)
            return {
                "answer": (
                    f"Fallback query executed (LLM SQL generation error: {e}). "
                    f"Returned {len(rows)} rows from quickshelf.db — inspect the verified table below."
                ),
                "sql": sql,
                "rows": rows,
                "provider": provider,
                "grounded": True,
                "trust_note": trust["reason"],
            }

        synth_system = (
            "You are Peakfuel's brand analytics assistant. Answer the user's question in 2-4 crisp sentences "
            "using ONLY the SQL query results provided below. Cite exact numbers from the rows. "
            "If the data is empty or partial, say so honestly and never report missing data as zero. "
            f"Data coverage note: {trust['reason']}"
        )
        synth_user = (
            f"Question: {question}\n\n"
            f"SQL executed:\n{sql}\n\n"
            f"Rows returned ({len(rows)}):\n{json.dumps(rows, indent=2)}"
        )
        answer = _call_llm(synth_system, synth_user)
        return {
            "answer": answer,
            "sql": sql,
            "rows": rows,
            "provider": provider,
            "grounded": True,
            "trust_note": trust["reason"],
        }

    # No API key in environment -> deterministic grounded SQL + clear note
    sql = _fallback_sql(question)
    rows = execute_safe_sql(sql, db_path)
    preview = json.dumps(rows[:3], indent=2) if rows else "No matching rows."
    return {
        "answer": (
            "No LLM API key detected in environment (`OPENAI_API_KEY`, `GEMINI_API_KEY`, or `ANTHROPIC_API_KEY`). "
            f"Executed deterministic SQL fallback against `quickshelf.db` and retrieved {len(rows)} verified rows. "
            "Set an API key env var and restart `server.py` for full natural-language synthesis."
        ),
        "sql": sql,
        "rows": rows,
        "provider": "sql_fallback (no env key)",
        "grounded": True,
        "trust_note": trust["reason"],
    }
