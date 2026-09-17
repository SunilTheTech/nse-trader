from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse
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
import learning
import holding_period
import broker_kite
import live_trading

app = FastAPI(title="NSE Intraday Dashboard & Paper Simulator")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")


# ---------- Watchlist / Dashboard ----------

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
        "features": sig.get("features"),
    }


@app.get("/api/universe")
def api_universe():
    return {"symbols": data_fetch.get_universe()}


@app.get("/api/watchlist")
def api_watchlist(symbols: str | None = None):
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


@app.get("/api/stock/{symbol}/holding-style")
def api_stock_holding_style(symbol: str):
    return holding_period.classify_holding_style(symbol.upper())


# ---------- Screener ----------

@app.get("/api/screener")
def api_screener(symbols: str | None = None):
    sym_list = [s.strip().upper() for s in symbols.split(",")] if symbols else None
    return {"results": screener.run_screener(sym_list)}


# ---------- Performance / accuracy tracking ----------

class BacktestRequest(BaseModel):
    symbols: list[str] | None = None


@app.post("/api/performance/run-backtest")
def api_run_backtest(req: BacktestRequest):
    """
    Replays the signal engine over ~2 months of 5-minute historical bars,
    then automatically retrains the adaptive weights (learning.py) against
    the freshly-rebuilt track record. Can take a few minutes for the full
    Nifty 50 - pass a smaller `symbols` list to test faster.
    """
    return backtest_engine.run_backtest(req.symbols)


@app.get("/api/performance/summary")
def api_performance_summary(source: str | None = None):
    return signal_tracker.get_summary(source)


@app.get("/api/performance/top-stocks")
def api_performance_top_stocks(source: str | None = None, limit: int = 10):
    return {"stocks": signal_tracker.get_top_stocks(source, limit)}


@app.get("/api/performance/log")
def api_performance_log(source: str | None = None, limit: int = 50):
    return {"log": signal_tracker.get_recent_log(limit, source)}


# ---------- Adaptive learning (rule-weight tuning) ----------

@app.get("/api/learning/weights")
def api_learning_weights():
    return learning.get_weights_meta()


@app.post("/api/learning/retrain")
def api_learning_retrain():
    """Manually recompute weights from the current track record. Also runs
    automatically at the end of every backtest - this lets you trigger it
    independently, e.g. after live trading accumulates more resolved signals."""
    return learning.recompute_weights()


# ---------- Live Trading (real money, human-approved) ----------
# IMPORTANT: nothing in this section ever places an order automatically. A
# BUY/SELL signal only ever creates a PENDING approval row - an actual order
# is placed only when a human calls /api/live/approve for that specific row.

class KiteCredentials(BaseModel):
    apiKey: str
    apiSecret: str


class ApproveOrderBody(BaseModel):
    pendingId: int
    orderType: str = "MARKET"
    limitPrice: float | None = None


class RiskSettings(BaseModel):
    maxCapitalPerTrade: float
    dailyLossLimit: float


@app.post("/api/broker/credentials")
def api_set_broker_credentials(body: KiteCredentials):
    try:
        broker_kite.broker.set_credentials(body.apiKey, body.apiSecret)
        return {"status": "ok", "loginUrl": broker_kite.broker.login_url()}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/broker/login-url")
def api_broker_login_url():
    try:
        return {"loginUrl": broker_kite.broker.login_url()}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/broker/callback")
def api_broker_callback(request_token: str):
    try:
        broker_kite.broker.generate_session(request_token)
    except Exception as e:
        raise HTTPException(400, f"Login failed: {e}")
    return RedirectResponse(url="/#live")


@app.get("/api/broker/status")
def api_broker_status():
    return {
        "hasCredentials": broker_kite.broker.has_credentials(),
        "connected": broker_kite.broker.is_connected(),
    }


@app.get("/api/broker/positions")
def api_broker_positions():
    try:
        return broker_kite.broker.get_positions()
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/broker/margins")
def api_broker_margins():
    try:
        return broker_kite.broker.get_margins()
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/live/pending")
def api_live_pending():
    return {"pending": live_trading.get_pending(), "halted": live_trading.is_trading_halted()}


@app.post("/api/live/approve")
def api_live_approve(body: ApproveOrderBody):
    if live_trading.is_trading_halted():
        raise HTTPException(423, "Trading halted for today (daily loss limit reached). Resume manually to override.")
    pending = live_trading.get_pending_by_id(body.pendingId)
    if not pending or pending["status"] != "PENDING":
        raise HTTPException(404, "Pending order not found or already actioned")
    try:
        order_id = broker_kite.broker.place_order(
            pending["symbol"], pending["side"], pending["qty"],
            order_type=body.orderType, price=body.limitPrice,
        )
        live_trading.record_live_order(pending["id"], pending["symbol"], pending["side"], pending["qty"], order_id, "PLACED")
        live_trading.set_pending_status(pending["id"], "APPROVED")
        return {"status": "placed", "brokerOrderId": order_id}
    except Exception as e:
        live_trading.set_pending_status(pending["id"], "FAILED")
        raise HTTPException(400, f"Order placement failed: {e}")


@app.post("/api/live/reject/{pending_id}")
def api_live_reject(pending_id: int):
    live_trading.set_pending_status(pending_id, "REJECTED")
    return {"status": "rejected"}


@app.get("/api/live/orders")
def api_live_orders():
    return {"orders": live_trading.get_live_orders()}


@app.get("/api/live/risk-settings")
def api_get_risk_settings():
    return {
        "maxCapitalPerTrade": float(live_trading.get_setting("max_capital_per_trade", "1000")),
        "dailyLossLimit": float(live_trading.get_setting("daily_loss_limit", "300")),
        "halted": live_trading.is_trading_halted(),
    }


@app.post("/api/live/risk-settings")
def api_set_risk_settings(body: RiskSettings):
    live_trading.set_setting("max_capital_per_trade", body.maxCapitalPerTrade)
    live_trading.set_setting("daily_loss_limit", body.dailyLossLimit)
    return {"status": "ok"}


@app.post("/api/live/resume-trading")
def api_resume_trading():
    live_trading.resume_trading()
    return {"status": "resumed"}


@app.post("/api/live/panic-square-off")
def api_panic_square_off():
    try:
        positions = broker_kite.broker.get_positions()
        net = positions.get("net", [])
        results = []
        for p in net:
            qty = p.get("quantity", 0)
            if qty == 0:
                continue
            side = "SELL" if qty > 0 else "BUY"
            order_id = broker_kite.broker.place_order(p["tradingsymbol"], side, abs(qty))
            results.append({"symbol": p["tradingsymbol"], "qty": abs(qty), "side": side, "brokerOrderId": order_id})
        return {"squaredOff": results}
    except Exception as e:
        raise HTTPException(400, str(e))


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
        enriched.append({**h, "ltp": ltp, "unrealizedPnl": round(unrealized, 2) if unrealized is not None else None})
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

connected_clients: set[WebSocket] = set()
BROADCAST_INTERVAL_SECONDS = 12
_last_live_signal_state: dict[str, str] = {}


def _log_new_live_signals(snapshot: list[dict]):
    for row in snapshot:
        sym = row.get("symbol")
        sig = row.get("signal")
        if not sym:
            continue
        prev = _last_live_signal_state.get(sym)
        if sig in ("BUY", "SELL") and sig != prev:
            signal_tracker.log_signal(
                sym, sig, row["entry"], row["stopLoss"], row["target"],
                signal_engine.REWARD_RISK_RATIO, "live", features=row.get("features"),
            )
            if broker_kite.broker.is_connected() and not live_trading.is_trading_halted():
                live_trading.queue_pending(sym, sig, row["entry"], row["stopLoss"], row["target"])
        _last_live_signal_state[sym] = sig


def _check_daily_loss_limit():
    if not broker_kite.broker.is_connected():
        return
    try:
        positions = broker_kite.broker.get_positions()
        net = positions.get("net", [])
        pnl_today = sum(p.get("pnl", 0) for p in net)
        live_trading.check_daily_loss_and_maybe_halt(pnl_today)
    except Exception:
        pass


def _resolve_live_signals():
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
                await loop.run_in_executor(None, _check_daily_loss_limit)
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
            await websocket.receive_text()
    except WebSocketDisconnect:
        connected_clients.discard(websocket)
    except Exception:
        connected_clients.discard(websocket)


# ---------- Frontend ----------

app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
