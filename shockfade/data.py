"""Public Hyperliquid market data (no API key): perp universe and hourly candles.

Only the read-only `info` endpoint is used. Weight accounting follows the venue's documented
rule for `candleSnapshot` (20 + one per 60 rows returned) and stays under a self-imposed
per-minute budget so a long pull does not hit HTTP 429.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

INFO_URL = "https://api.hyperliquid.xyz/info"
HOUR_MS = 3_600_000
DAY_MS = 86_400_000
MAX_CANDLES = 5000  # venue cap per candleSnapshot response


@dataclass(frozen=True)
class Candle:
    t: int  # open time, ms since epoch (UTC)
    o: float
    h: float
    l: float
    c: float
    nv: float  # notional volume = base volume x close


class WeightPacer:
    """Sliding one-minute weight budget."""

    def __init__(self, budget_per_min: int = 900) -> None:
        self.budget = budget_per_min
        self._events: deque[tuple[float, int]] = deque()

    def wait(self, weight: int) -> None:
        while True:
            now = time.monotonic()
            while self._events and now - self._events[0][0] >= 60:
                self._events.popleft()
            if sum(w for _, w in self._events) + weight <= self.budget:
                self._events.append((now, weight))
                return
            time.sleep(max(0.2, 60 - (now - self._events[0][0])))


def post_info(body: dict[str, Any], *, tries: int = 5, timeout: float = 30.0) -> Any:
    last: Exception | None = None
    for k in range(tries):
        try:
            req = urllib.request.Request(
                INFO_URL,
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = exc
            time.sleep(3 * (k + 1))
    raise RuntimeError(f"info request failed after {tries} tries: {body.get('type')}: {last}")


def live_perps() -> list[str]:
    """Names of all non-delisted perps, highest 24 h notional volume first."""
    meta, ctxs = post_info({"type": "metaAndAssetCtxs"})
    rows = [
        (u["name"], float(c.get("dayNtlVlm") or 0.0))
        for u, c in zip(meta["universe"], ctxs, strict=False)
        if not u.get("isDelisted")
    ]
    rows.sort(key=lambda r: -r[1])
    return [n for n, _ in rows]


def parse_candles(rows: list[dict[str, Any]], *, now_ms: int | None = None) -> list[Candle]:
    """Keep complete candles only (close time before `now_ms`), oldest first."""
    out: list[Candle] = []
    for r in rows or []:
        try:
            t = int(r["t"])
            end = int(r.get("T", t + HOUR_MS - 1))
            o, h, lo, c, v = (float(r[k]) for k in ("o", "h", "l", "c", "v"))
        except (KeyError, TypeError, ValueError):
            continue
        if (now_ms is not None and end >= now_ms) or not c > 0:
            continue
        out.append(Candle(t=t, o=o, h=h, l=lo, c=c, nv=v * c))
    out.sort(key=lambda x: x.t)
    return out


def fetch_candles(
    coin: str,
    *,
    hours: int,
    now_ms: int | None = None,
    pacer: WeightPacer | None = None,
) -> list[Candle]:
    now_ms = now_ms or int(time.time() * 1000)
    hours = min(hours, MAX_CANDLES)
    if pacer:
        pacer.wait(20 + hours // 60)
    rows = post_info(
        {
            "type": "candleSnapshot",
            "req": {
                "coin": coin,
                "interval": "1h",
                "startTime": now_ms - hours * HOUR_MS,
                "endTime": now_ms,
            },
        }
    )
    return parse_candles(rows, now_ms=now_ms)


def fetch_candles_since(
    coin: str,
    *,
    start_ms: int,
    now_ms: int | None = None,
    pacer: WeightPacer | None = None,
) -> list[Candle]:
    """Closed hourly candles opening at or after `start_ms` (incremental refresh)."""
    now_ms = now_ms or int(time.time() * 1000)
    n = max(1, min(MAX_CANDLES, (now_ms - start_ms) // HOUR_MS + 1))
    if pacer:
        pacer.wait(20 + n // 60)
    rows = post_info(
        {"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h", "startTime": start_ms, "endTime": now_ms}}
    )
    return parse_candles(rows, now_ms=now_ms)


def save_candles(path: Path, series: dict[str, list[Candle]]) -> None:
    payload = {
        coin: [[c.t, c.o, c.h, c.l, c.c, c.nv] for c in cs] for coin, cs in series.items()
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, separators=(",", ":")))


def load_candles(path: Path) -> dict[str, list[Candle]]:
    raw = json.loads(path.read_text())
    return {coin: [Candle(*row) for row in rows] for coin, rows in raw.items()}
