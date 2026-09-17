"""
Backtest engine - replays the exact same signal engine used live
(signals.evaluate_signal_core) bar-by-bar over recent historical intraday
data, and records whether each signal would have hit its target before its
stop-loss. This is what "how accurate was the prediction" is built on, and
also what feeds learning.py's adaptive weighting - every logged signal
carries which rule components confirmed it.

Disclosed limitations (surfaced in the UI, not just here):
- No slippage, brokerage, STT, or other trading costs are modeled - real
  results will run worse than this.
- Uses 5-minute bars over roughly the trailing 2 months (60 days - yfinance's
  documented ceiling for free intraday data at this granularity). That's
  still a genuinely small sample - treat any single stock's numbers as
  anecdotal, not statistically meaningful, until it clears
  signal_tracker.MIN_SAMPLE_FOR_RANKING.
- Relative volume is approximated from the trailing 5 trading days' total
  volume, matching the live tool's own definition exactly, so backtested
  accuracy reflects the same rule that runs live rather than a nicer one.
- On a bar where both the stop-loss and target were within that single bar's
  high-low range, we conservatively assume the stop was hit first.
"""

import pandas as pd
import yfinance as yf

from data_fetch import get_universe, to_ticker
from indicators import rsi, ema, vwap as vwap_fn, atr as atr_fn
from signals import evaluate_signal_core
import signal_tracker
import learning

BACKTEST_INTERVAL = "5m"
BACKTEST_PERIOD = "60d"   # yfinance's documented ceiling for 5-minute bars is ~2 months
WARMUP_BARS = 21           # EMA21 needs this many bars before it's meaningful


def _fetch_intraday_history(symbol: str) -> pd.DataFrame:
    try:
        t = yf.Ticker(to_ticker(symbol))
        return t.history(period=BACKTEST_PERIOD, interval=BACKTEST_INTERVAL)
    except Exception:
        return pd.DataFrame()


def _day_groups(df: pd.DataFrame):
    if df.empty:
        return []
    dates = sorted(df.index.normalize().unique())
    return [(d, df[df.index.normalize() == d]) for d in dates]


def run_backtest_for_symbol(symbol: str) -> int:
    """Runs the backtest for one symbol, logs signals + outcomes. Returns count logged."""
    df = _fetch_intraday_history(symbol)
    day_groups = _day_groups(df)
    if len(day_groups) < 2:
        return 0

    daily_totals = {d: g["Volume"].sum() for d, g in day_groups}
    logged = 0

    for day_idx, (day, day_df) in enumerate(day_groups):
        prior_totals = [daily_totals[day_groups[i][0]] for i in range(day_idx)]
        avg_volume = (sum(prior_totals[-5:]) / len(prior_totals[-5:])) if prior_totals else daily_totals[day]

        if len(day_df) < WARMUP_BARS + 2:
            continue

        last_signal_state = None

        for i in range(WARMUP_BARS, len(day_df)):
            sl = day_df.iloc[: i + 1]
            close = sl["Close"]
            ltp = float(close.iloc[-1])

            ema9_v = ema(close, 9)
            ema21_v = ema(close, 21)
            rsi14_v = rsi(close, 14)
            vwap_v = vwap_fn(sl)
            atr14_v = atr_fn(sl, 14)
            volume_so_far = float(sl["Volume"].sum())
            rvol_v = (volume_so_far / avg_volume) if avg_volume else None

            result = evaluate_signal_core(ltp, ema9_v, ema21_v, rsi14_v, vwap_v, rvol_v, atr14_v)
            sig = result["signal"]

            if sig in ("BUY", "SELL") and sig != last_signal_state:
                entry, stop_loss, target = result["entry"], result["stopLoss"], result["target"]
                future = day_df.iloc[i + 1:]
                outcome = None

                for _, bar in future.iterrows():
                    hi, lo = float(bar["High"]), float(bar["Low"])
                    if sig == "BUY":
                        stop_hit = lo <= stop_loss
                        target_hit = hi >= target
                    else:
                        stop_hit = hi >= stop_loss
                        target_hit = lo <= target
                    if stop_hit:               # conservative: stop wins any same-bar tie
                        outcome = ("LOSS", stop_loss, -1.0)
                        break
                    if target_hit:
                        outcome = ("WIN", target, result["rewardRiskRatio"])
                        break

                if outcome is None:
                    eod_price = float(day_df["Close"].iloc[-1])
                    risk = (entry - stop_loss) if sig == "BUY" else (stop_loss - entry)
                    move = (eod_price - entry) if sig == "BUY" else (entry - eod_price)
                    r = round(move / risk, 2) if risk else 0.0
                    outcome = ("EOD_FLAT", eod_price, r)

                fired_at = sl.index[-1].timestamp()
                sig_id = signal_tracker.log_signal(
                    symbol, sig, entry, stop_loss, target,
                    result["rewardRiskRatio"], "backtest", fired_at,
                    features=result.get("features"),
                )
                signal_tracker.resolve_signal(sig_id, outcome[0], outcome[1], outcome[2])
                logged += 1

            last_signal_state = sig

    return logged


def run_backtest(symbols: list[str] | None = None) -> dict:
    symbols = symbols or get_universe()
    signal_tracker.clear_backtest_data()
    total_logged = 0
    per_symbol = {}
    for sym in symbols:
        try:
            n = run_backtest_for_symbol(sym)
            per_symbol[sym] = n
            total_logged += n
        except Exception as e:
            per_symbol[sym] = f"error: {type(e).__name__}"

    # Refresh the learned weights against the freshly-rebuilt track record.
    # Safe even with a tiny/zero sample - recompute_weights() no-ops until
    # its own minimum sample size is met.
    learning_result = learning.recompute_weights()

    return {
        "totalSignalsLogged": total_logged,
        "perSymbol": per_symbol,
        "learningUpdate": learning_result,
    }
