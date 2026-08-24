"""Technical indicator calculations - plain pandas/numpy, no black boxes."""

import pandas as pd
import numpy as np


def rsi(series: pd.Series, period: int = 14) -> float | None:
    if len(series) < period + 1:
        return None
    delta = series.diff().dropna()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(period).mean().iloc[-1]
    avg_loss = loss.rolling(period).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100 - (100 / (1 + rs)), 2)


def sma(series: pd.Series, period: int) -> float | None:
    if len(series) < period:
        return None
    return round(float(series.rolling(period).mean().iloc[-1]), 2)


def ema(series: pd.Series, period: int) -> float | None:
    if len(series) < period:
        return None
    return round(float(series.ewm(span=period, adjust=False).mean().iloc[-1]), 2)


def atr(df: pd.DataFrame, period: int = 14) -> float | None:
    """Average True Range - used to size stop-losses relative to actual volatility."""
    if df.empty or len(df) < period + 1:
        return None
    high, low, close = df["High"], df["Low"], df["Close"]
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    val = tr.rolling(period).mean().iloc[-1]
    return round(float(val), 2) if val == val else None


def vwap(df: pd.DataFrame) -> float | None:
    """Volume-weighted average price for the session so far."""
    if df.empty:
        return None
    typical_price = (df["High"] + df["Low"] + df["Close"]) / 3
    cum_vol = df["Volume"].cumsum()
    if cum_vol.iloc[-1] == 0:
        return None
    cum_vp = (typical_price * df["Volume"]).cumsum()
    return round(float((cum_vp / cum_vol).iloc[-1]), 2)


def relative_volume(volume_so_far: float, avg_volume: float | None) -> float | None:
    if not avg_volume or avg_volume == 0:
        return None
    return round(volume_so_far / avg_volume, 2)


def compute_indicator_bundle(intraday_df: pd.DataFrame, quote: dict) -> dict:
    """Bundle indicators for a single stock, used by both dashboard and screener."""
    close = intraday_df["Close"] if not intraday_df.empty else pd.Series(dtype=float)
    return {
        "rsi14": rsi(close, 14),
        "sma20": sma(close, 20),
        "ema9": ema(close, 9),
        "ema21": ema(close, 21),
        "vwap": vwap(intraday_df),
        "atr14": atr(intraday_df, 14),
        "rvol": relative_volume(quote.get("volume") or 0, quote.get("avgVolume")),
    }
