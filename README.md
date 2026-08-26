# NSE Intraday Dashboard & Paper Trading Simulator

A local dashboard for tracking Nifty 50 stocks intraday, a rule-based signal
screener, and a **paper trading simulator** (no real money, no broker
connection) so you can practice a strategy before risking real capital.

## Read this first

**No app can reliably turn ₹1,000 into ₹5,000 in a day.** That's a 500%
daily return — if it were repeatable, ₹1,000 would become crores within a
month. This tool does not promise or predict profits. It gives you:

- Live-ish (delayed ~15 min, free data) prices and indicators for Nifty 50,
  pushed to your browser automatically every ~12 seconds over a WebSocket —
  no manual refresh needed
- Rule-based entry/exit signal suggestions (BUY/SELL/WAIT) for every stock,
  each with an entry price, a stop-loss, a target, and the plain-English
  reasons behind it — see `backend/signals.py`, nothing hidden
- A **Performance dashboard** that answers "how accurate was this, really?" —
  a backtest replays the exact same signal rules over ~1 month of historical
  5-minute bars, scores every signal WIN/LOSS against whether price hit the
  target before the stop-loss, and ranks stocks by realized win rate and
  average R-multiple. Live signals get tracked and scored the same way as
  they resolve. See "Performance" tab and `backend/backtest.py` /
  `backend/signal_tracker.py`.
- A screener that flags well-known technical patterns (gap-ups, RSI extremes,
  relative volume spikes, VWAP position) — these are transparent rules you
  can read in `backend/screener.py`, not a magic model
- A paper trading simulator to test how a strategy would have gone, risk-free

### How the entry/exit signal works

For each stock the engine checks four things: EMA9 vs EMA21 (short-term
trend), price vs VWAP (intraday fair value), RSI14 (momentum, avoiding
chasing overbought/oversold extremes), and relative volume (is the move
backed by real participation). A BUY or SELL only fires when at least two of
these agree in the same direction *and* volume confirms it — otherwise it
returns WAIT. Every BUY/SELL always comes with a stop-loss (based on ATR14,
bounded between 0.3%–1.5% of price) and a target set at a fixed 1.5:1
reward-to-risk. **This is a disclosed rule, not a forecast** — it will be
wrong plenty of times, which is exactly why the stop-loss is never optional.

### How the Performance dashboard works — and its honest limits

Click "Run Backtest" and the engine fetches ~1 month of 5-minute bars for
every Nifty 50 stock, then replays the *exact same* `evaluate_signal_core()`
function used live, bar by bar, day by day (indicators reset each session,
matching real intraday behavior). Every time the rules produce a fresh
BUY/SELL, it's logged, then resolved by walking forward through the rest of
that day's bars: target hit first → WIN, stop-loss hit first → LOSS, neither
hit by day's end → EOD_FLAT (excluded from win-rate, shown separately). Live
signals get logged and resolved the same way as real bars come in.

**Be skeptical of this number, not reassured by it:**
- No brokerage, STT, or slippage costs are modeled — real trading always
  does worse than a costless backtest.
- ~1 month of 5-minute bars is a small sample. A stock needs at least 5
  resolved signals before it's shown in "Top Performing Stocks" — even then,
  5-20 trades tells you very little about what happens over the next 100.
- On any single bar where a stop and target could both technically have been
  hit, the backtest conservatively assumes the stop hit first (real
  intrabar order is unknowable from OHLC data alone) — if anything this
  makes the backtest slightly pessimistic, not optimistic, which is the
  right side to err on.
- **Past accuracy — backtested or live — is not a promise of future
  accuracy.** Markets change regimes; a rule that worked last month can stop
  working with no warning. Use this as a sanity check on the logic, not as a
  green light to increase position size.

Use it to learn and to backtest your own judgment, not as a guarantee of any
outcome. Real intraday trading carries real risk of loss — SEBI's own studies
have found the large majority of individual intraday traders lose money over
time. Only ever risk money you can afford to lose, and consider starting with
paper trading only, for weeks, before using real capital.

## Requirements

- macOS with Python 3.10+ installed (check with `python3 --version`)
- Internet connection (data comes from Yahoo Finance via `yfinance`, free,
  no API key needed)

## Setup (one-time)

Open Terminal and run:

```bash
cd nse-trader/backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Running it

Every time you want to use the dashboard:

```bash
cd nse-trader/backend
source venv/bin/activate
uvicorn app:app --reload --port 8000
```

Then open your browser to:

```
http://127.0.0.1:8000
```

That's it — the backend also serves the frontend, so there's no separate
frontend server to run.

To stop it, go back to Terminal and press `Ctrl+C`.

## What's inside

```
nse-trader/
├── backend/
│   ├── app.py           # FastAPI app - all API routes
│   ├── data_fetch.py     # Pulls NSE quotes/history via yfinance
│   ├── indicators.py     # RSI, SMA, EMA, VWAP, relative volume
│   ├── screener.py        # Rule-based signal flags
│   ├── simulator.py       # Paper trading engine (SQLite-backed)
│   └── requirements.txt
└── frontend/
    ├── index.html
    ├── style.css
    └── app.js
```

Your paper trading data is stored locally in `backend/simulator.db`
(created automatically on first run). Delete this file any time to wipe
your paper trading history and start fresh at ₹1,000.

## Customizing the watchlist

By default the dashboard tracks all Nifty 50 stocks (`backend/data_fetch.py`,
`NIFTY50` list). Edit that list to track a different set of NSE symbols —
just use the plain NSE ticker without any suffix (e.g. `RELIANCE`, not
`RELIANCE.NS`; the `.NS` suffix is added automatically for you).

## Known limitations (being upfront)

- **Data is delayed**, typically ~15 minutes, and intraday 1-minute history
  only goes back a few days (a `yfinance`/Yahoo limitation). Fine for
  learning and paper trading; not fine for real-time order execution.
- **Market-hours only**: intraday data will look flat/empty outside NSE
  trading hours (9:15 AM–3:30 PM IST, Mon–Fri) or on market holidays.
- **No real broker connection.** If you later want real order execution,
  you'd integrate a broker API (Zerodha Kite Connect, Upstox, Angel One
  SmartAPI) — each requires its own paid/verified API key and comes with
  real financial risk. That's a deliberate line this tool doesn't cross.
- Screener flags are simple, inspectable rules — tune thresholds in
  `screener.py` to match your own strategy as you learn what works for you.
