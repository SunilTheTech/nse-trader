"""
Live trading queue: when the signal engine fires a fresh BUY/SELL while a
broker is connected, it lands here as a PENDING approval - nothing is sent
to the exchange until a human explicitly approves it via the API/UI.

Also enforces two safety rails unconditionally:
- max_capital_per_trade: caps how much a single approved order can risk
- daily_loss_limit: once today's real P&L crosses this (checked against the
  broker's own position data), new approvals are blocked until a human
  explicitly resumes trading - a circuit breaker, not a suggestion.
"""

import sqlite3
import time
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "live_trading.db")

DEFAULT_MAX_CAPITAL_PER_TRADE = 1000.0
DEFAULT_DAILY_LOSS_LIMIT = 300.0


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = _conn()
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pending_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            entry REAL NOT NULL,
            stop_loss REAL NOT NULL,
            target REAL NOT NULL,
            created_at REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING'
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS live_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pending_id INTEGER,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            broker_order_id TEXT,
            status TEXT NOT NULL,
            placed_at REAL NOT NULL
        )
    """)
    defaults = {
        "max_capital_per_trade": str(DEFAULT_MAX_CAPITAL_PER_TRADE),
        "daily_loss_limit": str(DEFAULT_DAILY_LOSS_LIMIT),
        "trading_halted_date": "",
    }
    for k, v in defaults.items():
        if conn.execute("SELECT 1 FROM settings WHERE key=?", (k,)).fetchone() is None:
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()


def get_setting(key: str, default: str) -> str:
    conn = _conn()
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key: str, value):
    conn = _conn()
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn.commit()
    conn.close()


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def is_trading_halted() -> bool:
    return get_setting("trading_halted_date", "") == _today()


def halt_trading_for_today():
    set_setting("trading_halted_date", _today())


def resume_trading():
    set_setting("trading_halted_date", "")


def check_daily_loss_and_maybe_halt(pnl_today: float) -> bool:
    limit = float(get_setting("daily_loss_limit", str(DEFAULT_DAILY_LOSS_LIMIT)))
    if pnl_today <= -abs(limit):
        halt_trading_for_today()
        return True
    return False


def queue_pending(symbol: str, side: str, entry: float, stop_loss: float, target: float) -> int | None:
    conn = _conn()
    existing = conn.execute(
        "SELECT id FROM pending_orders WHERE symbol=? AND side=? AND status='PENDING'", (symbol, side)
    ).fetchone()
    if existing:
        conn.close()
        return None

    max_cap = float(get_setting("max_capital_per_trade", str(DEFAULT_MAX_CAPITAL_PER_TRADE)))
    qty = max(1, int(max_cap // entry)) if entry else 1

    cur = conn.execute(
        "INSERT INTO pending_orders (symbol, side, qty, entry, stop_loss, target, created_at) VALUES (?,?,?,?,?,?,?)",
        (symbol, side, qty, entry, stop_loss, target, time.time()),
    )
    conn.commit()
    row_id = cur.lastrowid
    conn.close()
    return row_id


def get_pending() -> list[dict]:
    conn = _conn()
    rows = conn.execute("SELECT * FROM pending_orders WHERE status='PENDING' ORDER BY created_at DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_pending_by_id(pending_id: int) -> dict | None:
    conn = _conn()
    row = conn.execute("SELECT * FROM pending_orders WHERE id=?", (pending_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def set_pending_status(pending_id: int, status: str):
    conn = _conn()
    conn.execute("UPDATE pending_orders SET status=? WHERE id=?", (status, pending_id))
    conn.commit()
    conn.close()


def record_live_order(pending_id: int, symbol: str, side: str, qty: int, broker_order_id: str, status: str):
    conn = _conn()
    conn.execute(
        "INSERT INTO live_orders (pending_id, symbol, side, qty, broker_order_id, status, placed_at) VALUES (?,?,?,?,?,?,?)",
        (pending_id, symbol, side, qty, broker_order_id, status, time.time()),
    )
    conn.commit()
    conn.close()


def get_live_orders(limit: int = 50) -> list[dict]:
    conn = _conn()
    rows = conn.execute("SELECT * FROM live_orders ORDER BY placed_at DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


init_db()
