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


async def _build_snapshot(symbols: list[str]) -> list[dict]:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, lambda: [_build_stock_row(s) for s in symbols])


async def broadcast_loop():
    while True:
        try:
            if connected_clients:
                snapshot = await _build_snapshot(data_fetch.get_universe())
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
