"""
Adaptive rule-weighting for the signal engine.

What this IS: a simple, auditable adjustment. Every resolved signal (from
backtests or live trading) already gets scored WIN/LOSS in signal_tracker.py,
and each one records which of the three directional rule components (trend,
VWAP position, RSI band) "confirmed" the direction taken. This module reads
that history and asks a plain question per component: "when this component
confirmed, how often did the trade actually win, compared to the overall
win rate?" A component that confirms more often on winners than losers gets
a slightly higher weight; one that doesn't help gets pulled down. That's it -
no neural network, no hidden state, no black box. The weights it produces
are plain numbers in learned_weights.json that you can open and read.

What this ISN'T: proof the system is "improving." A short, noisy track
record can easily overfit its own history - a component that happened to
confirm on a lucky streak isn't necessarily a good signal. Guardrails here:
- Weights only update once there's a minimum sample size (30 resolved
  signals) - before that, everything runs at the original equal weighting.
- Any individual component needs its own minimum sample (10) before its
  weight moves at all.
- Weights are clipped to [0.5, 1.5] so no single retrain can swing behavior
  drastically on a handful of results.
- Retraining only happens when you explicitly ask for it (a button click,
  or automatically at the end of a backtest run) - never silently mid-session.
"""

import json
import os
import time
import sqlite3

import signal_tracker

WEIGHTS_PATH = os.path.join(os.path.dirname(__file__), "learned_weights.json")

FEATURE_NAMES = ["ema_trend", "vwap_position", "rsi_band"]
DEFAULT_WEIGHTS = {k: 1.0 for k in FEATURE_NAMES}

MIN_SAMPLES_TO_LEARN = 30      # total resolved signals needed before any update
MIN_SAMPLES_PER_FEATURE = 10   # a specific feature needs this many confirming instances
WEIGHT_MIN, WEIGHT_MAX = 0.5, 1.5

_weights_cache: dict | None = None


def _read_file() -> dict | None:
    if not os.path.exists(WEIGHTS_PATH):
        return None
    try:
        with open(WEIGHTS_PATH) as f:
            return json.load(f)
    except Exception:
        return None


def load_weights() -> dict:
    """Cached in-memory so hot paths (backtest replay, live signal eval)
    don't hit disk on every single bar - only reloaded after a retrain."""
    global _weights_cache
    if _weights_cache is not None:
        return _weights_cache
    data = _read_file()
    _weights_cache = {**DEFAULT_WEIGHTS, **(data.get("weights", {}) if data else {})}
    return _weights_cache


def get_weights_meta() -> dict:
    data = _read_file()
    if not data:
        return {"weights": DEFAULT_WEIGHTS, "sampleSize": 0, "lastUpdated": None, "status": "not_yet_trained"}
    return data


def invalidate_cache():
    global _weights_cache
    _weights_cache = None


def recompute_weights() -> dict:
    """Reads every resolved (WIN/LOSS) signal with recorded features across
    both backtest and live sources, and recomputes weights. Safe to call
    anytime - it's read-only against signal_log and only ever rewrites
    learned_weights.json."""
    conn = sqlite3.connect(signal_tracker.DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT features_json, outcome FROM signal_log "
        "WHERE outcome IN ('WIN','LOSS') AND features_json IS NOT NULL AND features_json != ''"
    ).fetchall()
    conn.close()

    sample_size = len(rows)
    if sample_size < MIN_SAMPLES_TO_LEARN:
        return {
            "status": "not_enough_data",
            "sampleSize": sample_size,
            "needed": MIN_SAMPLES_TO_LEARN,
            "weights": load_weights(),
        }

    overall_wins = sum(1 for r in rows if r["outcome"] == "WIN")
    overall_win_rate = overall_wins / sample_size

    feature_stats = {k: {"wins": 0, "total": 0} for k in FEATURE_NAMES}
    for r in rows:
        try:
            feats = json.loads(r["features_json"])
        except Exception:
            continue
        is_win = r["outcome"] == "WIN"
        for k in FEATURE_NAMES:
            if feats.get(k):
                feature_stats[k]["total"] += 1
                feature_stats[k]["wins"] += int(is_win)

    new_weights = {}
    feature_detail = {}
    for k, stats in feature_stats.items():
        if stats["total"] < MIN_SAMPLES_PER_FEATURE:
            new_weights[k] = 1.0
            feature_detail[k] = {"sampleSize": stats["total"], "winRatePct": None, "weight": 1.0}
            continue
        feat_win_rate = stats["wins"] / stats["total"]
        raw = (feat_win_rate / overall_win_rate) if overall_win_rate > 0 else 1.0
        weight = round(min(WEIGHT_MAX, max(WEIGHT_MIN, raw)), 3)
        new_weights[k] = weight
        feature_detail[k] = {
            "sampleSize": stats["total"],
            "winRatePct": round(feat_win_rate * 100, 1),
            "weight": weight,
        }

    payload = {
        "weights": new_weights,
        "sampleSize": sample_size,
        "overallWinRatePct": round(overall_win_rate * 100, 1),
        "featureDetail": feature_detail,
        "lastUpdated": time.time(),
        "status": "updated",
    }
    with open(WEIGHTS_PATH, "w") as f:
        json.dump(payload, f, indent=2)

    global _weights_cache
    _weights_cache = new_weights
    return payload
