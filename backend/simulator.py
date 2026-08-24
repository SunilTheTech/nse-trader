"""
Paper trading simulator. Tracks a virtual cash balance, holdings, and trade
history in a local SQLite file. No real orders are ever placed - this is for
practicing strategies risk-free before committing real capital.
"""

import sqlite3
import time
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "simulator.db")
DEFAULT_STARTING_CASH = 1000.0


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = _conn()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS holdings (
            symbol TEXT PRIMARY KEY,
            qty INTEGER NOT NULL,
            avg_price REAL NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            qty INTEGER NOT NULL,
            price REAL NOT NULL,
            timestamp REAL NOT NULL,
            realized_pnl REAL
        )
    """)
    cur = conn.execute("SELECT value FROM settings WHERE key='cash'")
    if cur.fetchone() is None:
        conn.execute("INSERT INTO settings (key, value) VALUES ('cash', ?)",
                     (str(DEFAULT_STARTING_CASH),))
    conn.commit()
    conn.close()


def get_cash() -> float:
    conn = _conn()
    row = conn.execute("SELECT value FROM settings WHERE key='cash'").fetchone()
    conn.close()
    return float(row["value"])


def _set_cash(conn, value: float):
    conn.execute("UPDATE settings SET value=? WHERE key='cash'", (str(value),))


def get_holdings() -> list[dict]:
    conn = _conn()
    rows = conn.execute("SELECT * FROM holdings WHERE qty > 0").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_trades(limit: int = 100) -> list[dict]:
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM trades ORDER BY timestamp DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def buy(symbol: str, qty: int, price: float) -> dict:
    if qty <= 0 or price <= 0:
        raise ValueError("qty and price must be positive")
    cost = qty * price
    conn = _conn()
    cash = get_cash()
    if cost > cash:
        conn.close()
        raise ValueError(f"Insufficient paper cash: have ₹{cash:.2f}, need ₹{cost:.2f}")

    existing = conn.execute("SELECT * FROM holdings WHERE symbol=?", (symbol,)).fetchone()
    if existing:
        new_qty = existing["qty"] + qty
        new_avg = ((existing["qty"] * existing["avg_price"]) + cost) / new_qty
        conn.execute("UPDATE holdings SET qty=?, avg_price=? WHERE symbol=?",
                     (new_qty, new_avg, symbol))
    else:
        conn.execute("INSERT INTO holdings (symbol, qty, avg_price) VALUES (?, ?, ?)",
                     (symbol, qty, price))

    _set_cash(conn, cash - cost)
    conn.execute(
        "INSERT INTO trades (symbol, side, qty, price, timestamp, realized_pnl) VALUES (?,?,?,?,?,?)",
        (symbol, "BUY", qty, price, time.time(), None),
    )
    conn.commit()
    conn.close()
    return {"symbol": symbol, "side": "BUY", "qty": qty, "price": price}


def sell(symbol: str, qty: int, price: float) -> dict:
    if qty <= 0 or price <= 0:
        raise ValueError("qty and price must be positive")
    conn = _conn()
    existing = conn.execute("SELECT * FROM holdings WHERE symbol=?", (symbol,)).fetchone()
    if not existing or existing["qty"] < qty:
        have = existing["qty"] if existing else 0
        conn.close()
        raise ValueError(f"Cannot sell {qty} of {symbol}: only hold {have}")

    proceeds = qty * price
    realized_pnl = (price - existing["avg_price"]) * qty
    new_qty = existing["qty"] - qty
    if new_qty == 0:
        conn.execute("DELETE FROM holdings WHERE symbol=?", (symbol,))
    else:
        conn.execute("UPDATE holdings SET qty=? WHERE symbol=?", (new_qty, symbol))

    cash = get_cash()
    _set_cash(conn, cash + proceeds)
    conn.execute(
        "INSERT INTO trades (symbol, side, qty, price, timestamp, realized_pnl) VALUES (?,?,?,?,?,?)",
        (symbol, "SELL", qty, price, time.time(), realized_pnl),
    )
    conn.commit()
    conn.close()
    return {"symbol": symbol, "side": "SELL", "qty": qty, "price": price, "realizedPnl": round(realized_pnl, 2)}


def reset(starting_cash: float = DEFAULT_STARTING_CASH):
    conn = _conn()
    conn.execute("DELETE FROM holdings")
    conn.execute("DELETE FROM trades")
    conn.execute("UPDATE settings SET value=? WHERE key='cash'", (str(starting_cash),))
    conn.commit()
    conn.close()


def get_realized_pnl_total() -> float:
    conn = _conn()
    row = conn.execute(
        "SELECT COALESCE(SUM(realized_pnl), 0) as total FROM trades WHERE side='SELL'"
    ).fetchone()
    conn.close()
    return round(float(row["total"]), 2)


init_db()
