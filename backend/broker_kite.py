"""
Thin wrapper around Zerodha's Kite Connect SDK.

Deliberately scoped to what the free "Kite Connect Personal" tier covers:
order placement, positions, margins, and order history. It does NOT call
quote()/ltp()/historical_data() (Kite's live/historical market-data
endpoints), which require the paid Connect plan - this tool's technical
signals keep coming from the existing free yfinance feed, and Kite is used
purely to place the order a human has approved and show real positions/P&L.

Credentials live ONLY in a local file on this machine (kite_config.json,
never committed, never sent anywhere but Zerodha's own servers).

Kite access tokens expire daily - you will need to re-run the login flow
once per trading day. That's a Zerodha platform behavior, not a bug here.
"""

import json
import os
import datetime

try:
    from kiteconnect import KiteConnect
except ImportError:
    KiteConnect = None  # lets the rest of the app run before this is installed

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "kite_config.json")


def _load_config() -> dict:
    if not os.path.exists(CONFIG_PATH):
        return {}
    with open(CONFIG_PATH) as f:
        return json.load(f)


def _save_config(cfg: dict):
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


class KiteBroker:
    def __init__(self):
        self._kite = None
        self._cfg = _load_config()
        self._init_client()

    def _init_client(self):
        if KiteConnect is None:
            return
        api_key = self._cfg.get("api_key")
        if not api_key:
            return
        self._kite = KiteConnect(api_key=api_key)
        token = self._cfg.get("access_token")
        token_date = self._cfg.get("token_date")
        if token and token_date == self._today():
            self._kite.set_access_token(token)

    @staticmethod
    def _today() -> str:
        return datetime.date.today().isoformat()

    def has_credentials(self) -> bool:
        return bool(self._cfg.get("api_key") and self._cfg.get("api_secret"))

    def set_credentials(self, api_key: str, api_secret: str):
        if KiteConnect is None:
            raise RuntimeError("kiteconnect package not installed - run: pip install kiteconnect")
        self._cfg["api_key"] = api_key
        self._cfg["api_secret"] = api_secret
        self._cfg.pop("access_token", None)
        self._cfg.pop("token_date", None)
        _save_config(self._cfg)
        self._init_client()

    def login_url(self) -> str:
        if not self._kite:
            raise RuntimeError("Set your API key first")
        return self._kite.login_url()

    def generate_session(self, request_token: str) -> dict:
        if not self._kite:
            raise RuntimeError("Set your API key first")
        api_secret = self._cfg.get("api_secret")
        if not api_secret:
            raise RuntimeError("API secret not set")
        data = self._kite.generate_session(request_token, api_secret=api_secret)
        access_token = data["access_token"]
        self._kite.set_access_token(access_token)
        self._cfg["access_token"] = access_token
        self._cfg["token_date"] = self._today()
        _save_config(self._cfg)
        return data

    def is_connected(self) -> bool:
        return bool(
            self._kite
            and self._cfg.get("access_token")
            and self._cfg.get("token_date") == self._today()
        )

    def _require_connected(self):
        if not self.is_connected():
            raise RuntimeError("Broker not connected - complete the Zerodha login flow first (session expires daily).")

    def get_positions(self) -> dict:
        self._require_connected()
        return self._kite.positions()

    def get_margins(self) -> dict:
        self._require_connected()
        return self._kite.margins()

    def get_orders(self) -> list:
        self._require_connected()
        return self._kite.orders()

    def place_order(self, symbol: str, side: str, qty: int, order_type: str = "MARKET", price: float | None = None) -> str:
        """Places a real intraday (MIS) order on NSE. Returns the broker's order_id."""
        self._require_connected()
        if qty <= 0:
            raise ValueError("Quantity must be positive")
        params = dict(
            variety=self._kite.VARIETY_REGULAR,
            exchange=self._kite.EXCHANGE_NSE,
            tradingsymbol=symbol,
            transaction_type=self._kite.TRANSACTION_TYPE_BUY if side == "BUY" else self._kite.TRANSACTION_TYPE_SELL,
            quantity=int(qty),
            product=self._kite.PRODUCT_MIS,
            order_type=self._kite.ORDER_TYPE_MARKET if order_type == "MARKET" else self._kite.ORDER_TYPE_LIMIT,
        )
        if order_type == "LIMIT":
            if not price:
                raise ValueError("Limit orders require a price")
            params["price"] = round(float(price), 2)
        return self._kite.place_order(**params)


broker = KiteBroker()
