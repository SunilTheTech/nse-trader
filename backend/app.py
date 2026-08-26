from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
import os
import json
import asyncio

import data_fetch
import indicators
import screener
import simulator
import signals as signal_engine
import signal_tracker
import backtest as backtest_engine

app = FastAPI(title="NSE Intraday Dashboard & Paper Simulator")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")


# ---------- Watchlist / Dashboard ----------

@app.get("/api/universe")
def api_universe():
    return {"symbols": data_fetch.get_universe()}


def _build_stock_row(sym: str) -> dict:
    quote = data_fetch.get_quote(sym)
    if quote.get("error"):
        return quote
    intraday = data_fetch.get_intraday(sym)
    bundle = indicators.compute_indicator_bundle(intraday, quote)
    sig = signal_engine.evaluate_signal(sym)
    return {
        **quote, **bundle,
        "signal": sig.get("signal"),
        "entry": sig.get("entry"),
        "stopLoss": sig.get("stopLoss"),
        "target": sig.get("target"),
    }


@app.get("/api/watchlist")
def api_watchlist(symbols: str | None = None):
    """
    Comma-separated symbols, e.g. /api/watchlist?symbols=RELIANCE,TCS
    Defaults to the full Nifty 50 universe if not specified.
    Includes a rule-based entry/exit signal per stock (see signals.py).
    """
    sym_list = symbols.split(",") if symbols else data_fetch.get_universe()
    out = []
    for sym in sym_list:
        sym = sym.strip().upper()
        if not sym:
            continue
        out.append(_build_stock_row(sym))
    return {"stocks": out}


@app.get("/api/stock/{symbol}/history")
def api_stock_history(symbol: str, mode: str = "intraday"):
    symbol = symbol.upper()
    if mode == "daily":
        df = data_fetch.get_daily_history(symbol, period="3mo")
    else:
        df = data_fetch.get_intraday(symbol)
    if df.empty:
        raise HTTPException(404, "No data for symbol")
    df = df.reset_index()
    time_col = df.columns[0]
    points = [
        {
            "t": str(row[time_col]),
            "o": round(float(row["Open"]), 2),
            "h": round(float(row["High"]), 2),
            "l": round(float(row["Low"]), 2),
            "c": round(float(row["Close"]), 2),
            "v": int(row["Volume"]),
        }
        for _, row in df.iterrows()
    ]
    return {"symbol": symbol, "points": points}


# ---------- Signals (entry/exit suggestions) ----------

@app.get("/api/signals")
def api_signals(symbols: str | None = None):
    sym_list = [s.strip().upper() for s in symbols.split(",")] if symbols else data_fetch.get_universe()
    return {"signals": signal_engine.evaluate_many(sym_list)}


@app.get("/api/stock/{symbol}/signal")
def api_stock_signal(symbol: str):
    return signal_engine.evaluate_signal(symbol.upper())


# ---------- Screener ----------

@app.get("/api/screener")
def api_screener(symbols: str | None = None):
    sym_list = [s.strip().upper() for s in symbols.split(",")] if symbols else None
    return {"results": screener.run_screener(sym_list)}


# ---------- Performance / accuracy tracking ----------
# Everything here reflects the exact same rules as the live BUY/SELL/WAIT
# signal (signals.evaluate_signal_core) - a backtest replays them against
# recent historical bars, and live tracking scores real-time signals as
# they resolve. See signal_tracker.py and backtest.py for the disclosed
# simplifying assumptions (no costs/slippage modeled, small sample sizes).

class BacktestRequest(BaseModel):
    symbols: list[str] | None = None


@app.post("/api/performance/run-backtest")
def api_run_backtest(req: BacktestRequest):
    """
    Replays the signal engine over ~1 month of 5-minute historical bars.
    Can take a minute or two for the full Nifty 50 (one yfinance call per
    symbol) - pass a smaller `symbols` list to test faster.
    """
    return backtest_engine.run_backtest(req.symbols)


@app.get("/api/performance/summary")
def api_performance_summary(source: str | None = None):
    """source: 'backtest', 'live', or omit for combined."""
    return signal_tracker.get_summary(source)


@app.get("/api/performance/top-stocks")
def api_performance_top_stocks(source: str | None = None, limit: int = 10):
    return {"stocks": signal_tracker.get_top_stocks(source, limit)}


@app.get("/api/performance/log")
def api_performance_log(source: str | None = None, limit: int = 50):
    return {"log": signal_tracker.get_recent_log(limit, source)}


# ---------- Paper Trading Simulator ----------

class TradeRequest(BaseModel):
    symbol: str
    qty: int
    price: float


class ResetRequest(BaseModel):
    startingCash: float = 1000.0


@app.get("/api/simulator/portfolio")
def api_get_portfolio():
    holdings = simulator.get_holdings()
    enriched = []
    unrealized_total = 0.0
    for h in holdings:
        quote = data_fetch.get_quote(h["symbol"])
        ltp = quote.get("ltp")
        unrealized = (ltp - h["avg_price"]) * h["qty"] if ltp else None
        if unrealized is not None:
            unrealized_total += unrealized
        enriched.append({
            **h,
            "ltp": ltp,
            "unrealizedPnl": round(unrealized, 2) if unrealized is not None else None,
        })
    return {
        "cash": round(simulator.get_cash(), 2),
        "holdings": enriched,
        "unrealizedPnlTotal": round(unrealized_total, 2),
        "realizedPnlTotal": simulator.get_realized_pnl_total(),
    }


@app.get("/api/simulator/trades")
def api_get_trades():
    return {"trades": simulator.get_trades()}


@app.post("/api/simulator/buy")
def api_buy(req: TradeRequest):
    try:
        return simulator.buy(req.symbol.upper(), req.qty, req.price)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/simulator/sell")
def api_sell(req: TradeRequest):
    try:
        return simulator.sell(req.symbol.upper(), req.qty, req.price)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/simulator/reset")
def api_reset(req: ResetRequest):
    simulator.reset(req.startingCash)
    return {"status": "ok", "startingCash": req.startingCash}


# ---------- Live push (WebSocket) ----------
# yfinance's free data is itself delayed ~15 min, so "real-time" here means
# "pushed to your browser the moment our cache refreshes" rather than
# tick-by-tick live market data. Broker websocket feeds (Kite/Upstox) are the
# only way to get true tick-level real-time data and require a paid/verified
# API key - out of scope for this local tool, but this loop is where you'd
# swap the source in later.

connected_clients: set[WebSocket] = set()
BROADCAST_INTERVAL_SECONDS = 12
_last_live_signal_state: dict[str, str] = {}


def _log_new_live_signals(snapshot: list[dict]):
    """Whenever a stock's signal transitions into a fresh BUY/SELL, log it
    to the same track record the backtest writes to (source='live')."""
    for row in snapshot:
        sym = row.get("symbol")
        sig = row.get("signal")
        if not sym:
            continue
        prev = _last_live_signal_state.get(sym)
        if sig in ("BUY", "SELL") and sig != prev:
            signal_tracker.log_signal(
                sym, sig, row["entry"], row["stopLoss"], row["target"],
                signal_engine.REWARD_RISK_RATIO, "live",
            )
        _last_live_signal_state[sym] = sig


def _resolve_live_signals():
    """Check every still-open live signal against fresh bars since it fired."""
    for s in signal_tracker.get_open_live_signals():
        try:
            intraday = data_fetch.get_intraday(s["symbol"])
        except Exception:
            continue
        if intraday.empty:
            continue
        for ts, bar in intraday.iterrows():
            try:
                if ts.timestamp() <= s["fired_at"]:
                    continue
            except Exception:
                continue
            hi, lo = float(bar["High"]), float(bar["Low"])
            if s["side"] == "BUY":
                stop_hit, target_hit = lo <= s["stop_loss"], hi >= s["target"]
            else:
                stop_hit, target_hit = hi >= s["stop_loss"], lo <= s["target"]
            if stop_hit:
                signal_tracker.resolve_signal(s["id"], "LOSS", s["stop_loss"], -1.0)
                break
            if target_hit:
                signal_tracker.resolve_signal(s["id"], "WIN", s["target"], s["reward_risk_ratio"])
                break


async def _build_snapshot(symbols: list[str]) -> list[dict]:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, lambda: [_build_stock_row(s) for s in symbols])


async def broadcast_loop():
    while True:
        try:
            if connected_clients:
                snapshot = await _build_snapshot(data_fetch.get_universe())
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(None, _log_new_live_signals, snapshot)
                await loop.run_in_executor(None, _resolve_live_signals)
                message = json.dumps({"type": "watchlist", "stocks": snapshot})
                dead = []
                for ws in list(connected_clients):
                    try:
                        await ws.send_text(message)
                    except Exception:
                        dead.append(ws)
                for ws in dead:
                    connected_clients.discard(ws)
        except Exception as e:
            print("broadcast_loop error:", e)
        await asyncio.sleep(BROADCAST_INTERVAL_SECONDS)


@app.on_event("startup")
async def on_startup():
    asyncio.create_task(broadcast_loop())


@app.websocket("/ws/watchlist")
async def ws_watchlist(websocket: WebSocket):
    await websocket.accept()
    connected_clients.add(websocket)
    try:
        while True:
            # We don't need anything from the client; just keep the socket open.
            await websocket.receive_text()
    except WebSocketDisconnect:
        connected_clients.discard(websocket)
    except Exception:
        connected_clients.discard(websocket)


# ---------- Frontend ----------

app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
