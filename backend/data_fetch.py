"""
Data fetching layer for NSE stocks using yfinance.

Notes / honest limitations:
- yfinance gives free delayed data (typically 15 min behind live NSE feed).
  This is fine for learning/screening/paper trading, NOT for real-time execution.
- 1-minute intraday history is only available for the last ~7 days from yfinance.
- For real intraday execution speed you'd eventually want a broker API
  (Zerodha Kite Connect, Upstox, Angel One SmartAPI) which needs paid/verified
  API keys - out of scope for this local tool, but the code is structured so
  you could swap the fetch layer later without touching the rest of the app.
"""

import yfinance as yf
import pandas as pd
from functools import lru_cache
import time

# Default universe: Nifty 50 (NSE symbols, yfinance needs the .NS suffix)
NIFTY50 = [
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "HINDUNILVR",
    "ITC", "SBIN", "BHARTIARTL", "BAJFINANCE", "KOTAKBANK", "LT",
    "AXISBANK", "ASIANPAINT", "MARUTI", "SUNPHARMA", "TITAN", "ULTRACEMCO",
    "NESTLEIND", "WIPRO", "ADANIENT", "ADANIPORTS", "BAJAJFINSV", "NTPC",
    "POWERGRID", "M&M", "TATAMOTORS", "TATASTEEL", "JSWSTEEL", "HCLTECH",
    "ONGC", "COALINDIA", "INDUSINDBK", "GRASIM", "TECHM", "DRREDDY",
    "CIPLA", "BRITANNIA", "EICHERMOT", "APOLLOHOSP", "DIVISLAB", "HEROMOTOCO",
    "BPCL", "SBILIFE", "HDFCLIFE", "BAJAJ-AUTO", "SHRIRAMFIN", "TATACONSUM",
    "LTIM", "UPL",
]

_cache = {}
_CACHE_TTL = 25  # seconds - avoid hammering yfinance on every UI refresh


def _cached(key, fn, ttl=_CACHE_TTL):
    now = time.time()
    if key in _cache:
        ts, val = _cache[key]
        if now - ts < ttl:
            return val
    val = fn()
    _cache[key] = (now, val)
    return val


def to_ticker(symbol: str) -> str:
    return f"{symbol}.NS"


def get_universe():
    return NIFTY50


def get_intraday(symbol: str) -> pd.DataFrame:
    """Today's 1-minute bars (best-effort; falls back to 5-day/5m if market closed)."""
    def _fetch():
        try:
            t = yf.Ticker(to_ticker(symbol))
            df = t.history(period="1d", interval="1m")
            if df.empty:
                df = t.history(period="5d", interval="5m")
            return df
        except Exception:
            # yfinance occasionally raises instead of returning an empty frame
            # (e.g. a transient Yahoo auth/network hiccup) - never let that
            # crash an API request; treat it the same as "no data yet".
            return pd.DataFrame()

    return _cached(f"intraday:{symbol}", _fetch)


def get_daily_history(symbol: str, period="3mo") -> pd.DataFrame:
    def _fetch():
        try:
            t = yf.Ticker(to_ticker(symbol))
            return t.history(period=period, interval="1d")
        except Exception:
            return pd.DataFrame()

    return _cached(f"daily:{symbol}:{period}", _fetch)


def get_quote(symbol: str) -> dict:
    """Return a snapshot: last price, prev close, day open, day high/low, volume."""
    intraday = get_intraday(symbol)
    daily = get_daily_history(symbol, period="10d")

    if intraday.empty or daily.empty or len(daily) < 2:
        return {
            "symbol": symbol, "ltp": None, "prevClose": None, "changePct": None,
            "dayOpen": None, "dayHigh": None, "dayLow": None, "volume": None,
            "avgVolume": None, "error": "no_data",
        }

    ltp = float(intraday["Close"].iloc[-1])
    prev_close = float(daily["Close"].iloc[-2])
    day_open = float(intraday["Open"].iloc[0])
    day_high = float(intraday["High"].max())
    day_low = float(intraday["Low"].min())
    volume_so_far = float(intraday["Volume"].sum())
    avg_volume = float(daily["Volume"].iloc[:-1].tail(5).mean())
    change_pct = ((ltp - prev_close) / prev_close) * 100 if prev_close else None

    return {
        "symbol": symbol,
        "ltp": round(ltp, 2),
        "prevClose": round(prev_close, 2),
        "changePct": round(change_pct, 2) if change_pct is not None else None,
        "dayOpen": round(day_open, 2),
        "dayHigh": round(day_high, 2),
        "dayLow": round(day_low, 2),
        "volume": int(volume_so_far),
        "avgVolume": int(avg_volume) if avg_volume == avg_volume else None,
        "error": None,
    }
