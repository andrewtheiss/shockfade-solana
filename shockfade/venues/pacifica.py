"""Pacifica (Solana perpetuals DEX): read-only market data, used to measure how much of the strategy's
universe is tradable on Solana. Public endpoints, no key. Order placement is NOT implemented here; the
scope is in docs/SOLANA_PORT.md.

Docs: https://docs.pacifica.fi/api-documentation/api  (REST base https://api.pacifica.fi/api/v1)
"""

from __future__ import annotations

import json
import urllib.request

from ..data import Candle, parse_candles

BASE = "https://api.pacifica.fi/api/v1"


def _get(path: str, timeout: float = 30.0):
    req = urllib.request.Request(BASE + path, headers={"User-Agent": "shockfade/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def markets() -> list[dict]:
    """Listed markets (``symbol``, ``max_leverage``, ``funding_rate``, ``instrument_type`` ...)."""
    body = _get("/info")
    return body["data"] if isinstance(body, dict) and "data" in body else body


def perp_symbols() -> set[str]:
    return {m["symbol"] for m in markets() if m.get("instrument_type", "perpetual") == "perpetual"}


def candles_1h(symbol: str, start_ms: int, end_ms: int | None = None) -> list[Candle]:
    q = f"/kline?symbol={symbol}&interval=1h&start_time={start_ms}" + (f"&end_time={end_ms}" if end_ms else "")
    body = _get(q)
    return parse_candles(body.get("data") or [])
