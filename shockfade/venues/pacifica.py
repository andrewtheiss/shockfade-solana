"""Pacifica (Solana perpetuals DEX): market data, account reads and a rules-driven trader.

Docs (REST base: mainnet https://api.pacifica.fi/api/v1, testnet https://test-api.pacifica.fi/api/v1):
* Market info      https://docs.pacifica.fi/api-documentation/api/rest-api/markets/get-market-info      GET /info
* Prices           https://docs.pacifica.fi/api-documentation/api/rest-api/markets/get-prices           GET /info/prices
* Candles          https://docs.pacifica.fi/api-documentation/api/rest-api/markets/get-candle-data      GET /kline
* Account info     https://docs.pacifica.fi/api-documentation/api/rest-api/account/get-account-info     GET /account
* Positions        https://docs.pacifica.fi/api-documentation/api/rest-api/account/get-positions        GET /positions
* Open orders      https://docs.pacifica.fi/api-documentation/api/rest-api/orders/get-open-orders       GET /orders
* Market order     https://docs.pacifica.fi/api-documentation/api/rest-api/orders/create-market-order   POST /orders/create_market
* Position TP/SL   https://docs.pacifica.fi/api-documentation/api/rest-api/orders/create-position-tp-sl POST /positions/tpsl
* Leverage         https://docs.pacifica.fi/api-documentation/api/rest-api/account/update-leverage      POST /account/leverage
* Signing          https://docs.pacifica.fi/api-documentation/api/signing  (see signing.py)

Safety model
* ``dry_run=True`` (the default everywhere) builds and signs every order exactly as it would be sent, self-verifies
  the signature locally, records it, and sends NOTHING. Reads still go to the network.
* Orders are only ever signed by an agent wallet (``AgentSigner``): the main wallet's secret key is never loaded.
* Position size is derived from a USD notional, floored to the market's lot size, and refused below the
  market's minimum order size or above ``max_usd``.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from typing import Any

from ..data import Candle, parse_candles
from .signing import AgentSigner, canonical_message, verify

MAINNET = "https://api.pacifica.fi/api/v1"
TESTNET = "https://test-api.pacifica.fi/api/v1"

Transport = Callable[[str, str, dict[str, Any] | None], tuple[int, Any]]
"""(method, url, json_body) -> (http_status, parsed_json). Injected in tests; urllib in production."""


class PacificaError(RuntimeError):
    pass


def urllib_transport(timeout: float = 30.0) -> Transport:
    def call(method: str, url: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"User-Agent": "shockfade/0.2", "Accept": "*/*"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode(errors="replace")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"error": raw[:500]}

    return call


@dataclass(frozen=True)
class Market:
    symbol: str
    tick_size: Decimal
    lot_size: Decimal
    min_order_size: Decimal  # USD notional
    max_order_size: Decimal  # USD notional
    max_leverage: int
    isolated_only: bool
    instrument_type: str
    execution_modes: tuple[str, ...] | None = None

    @classmethod
    def from_info(cls, row: dict[str, Any]) -> Market:
        return cls(
            symbol=row["symbol"],
            tick_size=Decimal(str(row["tick_size"])),
            lot_size=Decimal(str(row["lot_size"])),
            min_order_size=Decimal(str(row.get("min_order_size", "10"))),
            max_order_size=Decimal(str(row.get("max_order_size", "0"))),
            max_leverage=int(row.get("max_leverage", 1)),
            isolated_only=bool(row.get("isolated_only", False)),
            instrument_type=row.get("instrument_type", "perpetual"),
            execution_modes=tuple(row["execution_modes"]) if row.get("execution_modes") else None,
        )


@dataclass(frozen=True)
class Position:
    symbol: str
    side: str  # "bid" long | "ask" short
    amount: Decimal
    entry_price: Decimal
    isolated: bool
    created_at: int


def fmt(x: Decimal) -> str:
    """Plain decimal string (never scientific notation), as the API expects."""
    s = format(x.normalize(), "f")
    return s


def floor_to(x: Decimal, step: Decimal) -> Decimal:
    return (x / step).to_integral_value(ROUND_DOWN) * step


def round_price(x: Decimal, tick: Decimal, *, up: bool) -> Decimal:
    return (x / tick).to_integral_value(ROUND_UP if up else ROUND_DOWN) * tick


@dataclass
class SentOrder:
    """What the trader built: kept for the run log. ``sent`` is False in dry-run."""

    op: str
    path: str
    body: dict[str, Any]
    message: str
    signature_ok: bool
    sent: bool
    response: Any = None


class PacificaClient:
    """Thin REST client. Public data and account reads need no key."""

    def __init__(self, base_url: str = TESTNET, transport: Transport | None = None) -> None:
        self.base = base_url.rstrip("/")
        self.http = transport or urllib_transport()

    # ---- plumbing -------------------------------------------------------
    def get(self, path: str, **query: Any) -> Any:
        qs = "&".join(f"{k}={v}" for k, v in query.items() if v is not None)
        status, body = self.http("GET", f"{self.base}{path}" + (f"?{qs}" if qs else ""), None)
        if status != 200 or (isinstance(body, dict) and body.get("success") is False):
            raise PacificaError(f"GET {path} -> {status}: {str(body)[:300]}")
        return body["data"] if isinstance(body, dict) and "data" in body else body

    def post(self, path: str, body: dict[str, Any]) -> Any:
        status, resp = self.http("POST", f"{self.base}{path}", body)
        if status != 200:
            raise PacificaError(f"POST {path} -> {status}: {str(resp)[:300]}")
        return resp

    # ---- market data (public) ------------------------------------------
    def markets(self) -> dict[str, Market]:
        return {m["symbol"]: Market.from_info(m) for m in self.get("/info")}

    def perp_symbols(self) -> set[str]:
        return {s for s, m in self.markets().items() if m.instrument_type == "perpetual"}

    def prices(self) -> dict[str, dict[str, Any]]:
        return {p["symbol"]: p for p in self.get("/info/prices")}

    def book(self, symbol: str) -> dict[str, Any]:
        """Top-of-book snapshot: {"s": symbol, "l": [bids, asks]}, each level {"p": price, "a": amount, "n": orders}."""
        return self.get("/book", symbol=symbol)

    def candles_1h(self, symbol: str, start_ms: int, end_ms: int | None = None) -> list[Candle]:
        return parse_candles(self.get("/kline", symbol=symbol, interval="1h", start_time=start_ms, end_time=end_ms))

    # ---- account (public reads by address) ------------------------------
    def account(self, address: str) -> dict[str, Any]:
        return self.get("/account", account=address)

    def positions(self, address: str) -> list[Position]:
        return [
            Position(
                symbol=p["symbol"],
                side=p["side"],
                amount=Decimal(p["amount"]),
                entry_price=Decimal(p["entry_price"]),
                isolated=bool(p.get("isolated", False)),
                created_at=int(p.get("created_at", 0)),
            )
            for p in self.get("/positions", account=address)
        ]

    def open_orders(self, address: str) -> list[dict[str, Any]]:
        return self.get("/orders", account=address)


@dataclass
class PacificaTrader:
    """Opens and closes positions for the strategy. Venue state is the source of truth for positions."""

    client: PacificaClient
    signer: AgentSigner
    dry_run: bool = True
    slippage_percent: str = "0.5"
    max_usd: Decimal = Decimal("50")
    expiry_window_ms: int = 5_000
    log: list[SentOrder] = field(default_factory=list)
    _markets: dict[str, Market] | None = field(default=None, repr=False)

    # ---- helpers ---------------------------------------------------------
    def market(self, symbol: str) -> Market:
        if self._markets is None:
            self._markets = self.client.markets()
        try:
            return self._markets[symbol]
        except KeyError:
            raise PacificaError(f"{symbol} is not listed on this Pacifica network") from None

    def amount_for(self, symbol: str, usd: Decimal, ref_price: Decimal) -> Decimal:
        m = self.market(symbol)
        if usd > self.max_usd:
            raise PacificaError(f"{usd} USD exceeds the max_usd cap of {self.max_usd}")
        amt = floor_to(usd / ref_price, m.lot_size)
        if amt <= 0 or amt * ref_price < m.min_order_size:
            raise PacificaError(f"{symbol}: {usd} USD is below the market minimum order size ({m.min_order_size} USD)")
        if m.max_order_size and amt * ref_price > m.max_order_size:
            raise PacificaError(f"{symbol}: order above the market maximum order size")
        return amt

    def _submit(self, op: str, path: str, data: dict[str, Any]) -> SentOrder:
        body = self.signer.sign(op, data, expiry_window_ms=self.expiry_window_ms)
        message = canonical_message(op, body["timestamp"], body["expiry_window"], data)
        ok = verify(self.signer.public_key, message, body["signature"])
        if not ok:  # would mean a bug in the signing path; never send
            raise PacificaError("self-check failed: signature does not verify against its own message")
        rec = SentOrder(op=op, path=path, body=body, message=message, signature_ok=ok, sent=False)
        if not self.dry_run:
            rec.response = self.client.post(path, body)
            rec.sent = True
        self.log.append(rec)
        return rec

    # ---- operations ------------------------------------------------------
    def set_leverage(self, symbol: str, leverage: int) -> SentOrder:
        m = self.market(symbol)
        if not 1 <= leverage <= m.max_leverage:
            raise PacificaError(f"leverage {leverage} outside 1..{m.max_leverage} for {symbol}")
        return self._submit("update_leverage", "/account/leverage", {"symbol": symbol, "leverage": leverage})

    def open_market(
        self,
        symbol: str,
        side: str,  # "buy" | "sell"
        usd: Decimal,
        ref_price: Decimal,
        *,
        stop_loss_pct: Decimal | None = None,
        take_profit_pct: Decimal | None = None,
    ) -> SentOrder:
        """Market order with an optional attached disaster stop / take profit (docs: create_market_order)."""
        if side not in ("buy", "sell"):
            raise ValueError("side must be 'buy' or 'sell'")
        m = self.market(symbol)
        long = side == "buy"
        data: dict[str, Any] = {
            "symbol": symbol,
            "reduce_only": False,
            "amount": fmt(self.amount_for(symbol, usd, ref_price)),
            "side": "bid" if long else "ask",
            "slippage_percent": self.slippage_percent,
            "client_order_id": str(uuid.uuid4()),
        }
        if stop_loss_pct:
            px = ref_price * (1 - stop_loss_pct if long else 1 + stop_loss_pct)
            data["stop_loss"] = {"stop_price": fmt(round_price(px, m.tick_size, up=not long)), "trigger_price_type": "mark_price"}
        if take_profit_pct:
            px = ref_price * (1 + take_profit_pct if long else 1 - take_profit_pct)
            data["take_profit"] = {"stop_price": fmt(round_price(px, m.tick_size, up=long)), "trigger_price_type": "mark_price"}
        return self._submit("create_market_order", "/orders/create_market", data)

    def close_position(self, position: Position) -> SentOrder:
        """Reduce-only market order on the opposite side for the full venue-reported size."""
        data = {
            "symbol": position.symbol,
            "reduce_only": True,
            "amount": fmt(position.amount),
            "side": "ask" if position.side == "bid" else "bid",
            "slippage_percent": self.slippage_percent,
            "client_order_id": str(uuid.uuid4()),
        }
        return self._submit("create_market_order", "/orders/create_market", data)

    def set_position_tpsl(
        self, symbol: str, position_side: str, *, stop_price: Decimal | None = None, take_price: Decimal | None = None
    ) -> SentOrder:
        """Attach TP/SL to an existing position (docs: set_position_tpsl). `position_side` is bid/ask of the position."""
        if stop_price is None and take_price is None:
            raise ValueError("give a stop and/or a take-profit price")
        m = self.market(symbol)
        data: dict[str, Any] = {"symbol": symbol, "side": position_side}
        if stop_price is not None:
            data["stop_loss"] = {
                "stop_price": fmt(round_price(stop_price, m.tick_size, up=position_side == "ask")),
                "trigger_price_type": "mark_price",
            }
        if take_price is not None:
            data["take_profit"] = {
                "stop_price": fmt(round_price(take_price, m.tick_size, up=position_side == "bid")),
                "trigger_price_type": "mark_price",
            }
        return self._submit("set_position_tpsl", "/positions/tpsl", data)


# ---- backwards-compatible module-level helpers (used by scripts/solana_fit.py) ----
def perp_symbols(base_url: str = MAINNET) -> set[str]:
    return PacificaClient(base_url).perp_symbols()
