# NSE Intraday Dashboard, Paper Simulator & Live Trading

A local dashboard for tracking Nifty 50 stocks intraday, a rule-based signal
screener, a track record of how those signals have actually performed, an
adaptive weighting system that learns from that track record, a holding-style
(intraday vs positional) classifier, a paper trading simulator, and — if you
choose to connect it — human-approved real order placement via Zerodha.

## Read this first

**No app can reliably turn a small amount of capital into a large daily
return.** A 500% daily return target, for example, is not something any
legitimate trading strategy can deliver — compounded, it would turn ₹1,000
into crores within weeks. This tool does not promise or predict profits.

It gives you:
- Live-ish (delayed ~15 min, free data) prices and indicators for Nifty 50,
  pushed to your browser automatically over a WebSocket
- Rule-based entry/exit signal suggestions (BUY/SELL/WAIT), each with an
  entry, stop-loss, target, and the plain-English reasons behind it
- An **adaptive weighting system** (see "How the learning system works"
  below) that nudges which rule components get trusted more, based on your
  own accumulated track record — transparent and auditable, not a black box
- A **holding-style classifier** suggesting whether a stock currently looks
  better suited to an intraday trade or a positional/swing hold
- A **Performance dashboard** with a real backtested track record of signal
  accuracy
- A paper trading simulator to test strategies risk-free
- **Live Trading** (optional, off by default) — connects to Zerodha Kite
  Connect for human-approved real order placement, with a per-trade capital
  cap and a daily-loss circuit breaker

Use this to learn and to test your own judgment, not as a guarantee of any
outcome. Real trading carries real risk of loss — SEBI's own studies have
found the large majority of individual intraday traders lose money over
time. Only ever risk money you can afford to lose.

## Requirements

- macOS with Python 3.10+ installed (check with `python3 --version`)
- Internet connection (free data via `yfinance`, no API key needed for the
  core dashboard; Zerodha Kite Connect only needed if you use Live Trading)

## Setup (one-time)

```bash
cd nse-trader/backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Running it

```bash
cd nse-trader/backend
source venv/bin/activate
uvicorn app:app --port 8000
```

Then open `http://127.0.0.1:8000`. The backend also serves the frontend, so
there's no separate frontend server. Stop with `Ctrl+C`.

(If your Python setup uses `pyenv` and plain `uvicorn` misbehaves or can't
find installed packages, run `venv/bin/python -m uvicorn app:app --port 8000`
instead — this bypasses any stale shell PATH caching.)

## How the entry/exit signal works

For each stock the engine checks three directional components — EMA9 vs
EMA21 (short-term trend), price vs VWAP (intraday fair value), and RSI14
(momentum band) — plus a volume-confirmation gate. A BUY or SELL only fires
when the weighted combination of directional components crosses a threshold
*and* volume confirms it; otherwise it returns WAIT. Every BUY/SELL comes
with a stop-loss (ATR-based, bounded 0.3%–1.5% of price) and a target at a
fixed 1.5:1 reward-to-risk. **This is a disclosed rule, not a forecast** — it
will be wrong plenty of times, which is why the stop-loss is never optional.

## How the learning system works — and its honest limits

Every signal that gets resolved (WIN/LOSS, from backtests or live trading)
records which of the three directional components confirmed the direction
taken. `learning.py` reads that accumulated history and asks, per component:
*"when this one confirmed, how often did the trade actually win, compared to
the overall win rate?"* A component that shows up more on winners gets a
slightly higher weight (up to 1.5x); one that doesn't help gets pulled down
(to as low as 0.5x). Those weights then feed back into the signal engine.

**What this is not:** a neural network, an LLM, or anything with hidden
internal state. It's a transparent statistical nudge you can fully audit —
open `backend/learned_weights.json` any time to see exactly what it learned
and from how much data. The Performance tab shows the same numbers.

**Guardrails against overfitting a small, noisy history:**
- Nothing updates until there are at least 30 total resolved signals.
- An individual component needs at least 10 confirming instances of its own
  before its weight moves at all.
- Weights are clipped to [0.5, 1.5] — no single retrain can swing behavior
  drastically off a handful of results.
- Retraining only happens when you explicitly trigger it (the "Retrain from
  Track Record" button) or automatically at the end of a backtest run —
  never silently mid-session.

Treat "the system is learning" as exactly what it is: a small, disclosed
statistical adjustment based on your own limited history — not evidence that
accuracy is trending toward reliable. Markets change regimes; a component
that helped last month can stop helping with no warning.

## How the holding-style suggestion works

A separate question from the intraday signal, answered with different data
on purpose: a stock can have a clean intraday setup today while still being
generally too choppy on its daily chart to want to hold overnight, or vice
versa. `holding_period.py` looks at ~6 months of daily bars and checks:

1. **Trend strength** — how far price sits from its 50-day average.
2. **Trend consistency** — what fraction of the last 20 days moved the same
   direction (choppy vs. one-directional).
3. **Daily volatility** — standard deviation of daily returns.

A stock with a real trend, consistent recent direction, and moderate daily
volatility gets suggested as "Positional" (more holdable); a stock hugging
its average, moving choppily, with high daily volatility gets suggested as
"Intraday" (better for quick in-and-out trades). This describes recent
behavior — it does not predict what the stock does next.

## How the Performance dashboard works — and its honest limits

Click "Run Backtest" and the engine fetches ~2 months of 5-minute bars for
every Nifty 50 stock, then replays the exact `evaluate_signal_core()`
function used live, bar by bar, day by day. Every fresh BUY/SELL gets logged
and resolved by walking forward through the rest of that day's bars: target
hit first → WIN, stop-loss hit first → LOSS, neither by day's end →
EOD_FLAT (excluded from win-rate). Live signals are logged and resolved the
same way as real bars come in, feeding the same learning system.

**Be skeptical of this number, not reassured by it:**
- No brokerage, STT, or slippage costs are modeled — real trading always
  does worse than a costless backtest.
- ~2 months of 5-minute bars is still a fairly small sample. A stock needs
  at least 5 resolved signals before it's shown in "Top Performing Stocks."
- On any bar where a stop and target could both technically have been hit,
  the backtest conservatively assumes the stop hit first.
- **Past accuracy — backtested, live, or learned-weight-adjusted — is not a
  promise of future accuracy.**

## Connecting real trading (Zerodha Kite Connect)

**Skip this entirely if you only want signals/backtesting/paper trading —
everything above works with no broker at all.** This section is only for
the "Live Trading" tab, which places real orders with real money.

1. Go to [developers.kite.trade](https://developers.kite.trade) and sign up
   (requires an existing Zerodha trading account).
2. Create a new app on the **free "Personal" plan** — it covers order
   placement, positions, and margins with no monthly fee. You do not need
   the paid ₹500/month plan, since technical signals still come from the
   free `yfinance` feed already built into this app.
3. Set the app's **Redirect URL** to exactly:
   `http://127.0.0.1:8000/api/broker/callback`
4. Copy the **API key** and **API secret**.
5. In the "Live Trading" tab, paste both in and click "Save & Get Login
   Link." They're saved only to a local file, `backend/kite_config.json` —
   never sent anywhere except Zerodha's own login flow.
6. Click the login link, log in to Zerodha, then come back and click
   "Refresh Connection Status."
7. **Repeat steps 5-6 once every trading day** — Zerodha invalidates Kite
   Connect access tokens daily by design; this isn't a bug here.

### How live trading actually works

- A BUY/SELL signal firing live does **not** place an order — it only adds a
  row to "Pending Approvals."
- You review each pending row and click **Approve** (with a confirmation
  dialog showing the exact amount) before anything reaches Zerodha.
- Quantity is auto-sized from your **Max Capital / Trade** setting (default
  ₹1,000) divided by the entry price.
- A **Daily Loss Limit** (default ₹300) is checked against your real broker
  P&L. If crossed, new approvals are blocked until you click "Resume
  Anyway" — a circuit breaker, not a suggestion.
- **"Square Off All"** immediately places MARKET orders to flatten every
  open real position.
- Orders use Zerodha's **MIS (intraday)** product type — Zerodha's own
  systems will also auto-square-off anything you don't close yourself,
  typically ~15-20 minutes before market close.

## What's inside

```
nse-trader/
├── backend/
│   ├── app.py             # FastAPI app - all API routes
│   ├── data_fetch.py       # Pulls NSE quotes/history via yfinance
│   ├── indicators.py       # RSI, SMA, EMA, VWAP, ATR, relative volume
│   ├── signals.py          # Rule-based BUY/SELL/WAIT engine (learned-weight aware)
│   ├── learning.py         # Adaptive rule-weighting from the track record
│   ├── holding_period.py   # Intraday-vs-positional classifier
│   ├── screener.py         # Rule-based signal flags
│   ├── backtest.py         # Replays signals over historical bars
│   ├── signal_tracker.py   # Signal accuracy track record (SQLite)
│   ├── simulator.py        # Paper trading engine (SQLite-backed)
│   ├── broker_kite.py      # Zerodha Kite Connect wrapper (order placement only)
│   ├── live_trading.py     # Pending-approval queue + risk rails (SQLite)
│   └── requirements.txt
└── frontend/
    ├── index.html
    ├── style.css
    └── app.js
```

Local data files (all created automatically, all safe to delete to reset):
`simulator.db`, `signal_log.db`, `live_trading.db`, `kite_config.json`,
`learned_weights.json` — deleting the last one resets adaptive weights back
to defaults (1.0 each).

## Customizing the watchlist

Edit `NIFTY50` in `backend/data_fetch.py` to track a different set of NSE
symbols (plain ticker, no `.NS` suffix — that's added automatically).

## Known limitations (being upfront)

- **Signal-generation data is delayed** ~15 minutes (a `yfinance`/Yahoo
  limitation). Only actual order execution uses Zerodha directly.
- **Market-hours only**: intraday data looks flat/empty outside NSE trading
  hours (9:15 AM–3:30 PM IST, Mon–Fri) or on market holidays.
- **Kite sessions expire daily** — re-run the login flow every trading day.
- **The adaptive learning system can only ever be as good as its inputs.**
  A short, noisy backtest window can produce weights that don't generalize.
  Guardrails limit how much damage this can do, but don't eliminate the risk.
- **This is real money once connected.** The risk rails reduce risk, they
  don't eliminate it. A network hiccup, a Zerodha outage, or being away from
  the screen when a position needs attention are real possibilities you're
  responsible for, not this app.
- Screener flags and signal rules are simple, inspectable logic — tune
  thresholds in `screener.py` / `signals.py` as you learn what works for you.
