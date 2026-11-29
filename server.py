#!/usr/bin/env python3
"""
Peakfuel Morning Brief Web Server (The Page + Ask-Box).

Run: python3 server.py [--port 8000]
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from analyse import compute_dashboard_payload
from askbox import answer_question
from storage import DEFAULT_DB_PATH

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Peakfuel · Morning Shelf Brief</title>
<style>
  :root {
    --bg: #0b0e14; --card: #121722; --border: #1e2636;
    --text: #e6edf3; --muted: #8b949e; --accent: #38bdf8;
    --green: #22c55e; --amber: #f59e0b; --red: #ef4444;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.5;
  }
  .wrap { max-width: 1200px; margin: 0 auto; padding: 24px 20px 64px; }
  header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; flex-wrap: wrap; gap: 12px; }
  h1 { font-size: 1.4rem; margin: 0; font-weight: 700; letter-spacing: -0.02em; }
  .badge { padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 600; }
  .badge.ok { background: rgba(34,197,94,0.15); color: var(--green); border: 1px solid rgba(34,197,94,0.3); }
  .badge.warn { background: rgba(245,158,11,0.15); color: var(--amber); border: 1px solid rgba(245,158,11,0.3); }
  .badge.bad { background: rgba(239,68,68,0.15); color: var(--red); border: 1px solid rgba(239,68,68,0.3); }
  .headline {
    background: linear-gradient(135deg, rgba(56,189,248,0.12), rgba(34,197,94,0.06));
    border: 1px solid rgba(56,189,248,0.3); border-radius: 12px;
    padding: 16px 20px; margin-bottom: 20px; font-size: 1.05rem; font-weight: 500;
  }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-bottom: 20px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
  .kpi-label { font-size: 0.78rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .kpi-val { font-size: 1.65rem; font-weight: 700; margin: 4px 0; }
  .kpi-sub { font-size: 0.84rem; color: var(--muted); }
  .up { color: var(--green); } .down { color: var(--red); }
  .two-col { display: grid; grid-template-columns: 1.2fr 1fr; gap: 16px; margin-bottom: 20px; }
  @media (max-width: 900px) { .two-col { grid-template-columns: 1fr; } }
  h2 { font-size: 1rem; margin: 0 0 12px; font-weight: 600; }
  table { width: 100%; border-collapse: collapse; font-size: 0.86rem; }
  th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; font-size: 0.78rem; text-transform: uppercase; }
  tr.self { background: rgba(56,189,248,0.08); font-weight: 600; }
  .ask-box { background: var(--card); border: 1px solid rgba(56,189,248,0.35); border-radius: 12px; padding: 18px; margin-bottom: 20px; }
  .ask-form { display: flex; gap: 10px; margin-top: 10px; }
  input[type=text] {
    flex: 1; padding: 10px 14px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--bg); color: var(--text); font-size: 0.95rem;
  }
  button {
    padding: 10px 18px; border-radius: 8px; border: none; background: var(--accent);
    color: #06101a; font-weight: 700; cursor: pointer; font-size: 0.9rem;
  }
  button:disabled { opacity: 0.5; cursor: wait; }
  .chips { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
  .chip {
    background: rgba(255,255,255,0.05); border: 1px solid var(--border);
    color: var(--muted); padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; cursor: pointer;
  }
  .chip:hover { color: var(--text); border-color: var(--accent); }
  .answer-box { margin-top: 14px; padding: 14px; background: var(--bg); border-radius: 8px; border: 1px solid var(--border); display: none; }
  details { margin-top: 10px; font-size: 0.82rem; color: var(--muted); }
  pre { background: #07090e; padding: 10px; border-radius: 6px; overflow-x: auto; color: #a5f3fc; font-size: 0.8rem; }
  .trust-panel { font-size: 0.86rem; color: var(--muted); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Peakfuel · Morning Shelf Brief</h1>
      <div id="subtitle" style="color:var(--muted);font-size:0.85rem;">Loading latest snapshot…</div>
    </div>
    <div id="trustBadge" class="badge warn">Checking data…</div>
  </header>

  <div id="headline" class="headline">Loading morning brief…</div>

  <!-- ASK BOX -->
  <section class="ask-box">
    <h2>Ask-Box · Plain-English Data Assistant</h2>
    <div style="font-size:0.84rem;color:var(--muted);">
      Every answer runs a verified read-only SQL query on <code>quickshelf.db</code> and shows the exact SQL + rows returned.
    </div>
    <form class="ask-form" id="askForm">
      <input type="text" id="askInput" placeholder="e.g. How did we do on protein bar this week?" />
      <button type="submit" id="askBtn">Ask</button>
    </form>
    <div class="chips">
      <span class="chip" onclick="askPreset(this.textContent)">How did we do on protein bar this week?</span>
      <span class="chip" onclick="askPreset(this.textContent)">Which stores had Peakfuel out of stock on the latest day?</span>
      <span class="chip" onclick="askPreset(this.textContent)">Compare Brawn vs Peakfuel organic vs sponsored visibility</span>
    </div>
    <div class="answer-box" id="answerBox">
      <div id="answerText" style="white-space:pre-wrap;"></div>
      <details>
        <summary>Verify Answer (Exact SQL & Raw Rows)</summary>
        <div id="trustNote" style="margin-top:6px;"></div>
        <pre id="sqlCode"></pre>
        <pre id="sqlRows"></pre>
      </details>
    </div>
  </section>

  <!-- KPI CARDS -->
  <div class="grid" id="kpiGrid"></div>

  <!-- TREND + LEADERBOARD -->
  <div class="two-col">
    <div class="card">
      <h2>14-Day Visibility Trend (Organic vs Sponsored WVS)</h2>
      <div id="trendChart"></div>
    </div>
    <div class="card">
      <h2>Brand Leaderboard (Latest Day)</h2>
      <table>
        <thead><tr><th>Brand</th><th>Total WVS</th><th>Organic %</th><th>Share</th><th>Avg Pos</th></tr></thead>
        <tbody id="leaderBody"></tbody>
      </table>
    </div>
  </div>

  <!-- KEYWORDS + OOS -->
  <div class="two-col">
    <div class="card">
      <h2>Keyword Performance (7-Day Shift)</h2>
      <table>
        <thead><tr><th>Keyword</th><th>Searches</th><th>7d Shift</th><th>Top Comp</th><th>Driver</th></tr></thead>
        <tbody id="kwBody"></tbody>
      </table>
    </div>
    <div class="card">
      <h2>Out-of-Stock Alerts (Latest Day)</h2>
      <table>
        <thead><tr><th>SKU</th><th>OOS Slots</th><th>Stores Affected</th></tr></thead>
        <tbody id="oosBody"></tbody>
      </table>
    </div>
  </div>

  <!-- DATA TRUST PANEL -->
  <div class="card trust-panel">
    <h2>Data Quality & Coverage Audit (Never Imputed as Zero)</h2>
    <div id="trustDetails"></div>
  </div>
</div>

<script>
const fmt = n => n == null ? '—' : Number(n).toLocaleString();

function renderChart(trend) {
  if (!trend.length) return;
  const w = 560, h = 190, pad = 28;
  const maxV = Math.max(...trend.map(d => d.wvs), 1);
  const x = i => pad + (i / Math.max(trend.length - 1, 1)) * (w - pad * 2);
  const y = v => h - pad - (v / maxV) * (h - pad * 2);
  const ptsTot = trend.map((d, i) => `${x(i)},${y(d.wvs)}`).join(' ');
  const ptsOrg = trend.map((d, i) => `${x(i)},${y(d.wvs_organic)}`).join(' ');
  const ptsSpo = trend.map((d, i) => `${x(i)},${y(d.wvs_sponsored)}`).join(' ');
  document.getElementById('trendChart').innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;">
      <polyline fill="none" stroke="#38bdf8" stroke-width="2.5" points="${ptsTot}"/>
      <polyline fill="none" stroke="#22c55e" stroke-width="2" stroke-dasharray="4,3" points="${ptsOrg}"/>
      <polyline fill="none" stroke="#f59e0b" stroke-width="2" points="${ptsSpo}"/>
      <text x="${pad}" y="14" fill="#38bdf8" font-size="11">Total WVS</text>
      <text x="${pad+80}" y="14" fill="#22c55e" font-size="11">Organic (Owned)</text>
      <text x="${pad+195}" y="14" fill="#f59e0b" font-size="11">Sponsored (Rented)</text>
      <text x="${pad}" y="${h-6}" fill="#8b949e" font-size="10">${trend[0].day}</text>
      <text x="${w-pad-58}" y="${h-6}" fill="#8b949e" font-size="10">${trend[trend.length-1].day}</text>
    </svg>`;
}

async function loadDashboard() {
  const res = await fetch('/api/dashboard');
  const d = await res.json();
  const t = d.trust || {};
  const badge = document.getElementById('trustBadge');
  badge.textContent = `${t.trust_status} · ${t.coverage_pct}% measured`;
  badge.className = 'badge ' + (t.trust_status === 'TRUSTED' ? 'ok' : (t.trust_status === 'TRUSTED_WITH_CAVEATS' ? 'warn' : 'bad'));

  if (!d.ready) {
    document.getElementById('headline').textContent = t.reason || 'No crawl data found. Run python3 crawler.py';
    return;
  }

  document.getElementById('subtitle').textContent = `Latest Snapshot: ${d.latest_day} · Compared vs ${d.prev_day} (DoD) & ${d.week_ago_day} (7d)`;
  document.getElementById('headline').textContent = d.headline;

  const k = d.kpis;
  const dodCls = k.dod_pct >= 0 ? 'up' : 'down';
  const wowCls = k.wow_pct >= 0 ? 'up' : 'down';
  document.getElementById('kpiGrid').innerHTML = `
    <div class="card"><div class="kpi-label">Total WVS</div><div class="kpi-val">${fmt(k.wvs)}</div>
      <div class="kpi-sub"><span class="${dodCls}">${k.dod_pct >= 0 ? '↑':'↓'} ${Math.abs(k.dod_pct)}% DoD</span> · <span class="${wowCls}">${k.wow_pct >= 0 ? '↑':'↓'} ${Math.abs(k.wow_pct)}% 7d</span></div></div>
    <div class="card"><div class="kpi-label">Owned (Organic) vs Rented</div><div class="kpi-val">${k.organic_ratio_pct}%</div>
      <div class="kpi-sub">${fmt(k.wvs_organic)} organic / ${fmt(k.wvs_sponsored)} sponsored</div></div>
    <div class="card"><div class="kpi-label">First-Screen Slots (1–8)</div><div class="kpi-val">${fmt(k.top8_slots)}</div>
      <div class="kpi-sub">Market Share: ${k.share_pct}% · Avg Pos: ${k.avg_pos}</div></div>
    <div class="card"><div class="kpi-label">In-Stock Rate</div><div class="kpi-val">${k.in_stock_rate_pct}%</div>
      <div class="kpi-sub">${k.oos_count} OOS slots on ${d.latest_day}</div></div>
  `;

  renderChart(d.trend);

  document.getElementById('leaderBody').innerHTML = d.leaderboard.map(b => `
    <tr class="${b.is_self ? 'self':''}">
      <td>${b.brand}${b.is_self ? ' 🎯':''}</td><td>${fmt(b.wvs)}</td>
      <td>${b.organic_pct}%</td><td>${b.share_pct}%</td><td>${b.avg_pos}</td>
    </tr>`).join('');

  document.getElementById('kwBody').innerHTML = d.keywords.map(kw => `
    <tr>
      <td>${kw.keyword}</td><td>${fmt(kw.monthly_searches)}</td>
      <td class="${kw.delta_vs_week_pct >= 0 ? 'up':'down'}">${kw.delta_vs_week_pct >= 0 ? '+':''}${kw.delta_vs_week_pct}%</td>
      <td>${kw.top_competitor || '—'}</td><td>${kw.driver}</td>
    </tr>`).join('');

  document.getElementById('oosBody').innerHTML = d.oos_skus.length
    ? d.oos_skus.map(s => `<tr><td>${s.title}</td><td>${s.oos_count}/${s.total_appearances}</td><td>${s.stores_affected.join(', ')}</td></tr>`).join('')
    : '<tr><td colspan="3">No out-of-stock SKUs detected today.</td></tr>';

  document.getElementById('trustDetails').innerHTML = `
    <p><strong>${t.reason}</strong> (${t.measured_combos} complete / ${t.expected_combos} expected; ${t.unmeasured_combos} unmeasured).</p>
    <ul>${(t.anomalies || []).slice(0, 8).map(a => `<li>${a.message}</li>`).join('')}</ul>
  `;
}

async function askPreset(text) {
  document.getElementById('askInput').value = text;
  document.getElementById('askForm').dispatchEvent(new Event('submit'));
}

document.getElementById('askForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const q = document.getElementById('askInput').value.trim();
  if (!q) return;
  const btn = document.getElementById('askBtn');
  btn.disabled = true; btn.textContent = 'Querying…';
  try {
    const res = await fetch('/api/ask', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({question: q})
    });
    const data = await res.json();
    document.getElementById('answerBox').style.display = 'block';
    document.getElementById('answerText').textContent = data.answer || data.error;
    document.getElementById('trustNote').textContent = `Provider: ${data.provider || '—'} | ${data.trust_note || ''}`;
    document.getElementById('sqlCode').textContent = data.sql || '';
    document.getElementById('sqlRows').textContent = JSON.stringify(data.rows || [], null, 2);
  } finally {
    btn.disabled = false; btn.textContent = 'Ask';
  }
});

loadDashboard();
</script>
</body>
</html>
"""


class AppHandler(BaseHTTPRequestHandler):
    db_path = DEFAULT_DB_PATH

    def log_message(self, *args):
        pass

    def _send(self, code: int, content_type: str, body: bytes):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            return self._send(200, "text/html; charset=utf-8", HTML_PAGE.encode())
        if path == "/api/dashboard":
            payload = compute_dashboard_payload(self.db_path)
            return self._send(200, "application/json", json.dumps(payload).encode())
        return self._send(404, "application/json", b'{"error":"not_found"}')

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/ask":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw)
            except Exception:
                return self._send(400, "application/json", b'{"error":"invalid_json"}')
            resp = answer_question(body.get("question", ""), self.db_path)
            return self._send(200, "application/json", json.dumps(resp).encode())
        return self._send(404, "application/json", b'{"error":"not_found"}')


def main():
    ap = argparse.ArgumentParser(description="Peakfuel Morning Brief Web App")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default=str(DEFAULT_DB_PATH))
    args = ap.parse_args()
    AppHandler.db_path = args.db
    print(f"Peakfuel Morning Brief running at http://127.0.0.1:{args.port}")
    ThreadingHTTPServer(("127.0.0.1", args.port), AppHandler).serve_forever()


if __name__ == "__main__":
    main()
