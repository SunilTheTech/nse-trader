const API = "http://127.0.0.1:8000/api";
const WS_URL = "ws://127.0.0.1:8000/ws/watchlist";

let state = {
  watchlist: [],
  selectedSymbol: null,
  chartMode: "intraday",
  chart: null,
  ws: null,
  wsRetryMs: 2000,
};

// ---------- Clock & market hours (IST) ----------
function updateClock() {
  const now = new Date();
  const istString = now.toLocaleString("en-US", { timeZone: "Asia/Kolkata", hour12: false });
  const ist = new Date(istString);
  document.getElementById("clock").textContent = ist.toLocaleTimeString("en-IN", { hour12: false });

  const day = ist.getDay(); // 0 Sun .. 6 Sat
  const minutes = ist.getHours() * 60 + ist.getMinutes();
  const isWeekday = day >= 1 && day <= 5;
  const isMarketHours = minutes >= (9 * 60 + 15) && minutes <= (15 * 60 + 30);
  const open = isWeekday && isMarketHours;

  const dot = document.getElementById("market-dot");
  const label = document.getElementById("market-state");
  dot.className = "dot " + (open ? "open" : "closed");
  label.textContent = open ? "NSE market hours" : "market closed — showing last available data";
}
setInterval(updateClock, 1000);
updateClock();

// ---------- Tabs ----------
document.querySelectorAll(".tab-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("tab-" + btn.dataset.tab).classList.add("active");
    if (btn.dataset.tab === "screener") loadScreener();
    if (btn.dataset.tab === "simulator") loadSimulator();
    if (btn.dataset.tab === "performance") loadPerformance();
  });
});

// ---------- Watchlist / Dashboard ----------
function applyWatchlistData(stocks) {
  state.watchlist = stocks.filter(s => !s.error);
  renderWatchlistTable();
  renderTicker();
  populateTradeSymbolSelect();
  if (!state.selectedSymbol && state.watchlist.length) {
    selectSymbol(state.watchlist[0].symbol);
  } else if (state.selectedSymbol) {
    renderTradePlan(state.watchlist.find(w => w.symbol === state.selectedSymbol));
  }
}

async function loadWatchlist() {
  const tbody = document.querySelector("#watchlist-table tbody");
  try {
    const res = await fetch(`${API}/watchlist`);
    const data = await res.json();
    applyWatchlistData(data.stocks);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="8" class="loading-row">Could not reach backend. Is the server running? (${e.message})</td></tr>`;
  }
}

// ---------- Live WebSocket feed ----------
function connectLiveFeed() {
  const dot = document.getElementById("live-dot");
  const label = document.getElementById("live-state");
  const ws = new WebSocket(WS_URL);
  state.ws = ws;

  ws.onopen = () => {
    dot.className = "dot connected";
    label.textContent = "live feed connected";
    state.wsRetryMs = 2000;
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === "watchlist") {
        applyWatchlistData(msg.stocks);
        if (state.selectedSymbol) loadChart(true); // refresh chart data quietly
      }
    } catch (e) { /* ignore malformed frame */ }
  };

  ws.onclose = () => {
    dot.className = "dot disconnected";
    label.textContent = "live feed disconnected — retrying…";
    setTimeout(connectLiveFeed, state.wsRetryMs);
    state.wsRetryMs = Math.min(state.wsRetryMs * 1.5, 20000);
    // fall back to a one-off poll so the UI isn't stale while we retry
    loadWatchlist();
  };

  ws.onerror = () => ws.close();
}

function fmtPct(v) {
  if (v === null || v === undefined) return "—";
  const cls = v >= 0 ? "up" : "down";
  return `<span class="${cls}">${v >= 0 ? "+" : ""}${v.toFixed(2)}%</span>`;
}

function signalBadge(sig) {
  const cls = (sig || "wait").toLowerCase();
  const label = sig || "WAIT";
  return `<span class="signal-badge ${cls}">${label}</span>`;
}

function renderWatchlistTable() {
  const tbody = document.querySelector("#watchlist-table tbody");
  if (!state.watchlist.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="loading-row">No data available.</td></tr>`;
    return;
  }
  // keep currently selected row highlighted across refreshes
  tbody.innerHTML = state.watchlist.map(s => `
    <tr data-symbol="${s.symbol}" class="${s.symbol === state.selectedSymbol ? 'selected-row' : ''}">
      <td>${s.symbol}</td>
      <td>₹${s.ltp ?? "—"}</td>
      <td>${fmtPct(s.changePct)}</td>
      <td>₹${s.vwap ?? "—"}</td>
      <td>${s.rsi14 ?? "—"}</td>
      <td>${s.rvol ?? "—"}</td>
      <td>${s.volume?.toLocaleString("en-IN") ?? "—"}</td>
      <td>${signalBadge(s.signal)}</td>
    </tr>
  `).join("");
  tbody.querySelectorAll("tr").forEach(row => {
    row.addEventListener("click", () => selectSymbol(row.dataset.symbol));
  });
}

async function renderTradePlan(stockRow) {
  const badge = document.getElementById("plan-badge");
  const grid = document.getElementById("plan-grid");
  const reasonsEl = document.getElementById("plan-reasons");
  if (!stockRow || !state.selectedSymbol) return;

  // Pull the richer /signal endpoint for full reasoning (watchlist row only has the summary fields)
  let sig;
  try {
    const res = await fetch(`${API}/stock/${state.selectedSymbol}/signal`);
    sig = await res.json();
  } catch (e) {
    return;
  }

  badge.className = "signal-badge " + (sig.signal || "wait").toLowerCase();
  badge.textContent = sig.signal || "WAIT";

  if (sig.signal === "BUY" || sig.signal === "SELL") {
    grid.innerHTML = `
      <div class="plan-stat"><span class="label">Entry</span><span class="value">₹${sig.entry}</span></div>
      <div class="plan-stat"><span class="label">Stop-loss</span><span class="value down">₹${sig.stopLoss}</span></div>
      <div class="plan-stat"><span class="label">Target</span><span class="value up">₹${sig.target}</span></div>
      <div class="plan-stat"><span class="label">Reward:Risk</span><span class="value">1 : ${sig.rewardRiskRatio}</span></div>
    `;
  } else {
    grid.innerHTML = `<div class="plan-stat" style="grid-column: 1 / -1;"><span class="label">Status</span><span class="value">No clean entry right now — ${sig.note || 'waiting for confirmation'}</span></div>`;
  }

  reasonsEl.innerHTML = (sig.reasons || []).map(r => `<li>${r}</li>`).join("")
    + (sig.note && (sig.signal === 'BUY' || sig.signal === 'SELL') ? `<li><em>${sig.note}</em></li>` : "");
}

function renderTicker() {
  const track = document.getElementById("ticker-track");
  if (!state.watchlist.length) return;
  const items = state.watchlist.map(s => {
    const cls = (s.changePct ?? 0) >= 0 ? "up" : "down";
    const arrow = (s.changePct ?? 0) >= 0 ? "▲" : "▼";
    return `<span class="tkr-item"><span class="tkr-sym">${s.symbol}</span>₹${s.ltp} <span class="${cls}">${arrow} ${Math.abs(s.changePct ?? 0).toFixed(2)}%</span></span>`;
  }).join("");
  track.innerHTML = items + items; // duplicate for seamless loop
}

async function selectSymbol(symbol) {
  state.selectedSymbol = symbol;
  document.getElementById("chart-symbol-title").textContent = symbol;
  document.querySelectorAll("#watchlist-table tbody tr").forEach(row => {
    row.classList.toggle("selected-row", row.dataset.symbol === symbol);
  });
  await loadChart();
  const row = state.watchlist.find(w => w.symbol === symbol);
  renderTradePlan(row);
}

document.querySelectorAll(".chart-toggle .chip").forEach(chip => {
  chip.addEventListener("click", () => {
    document.querySelectorAll(".chart-toggle .chip").forEach(c => c.classList.remove("active"));
    chip.classList.add("active");
    state.chartMode = chip.dataset.mode;
    loadChart();
  });
});

async function loadChart(quiet = false) {
  if (!state.selectedSymbol) return;
  const res = await fetch(`${API}/stock/${state.selectedSymbol}/history?mode=${state.chartMode}`);
  if (!res.ok) return;
  const data = await res.json();
  const labels = data.points.map(p => state.chartMode === "intraday"
    ? p.t.split(" ")[1]?.slice(0, 5) ?? p.t
    : p.t.split(" ")[0]);
  const closes = data.points.map(p => p.c);

  const ctx = document.getElementById("price-chart");
  if (state.chart) state.chart.destroy();
  state.chart = new Chart(ctx, {
    type: "line",
    data: {
      labels,
      datasets: [{
        label: data.symbol,
        data: closes,
        borderColor: "#E8A33D",
        backgroundColor: "rgba(232,163,61,0.08)",
        fill: true,
        tension: 0.15,
        pointRadius: 0,
        borderWidth: 1.5,
      }],
    },
    options: {
      responsive: true,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { color: "#8B96AC", maxTicksLimit: 8 }, grid: { color: "#1a2333" } },
        y: { ticks: { color: "#8B96AC" }, grid: { color: "#1a2333" } },
      },
    },
  });

  const s = state.watchlist.find(w => w.symbol === state.selectedSymbol);
  if (s) {
    document.getElementById("chart-stats").innerHTML = `
      <span>Open <b>₹${s.dayOpen ?? "—"}</b></span>
      <span>High <b>₹${s.dayHigh ?? "—"}</b></span>
      <span>Low <b>₹${s.dayLow ?? "—"}</b></span>
      <span>Prev Close <b>₹${s.prevClose ?? "—"}</b></span>
      <span>VWAP <b>₹${s.vwap ?? "—"}</b></span>
    `;
  }
}

document.getElementById("refresh-watchlist").addEventListener("click", loadWatchlist);

// ---------- Screener ----------
async function loadScreener() {
  const tbody = document.querySelector("#screener-table tbody");
  tbody.innerHTML = `<tr><td colspan="5" class="loading-row">Scanning Nifty 50…</td></tr>`;
  const res = await fetch(`${API}/screener`);
  const data = await res.json();
  if (!data.results.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="loading-row">No signals right now.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.results.map(r => `
    <tr>
      <td>${r.symbol}</td>
      <td>₹${r.ltp}</td>
      <td>${fmtPct(r.changePct)}</td>
      <td>${r.score}</td>
      <td>${r.flags.map(f => `<span class="flag-badge">${f}</span>`).join("")}</td>
    </tr>
  `).join("");
}
document.getElementById("run-screener").addEventListener("click", loadScreener);

// ---------- Simulator ----------
function populateTradeSymbolSelect() {
  const select = document.getElementById("trade-symbol");
  const current = select.value;
  select.innerHTML = state.watchlist.map(s => `<option value="${s.symbol}">${s.symbol}</option>`).join("");
  if (current) select.value = current;
  select.addEventListener("change", autofillPrice);
  autofillPrice();
}

function autofillPrice() {
  const symbol = document.getElementById("trade-symbol").value;
  const s = state.watchlist.find(w => w.symbol === symbol);
  if (s && s.ltp) document.getElementById("trade-price").value = s.ltp;
}

async function loadSimulator() {
  const res = await fetch(`${API}/simulator/portfolio`);
  const data = await res.json();
  document.getElementById("sim-cash").textContent = `₹${data.cash.toLocaleString("en-IN")}`;
  document.getElementById("sim-unrealized").textContent = `₹${data.unrealizedPnlTotal.toLocaleString("en-IN")}`;
  document.getElementById("sim-realized").textContent = `₹${data.realizedPnlTotal.toLocaleString("en-IN")}`;
  const netWorth = data.cash + data.holdings.reduce((sum, h) => sum + (h.ltp ? h.ltp * h.qty : h.avg_price * h.qty), 0);
  document.getElementById("sim-networth").textContent = `₹${netWorth.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

  const tbody = document.querySelector("#holdings-table tbody");
  tbody.innerHTML = data.holdings.length ? data.holdings.map(h => `
    <tr>
      <td>${h.symbol}</td>
      <td>${h.qty}</td>
      <td>₹${h.avg_price.toFixed(2)}</td>
      <td>₹${h.ltp ?? "—"}</td>
      <td class="${(h.unrealizedPnl ?? 0) >= 0 ? 'up' : 'down'}">₹${h.unrealizedPnl ?? "—"}</td>
      <td><button class="btn-ghost quick-sell" data-symbol="${h.symbol}" data-qty="${h.qty}" data-ltp="${h.ltp}">Sell all</button></td>
    </tr>
  `).join("") : `<tr><td colspan="6" class="loading-row">No holdings yet.</td></tr>`;

  tbody.querySelectorAll(".quick-sell").forEach(btn => {
    btn.addEventListener("click", async () => {
      await placeTrade("sell", btn.dataset.symbol, Number(btn.dataset.qty), Number(btn.dataset.ltp));
    });
  });

  const tradesRes = await fetch(`${API}/simulator/trades`);
  const tradesData = await tradesRes.json();
  const ttbody = document.querySelector("#trades-table tbody");
  ttbody.innerHTML = tradesData.trades.length ? tradesData.trades.map(t => `
    <tr>
      <td>${new Date(t.timestamp * 1000).toLocaleString("en-IN")}</td>
      <td>${t.symbol}</td>
      <td class="${t.side === 'BUY' ? 'up' : 'down'}">${t.side}</td>
      <td>${t.qty}</td>
      <td>₹${t.price.toFixed(2)}</td>
      <td>${t.realized_pnl !== null ? `₹${t.realized_pnl.toFixed(2)}` : "—"}</td>
    </tr>
  `).join("") : `<tr><td colspan="6" class="loading-row">No trades yet.</td></tr>`;
}

async function placeTrade(side, symbol, qty, price) {
  const msg = document.getElementById("trade-msg");
  msg.className = "form-msg";
  msg.textContent = "Placing paper trade…";
  try {
    const res = await fetch(`${API}/simulator/${side}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbol, qty, price }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Trade failed");
    msg.className = "form-msg success";
    msg.textContent = `${side.toUpperCase()} ${qty} ${symbol} @ ₹${price} confirmed (paper trade).`;
    await loadSimulator();
  } catch (e) {
    msg.className = "form-msg error";
    msg.textContent = e.message;
  }
}

document.getElementById("buy-btn").addEventListener("click", () => {
  placeTrade("buy",
    document.getElementById("trade-symbol").value,
    Number(document.getElementById("trade-qty").value),
    Number(document.getElementById("trade-price").value));
});
document.getElementById("sell-btn").addEventListener("click", () => {
  placeTrade("sell",
    document.getElementById("trade-symbol").value,
    Number(document.getElementById("trade-qty").value),
    Number(document.getElementById("trade-price").value));
});
document.getElementById("reset-sim").addEventListener("click", async () => {
  if (!confirm("Reset paper portfolio back to ₹1,000 cash? This clears all holdings and trade history.")) return;
  await fetch(`${API}/simulator/reset`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ startingCash: 1000 }),
  });
  await loadSimulator();
});

// ---------- Performance / accuracy tracking ----------
async function loadPerformance() {
  const [summaryRes, topRes, logRes] = await Promise.all([
    fetch(`${API}/performance/summary?source=backtest`),
    fetch(`${API}/performance/top-stocks?source=backtest&limit=10`),
    fetch(`${API}/performance/log?source=backtest&limit=30`),
  ]);
  const summary = await summaryRes.json();
  const top = await topRes.json();
  const log = await logRes.json();

  document.getElementById("perf-total").textContent = summary.totalResolved ?? "—";
  document.getElementById("perf-winrate").textContent = summary.winRatePct != null ? `${summary.winRatePct}%` : "—";
  document.getElementById("perf-wl").textContent = summary.totalResolved
    ? `${summary.wins} / ${summary.losses}` : "—";
  document.getElementById("perf-avgr").textContent = summary.avgRMultiple != null ? `${summary.avgRMultiple}R` : "—";

  const topBody = document.querySelector("#top-stocks-table tbody");
  topBody.innerHTML = top.stocks.length ? top.stocks.map(s => `
    <tr>
      <td>${s.symbol}</td>
      <td>${s.totalSignals}</td>
      <td class="${s.winRatePct >= 50 ? 'up' : 'down'}">${s.winRatePct}%</td>
      <td class="${s.avgRMultiple >= 0 ? 'up' : 'down'}">${s.avgRMultiple}R</td>
    </tr>
  `).join("") : `<tr><td colspan="4" class="loading-row">No stock has 5+ resolved signals yet — run a backtest first.</td></tr>`;

  const logBody = document.querySelector("#perf-log-table tbody");
  logBody.innerHTML = log.log.length ? log.log.map(l => {
    const outcome = l.outcome || "OPEN";
    return `
      <tr>
        <td>${new Date(l.fired_at * 1000).toLocaleString("en-IN", { dateStyle: "short", timeStyle: "short" })}</td>
        <td>${l.symbol}</td>
        <td class="${l.side === 'BUY' ? 'up' : 'down'}">${l.side}</td>
        <td>₹${l.entry.toFixed(2)}</td>
        <td><span class="outcome-badge ${outcome.toLowerCase()}">${outcome}</span></td>
        <td class="${(l.r_multiple ?? 0) >= 0 ? 'up' : 'down'}">${l.r_multiple != null ? l.r_multiple + 'R' : '—'}</td>
      </tr>
    `;
  }).join("") : `<tr><td colspan="6" class="loading-row">No signals logged yet.</td></tr>`;
}

document.getElementById("run-backtest-btn").addEventListener("click", async () => {
  const btn = document.getElementById("run-backtest-btn");
  const msg = document.getElementById("backtest-msg");
  btn.disabled = true;
  btn.textContent = "Running… (can take a minute or two)";
  msg.className = "form-msg";
  msg.textContent = "Fetching ~1 month of 5-minute bars for each Nifty 50 stock and replaying signal rules…";
  try {
    const res = await fetch(`${API}/performance/run-backtest`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbols: null }),
    });
    const data = await res.json();
    msg.className = "form-msg success";
    msg.textContent = `Backtest complete — ${data.totalSignalsLogged} signals logged across the universe.`;
    await loadPerformance();
  } catch (e) {
    msg.className = "form-msg error";
    msg.textContent = `Backtest failed: ${e.message}`;
  } finally {
    btn.disabled = false;
    btn.textContent = "▶ Run on Nifty 50";
  }
});

// ---------- Init ----------
loadWatchlist();       // immediate first paint
connectLiveFeed();     // then switch to push-based updates (~every 12s from server)
// safety-net poll in case the socket silently stalls without firing onclose
setInterval(() => {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) loadWatchlist();
}, 30000);
