"""
Entry/exit signal engine for intraday setups.

IMPORTANT — what this is and isn't:
- This is a transparent, rule-based technical signal (EMA trend + VWAP filter
  + RSI band + volume confirmation), not a predictive model and not a
  guarantee. Markets can and do move against every rule-based system.
- Every suggested entry always comes with a stop-loss. If you can't accept
  the loss at the stop-loss level, the position is too large - reduce size,
  don't skip the stop.
- Reward:risk ratio is fixed and disclosed (default 1.5:1) so you can judge
  whether the trade is worth taking before you place it.
"""

from data_fetch import get_quote, get_intraday
from indicators import compute_indicator_bundle

REWARD_RISK_RATIO = 1.5
MIN_STOP_PCT = 0.003   # never risk less than 0.3% (accounts for noise/slippage)
MAX_STOP_PCT = 0.015   # never risk more than 1.5% on a single suggested trade


def _stop_distance(entry: float, atr14: float | None) -> float:
    """Stop distance in rupees, based on ATR but bounded to a sane % band."""
    if atr14 and atr14 > 0:
        dist = atr14
    else:
        dist = entry * 0.008  # fallback: 0.8% if ATR unavailable
    min_dist = entry * MIN_STOP_PCT
    max_dist = entry * MAX_STOP_PCT
    return max(min_dist, min(dist, max_dist))


def evaluate_signal_core(ltp: float, ema9, ema21, rsi14, vwap, rvol, atr14) -> dict:
    """
    Pure decision logic - no network calls, no symbol lookup. Takes already
    -computed indicator values and returns a signal dict. Used by both the
    live evaluate_signal() below and the backtest engine, so the exact same
    rules are what get tracked for accuracy - no drift between "what we show
    live" and "what we backtested".
    """
    if ema9 is None or ema21 is None or rsi14 is None or vwap is None:
        return {"signal": "INSUFFICIENT_DATA", "ltp": ltp, "reasons": []}

    reasons = []
    bullish = 0
    bearish = 0

    if ema9 > ema21:
        bullish += 1
        reasons.append("EMA9 above EMA21 (short-term uptrend)")
    elif ema9 < ema21:
        bearish += 1
        reasons.append("EMA9 below EMA21 (short-term downtrend)")

    if ltp > vwap:
        bullish += 1
        reasons.append("Price above VWAP")
    elif ltp < vwap:
        bearish += 1
        reasons.append("Price below VWAP")

    if 45 <= rsi14 <= 70:
        bullish += 1
        reasons.append(f"RSI {rsi14} in bullish momentum band")
    elif 30 <= rsi14 <= 55:
        bearish += 1
        reasons.append(f"RSI {rsi14} in bearish momentum band")
    elif rsi14 > 70:
        reasons.append(f"RSI {rsi14} overbought — late to chase a long")
    elif rsi14 < 30:
        reasons.append(f"RSI {rsi14} oversold — late to chase a short")

    rvol = rvol or 0
    volume_confirmed = rvol >= 1.1
    if volume_confirmed:
        reasons.append(f"Volume confirms move (RVOL {round(rvol, 2)}x average)")
    else:
        reasons.append(f"Volume is light (RVOL {round(rvol, 2)}x average) — weaker conviction")

    stop_dist = _stop_distance(ltp, atr14)

    if bullish >= 2 and bearish == 0 and volume_confirmed:
        entry = ltp
        stop_loss = round(entry - stop_dist, 2)
        target = round(entry + stop_dist * REWARD_RISK_RATIO, 2)
        return {
            "signal": "BUY", "ltp": ltp,
            "entry": entry, "stopLoss": stop_loss, "target": target,
            "riskPerShare": round(stop_dist, 2),
            "rewardRiskRatio": REWARD_RISK_RATIO,
            "reasons": reasons,
        }
    elif bearish >= 2 and bullish == 0 and volume_confirmed:
        entry = ltp
        stop_loss = round(entry + stop_dist, 2)
        target = round(entry - stop_dist * REWARD_RISK_RATIO, 2)
        return {
            "signal": "SELL", "ltp": ltp,
            "entry": entry, "stopLoss": stop_loss, "target": target,
            "riskPerShare": round(stop_dist, 2),
            "rewardRiskRatio": REWARD_RISK_RATIO,
            "reasons": reasons,
            "note": "SELL here means a short-sell / exit-existing-long setup. Confirm your broker/segment allows intraday short-selling before acting.",
        }
    else:
        return {
            "signal": "WAIT", "ltp": ltp,
            "reasons": reasons,
            "note": "Signals disagree or volume doesn't confirm - no clean setup right now.",
        }


def evaluate_signal(symbol: str) -> dict:
    quote = get_quote(symbol)
    if quote.get("error") or not quote.get("ltp"):
        return {"symbol": symbol, "signal": "NO_DATA", "reason": "No live data available"}

    intraday = get_intraday(symbol)
    ind = compute_indicator_bundle(intraday, quote)
    ltp = quote["ltp"]

    result = evaluate_signal_core(
        ltp, ind.get("ema9"), ind.get("ema21"), ind.get("rsi14"),
        ind.get("vwap"), ind.get("rvol"), ind.get("atr14"),
    )
    if result["signal"] == "INSUFFICIENT_DATA":
        result["reason"] = "Not enough intraday bars yet to compute indicators (early in session)."
    return {"symbol": symbol, **result}


def evaluate_many(symbols: list[str]) -> list[dict]:
    return [evaluate_signal(s) for s in symbols]
