"""
Tracks every signal the engine has ever fired (from backtests and/or live
running) and, once resolved, whether price hit the target before the
stop-loss. Powers both the "how accurate was the prediction" dashboard and,
via the features_json column, the adaptive weighting in learning.py.

Honesty notes baked into how this is presented (see app.py + frontend):
- Backtested results use historical data with simplifying assumptions (no
  slippage, no brokerage/STT/taxes, approximate relative-volume calculation)
  and will run somewhat better than real trading would.
- Small sample sizes are noisy. A stock with 3 signals and 3 wins is not
  "100% accurate" in any meaningful sense - the UI requires a minimum sample
  before calling a stock "top performing," and learning.py requires its own
  minimum before letting accumulated history change any behavior.
"""

import sqlite3
import time
import os
import json

DB_PATH = os.path.join(os.path.dirname(__file__), "signal_log.db")
MIN_SAMPLE_FOR_RANKING = 5


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = _conn()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS signal_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,               -- BUY or SELL
            entry REAL NOT NULL,
            stop_loss REAL NOT NULL,
            target REAL NOT NULL,
            reward_risk_ratio REAL NOT NULL,
            source TEXT NOT NULL,             -- 'backtest' or 'live'
            fired_at REAL NOT NULL,
            outcome TEXT,                     -- WIN / LOSS / EOD_FLAT / NULL until resolved
            outcome_price REAL,
            resolved_at REAL,
            r_multiple REAL,
            features_json TEXT                -- which rule components confirmed this direction
        )
    """)
    # Migration for DBs created before features_json existed.
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(signal_log)").fetchall()]
    if "features_json" not in cols:
        conn.execute("ALTER TABLE signal_log ADD COLUMN features_json TEXT")
    conn.commit()
    conn.close()


def log_signal(symbol, side, entry, stop_loss, target, reward_risk_ratio, source, fired_at=None, features=None) -> int:
    conn = _conn()
    cur = conn.execute(
        """INSERT INTO signal_log
           (symbol, side, entry, stop_loss, target, reward_risk_ratio, source, fired_at, outcome, features_json)
           VALUES (?,?,?,?,?,?,?,?,NULL,?)""",
        (symbol, side, entry, stop_loss, target, reward_risk_ratio, source,
         fired_at or time.time(), json.dumps(features or {})),
    )
    conn.commit()
    row_id = cur.lastrowid
    conn.close()
    return row_id


def resolve_signal(signal_id: int, outcome: str, outcome_price: float, r_multiple: float):
    conn = _conn()
    conn.execute(
        """UPDATE signal_log SET outcome=?, outcome_price=?, resolved_at=?, r_multiple=?
           WHERE id=?""",
        (outcome, outcome_price, time.time(), r_multiple, signal_id),
    )
    conn.commit()
    conn.close()


def get_open_live_signals() -> list[dict]:
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM signal_log WHERE source='live' AND outcome IS NULL"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def clear_backtest_data():
    """Wipe only backtest rows, keeping any live track record intact."""
    conn = _conn()
    conn.execute("DELETE FROM signal_log WHERE source='backtest'")
    conn.commit()
    conn.close()


def get_summary(source: str | None = None) -> dict:
    conn = _conn()
    where = "WHERE outcome IN ('WIN','LOSS')"
    params = ()
    if source:
        where += " AND source=?"
        params = (source,)
    rows = conn.execute(f"SELECT outcome, r_multiple FROM signal_log {where}", params).fetchall()
    conn.close()

    total_resolved = len(rows)
    wins = sum(1 for r in rows if r["outcome"] == "WIN")
    losses = total_resolved - wins
    win_rate = round((wins / total_resolved) * 100, 1) if total_resolved else None
    avg_r = round(sum(r["r_multiple"] for r in rows) / total_resolved, 2) if total_resolved else None

    return {
        "totalResolved": total_resolved,
        "wins": wins,
        "losses": losses,
        "winRatePct": win_rate,
        "avgRMultiple": avg_r,
    }


def get_top_stocks(source: str | None = None, limit: int = 10) -> list[dict]:
    conn = _conn()
    where = "WHERE outcome IN ('WIN','LOSS')"
    params = ()
    if source:
        where += " AND source=?"
        params = (source,)
    rows = conn.execute(f"""
        SELECT symbol,
               COUNT(*) as total,
               SUM(CASE WHEN outcome='WIN' THEN 1 ELSE 0 END) as wins,
               AVG(r_multiple) as avg_r
        FROM signal_log {where}
        GROUP BY symbol
        HAVING total >= ?
        ORDER BY avg_r DESC
        LIMIT ?
    """, params + (MIN_SAMPLE_FOR_RANKING, limit)).fetchall()
    conn.close()
    return [{
        "symbol": r["symbol"],
        "totalSignals": r["total"],
        "wins": r["wins"],
        "winRatePct": round((r["wins"] / r["total"]) * 100, 1),
        "avgRMultiple": round(r["avg_r"], 2),
    } for r in rows]


def get_recent_log(limit: int = 50, source: str | None = None) -> list[dict]:
    conn = _conn()
    where = ""
    params = ()
    if source:
        where = "WHERE source=?"
        params = (source,)
    rows = conn.execute(
        f"SELECT * FROM signal_log {where} ORDER BY fired_at DESC LIMIT ?", params + (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


init_db()
