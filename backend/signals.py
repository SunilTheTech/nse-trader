"""
Entry/exit signal engine for intraday setups.

IMPORTANT - what this is and isn't:
- This is a transparent, rule-based technical signal (EMA trend + VWAP filter
  + RSI band + volume confirmation), not a predictive model and not a
  guarantee. Markets can and do move against every rule-based system.
- The relative weight given to each of the three directional components
  (trend / VWAP position / RSI band) is loaded from learning.py, which
  derives it from your own accumulated track record. See learning.py's
  docstring for exactly how, and its guardrails against overfitting a small
  sample. Until enough history exists, weights default to 1.0 each -
  identical to the original fixed rule.
- Every suggested entry always comes with a stop-loss. If you can't accept
  the loss at the stop-loss level, the position is too large - reduce size,
  don't skip the stop.
- Reward:risk ratio is fixed and disclosed (default 1.5:1) so you can judge
  whether the trade is worth taking before you place it.
"""

from data_fetch import get_quote, get_intraday
from indicators import compute_indicator_bundle
import learning

REWARD_RISK_RATIO = 1.5
MIN_STOP_PCT = 0.003   # never risk less than 0.3% (accounts for noise/slippage)
MAX_STOP_PCT = 0.015   # never risk more than 1.5% on a single suggested trade
SCORE_THRESHOLD = 2.0  # same bar as the original "at least 2 of 3 agree" rule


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
    -computed indicator values and returns a signal dict, including which
    components "confirmed" the direction taken (the `features` field), used
    both to log the signal for accuracy tracking and to let learning.py
    later evaluate which components are actually pulling their weight.
    """
    if ema9 is None or ema21 is None or rsi14 is None or vwap is None:
        return {"signal": "INSUFFICIENT_DATA", "ltp": ltp, "reasons": [], "features": {}}

    weights = learning.load_weights()
    reasons = []
    directions = {}  # +1 bullish, -1 bearish, 0 neutral, per component
    bullish_score = 0.0
    bearish_score = 0.0

    if ema9 > ema21:
        bullish_score += weights["ema_trend"]
        directions["ema_trend"] = 1
        reasons.append("EMA9 above EMA21 (short-term uptrend)")
    elif ema9 < ema21:
        bearish_score += weights["ema_trend"]
        directions["ema_trend"] = -1
        reasons.append("EMA9 below EMA21 (short-term downtrend)")
    else:
        directions["ema_trend"] = 0

    if ltp > vwap:
        bullish_score += weights["vwap_position"]
        directions["vwap_position"] = 1
        reasons.append("Price above VWAP")
    elif ltp < vwap:
        bearish_score += weights["vwap_position"]
        directions["vwap_position"] = -1
        reasons.append("Price below VWAP")
    else:
        directions["vwap_position"] = 0

    if 45 <= rsi14 <= 70:
        bullish_score += weights["rsi_band"]
        directions["rsi_band"] = 1
        reasons.append(f"RSI {rsi14} in bullish momentum band")
    elif 30 <= rsi14 <= 55:
        bearish_score += weights["rsi_band"]
        directions["rsi_band"] = -1
        reasons.append(f"RSI {rsi14} in bearish momentum band")
    elif rsi14 > 70:
        directions["rsi_band"] = 0
        reasons.append(f"RSI {rsi14} overbought — late to chase a long")
    elif rsi14 < 30:
        directions["rsi_band"] = 0
        reasons.append(f"RSI {rsi14} oversold — late to chase a short")
    else:
        directions["rsi_band"] = 0

    rvol = rvol or 0
    volume_confirmed = rvol >= 1.1
    if volume_confirmed:
        reasons.append(f"Volume confirms move (RVOL {round(rvol, 2)}x average)")
    else:
        reasons.append(f"Volume is light (RVOL {round(rvol, 2)}x average) — weaker conviction")

    stop_dist = _stop_distance(ltp, atr14)

    def _confirming_features(target_dir: int) -> dict:
        return {k: int(v == target_dir) for k, v in directions.items()}

    if bullish_score >= SCORE_THRESHOLD and bearish_score == 0 and volume_confirmed:
        entry = ltp
        stop_loss = round(entry - stop_dist, 2)
        target = round(entry + stop_dist * REWARD_RISK_RATIO, 2)
        return {
            "signal": "BUY", "ltp": ltp,
            "entry": entry, "stopLoss": stop_loss, "target": target,
            "riskPerShare": round(stop_dist, 2),
            "rewardRiskRatio": REWARD_RISK_RATIO,
            "reasons": reasons,
            "features": _confirming_features(1),
            "weightsUsed": weights,
        }
    elif bearish_score >= SCORE_THRESHOLD and bullish_score == 0 and volume_confirmed:
        entry = ltp
        stop_loss = round(entry + stop_dist, 2)
        target = round(entry - stop_dist * REWARD_RISK_RATIO, 2)
        return {
            "signal": "SELL", "ltp": ltp,
            "entry": entry, "stopLoss": stop_loss, "target": target,
            "riskPerShare": round(stop_dist, 2),
            "rewardRiskRatio": REWARD_RISK_RATIO,
            "reasons": reasons,
            "features": _confirming_features(-1),
            "weightsUsed": weights,
            "note": "SELL here means a short-sell / exit-existing-long setup. Confirm your broker/segment allows intraday short-selling before acting.",
        }
    else:
        return {
            "signal": "WAIT", "ltp": ltp,
            "reasons": reasons,
            "features": {},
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
