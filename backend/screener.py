"""
Screener: rule-based flags for common intraday setups.

These are transparent, well-known technical patterns - not a predictive
model, and not a promise of profit. They just surface stocks worth a
closer look based on rules you can see and change yourself.
"""

from data_fetch import get_universe, get_quote, get_intraday
from indicators import compute_indicator_bundle


def evaluate_symbol(symbol: str) -> dict | None:
    quote = get_quote(symbol)
    if quote.get("error"):
        return None

    intraday = get_intraday(symbol)
    ind = compute_indicator_bundle(intraday, quote)

    flags = []
    score = 0

    # Gap up / down vs previous close
    if quote["dayOpen"] and quote["prevClose"]:
        gap_pct = ((quote["dayOpen"] - quote["prevClose"]) / quote["prevClose"]) * 100
        if gap_pct >= 1.0:
            flags.append("Gap-up")
            score += 1
        elif gap_pct <= -1.0:
            flags.append("Gap-down")
            score += 1

    # Breakout above / breakdown below day's earlier range (proxy using VWAP + day high/low)
    if quote["ltp"] and quote["dayHigh"] and quote["ltp"] >= quote["dayHigh"] * 0.999:
        flags.append("Near day high")
        score += 1
    if quote["ltp"] and quote["dayLow"] and quote["ltp"] <= quote["dayLow"] * 1.001:
        flags.append("Near day low")
        score += 1

    # RSI momentum
    if ind["rsi14"] is not None:
        if ind["rsi14"] >= 65:
            flags.append("RSI overbought")
            score += 1
        elif ind["rsi14"] <= 35:
            flags.append("RSI oversold")
            score += 1

    # Relative volume
    if ind["rvol"] is not None and ind["rvol"] >= 1.5:
        flags.append("High RVOL")
        score += 1

    # Price vs VWAP
    if ind["vwap"] and quote["ltp"]:
        if quote["ltp"] > ind["vwap"]:
            flags.append("Above VWAP")
        else:
            flags.append("Below VWAP")

    if not flags:
        return None

    return {
        "symbol": symbol,
        "ltp": quote["ltp"],
        "changePct": quote["changePct"],
        "flags": flags,
        "score": score,
        "rsi14": ind["rsi14"],
        "rvol": ind["rvol"],
    }


def run_screener(symbols: list[str] | None = None) -> list[dict]:
    symbols = symbols or get_universe()
    results = []
    for sym in symbols:
        try:
            res = evaluate_symbol(sym)
            if res:
                results.append(res)
        except Exception:
            continue
    results.sort(key=lambda r: r["score"], reverse=True)
    return results
