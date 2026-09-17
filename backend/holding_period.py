"""
Suggests whether a stock currently looks better suited to an intraday trade
or to a positional/swing hold of several days-to-weeks. Transparent rules
using daily (not intraday) data - a genuinely different question from the
intraday BUY/SELL/WAIT signal, and answered with different data on purpose:
a stock can have a clean intraday setup today while also being generally
too choppy on a daily chart to want to hold overnight, or vice versa.

Rules used (each in plain English, nothing hidden):
1. Trend strength - how far price is from its 50-day average. A stock
   sitting far from its own average has a real trend that could keep paying
   out if held; a stock hugging its average has no trend to ride.
2. Trend consistency - what fraction of the last 20 trading days moved in
   the same direction. Choppy/mean-reverting stocks are harder to hold
   through and more suited to quick in-and-out trades; consistently
   directional stocks are easier to hold.
3. Daily volatility - the standard deviation of daily returns. High daily
   volatility means bigger overnight swings if held positionally (more risk
   per day held); lower volatility is calmer to sit through.

This is not investment advice and does not predict what the stock will do
next - it describes what its recent daily behavior has looked like.
"""

from data_fetch import get_daily_history

TREND_STRENGTH_THRESHOLD_PCT = 5.0
CONSISTENCY_THRESHOLD = 0.4
VOLATILITY_THRESHOLD_PCT = 2.0
MIN_DAYS_REQUIRED = 55


def classify_holding_style(symbol: str) -> dict:
    daily = get_daily_history(symbol, period="6mo")
    if daily.empty or len(daily) < MIN_DAYS_REQUIRED:
        return {"symbol": symbol, "suggestion": "INSUFFICIENT_DATA", "reasons": []}

    close = daily["Close"]
    ltp = float(close.iloc[-1])
    sma50 = float(close.rolling(50).mean().iloc[-1])
    daily_returns = close.pct_change().dropna()
    daily_volatility_pct = float(daily_returns.std() * 100)

    trend_strength_pct = ((ltp - sma50) / sma50) * 100 if sma50 else 0.0

    recent = daily_returns.tail(20)
    up_days = int((recent > 0).sum())
    consistency = abs(up_days - len(recent) / 2) / (len(recent) / 2) if len(recent) else 0.0

    reasons = []
    score_positional = 0
    score_intraday = 0

    if abs(trend_strength_pct) >= TREND_STRENGTH_THRESHOLD_PCT:
        score_positional += 1
        direction = "above" if trend_strength_pct > 0 else "below"
        reasons.append(f"Price is {abs(round(trend_strength_pct, 1))}% {direction} its 50-day average — a real trend that could keep paying out if held")
    else:
        score_intraday += 1
        reasons.append("Price is hovering close to its 50-day average — no strong trend to hold through")

    if consistency >= CONSISTENCY_THRESHOLD:
        score_positional += 1
        reasons.append(f"{up_days} of the last 20 days closed up — recent moves have been fairly one-directional")
    else:
        score_intraday += 1
        reasons.append(f"{up_days} of the last 20 days closed up — recent moves have been choppy, not trending")

    if daily_volatility_pct >= VOLATILITY_THRESHOLD_PCT:
        score_intraday += 1
        reasons.append(f"Daily volatility is high (~{round(daily_volatility_pct, 1)}%/day) — bigger swings to sit through if held overnight")
    else:
        score_positional += 1
        reasons.append(f"Daily volatility is moderate (~{round(daily_volatility_pct, 1)}%/day) — calmer to hold without violent overnight moves")

    if score_positional > score_intraday:
        suggestion = "POSITIONAL"
    elif score_intraday > score_positional:
        suggestion = "INTRADAY"
    else:
        suggestion = "EITHER"

    return {
        "symbol": symbol,
        "suggestion": suggestion,
        "reasons": reasons,
        "trendStrengthPct": round(trend_strength_pct, 2),
        "dailyVolatilityPct": round(daily_volatility_pct, 2),
        "recentUpDays": up_days,
    }
