"""Rolling local cache of hourly candles for the live runner (signal source: Hyperliquid public candles).

First call pulls ~15 days for every live perp (about 5 minutes under the request-weight budget); later calls fetch
only the hours since the last cached candle for each coin (one small request per coin).
"""

from __future__ import annotations

import time
from pathlib import Path

from .data import (
    HOUR_MS,
    Candle,
    WeightPacer,
    fetch_candles_since,
    live_perps,
    load_candles,
    save_candles,
)

KEEP_HOURS = 24 * 15  # 168 h rank window + up to 24 h day offset + 168 h baseline + margin


def refresh(cache: Path, now_ms: int | None = None, budget: int = 1000) -> dict[str, list[Candle]]:
    now_ms = now_ms or int(time.time() * 1000)
    series = load_candles(cache) if cache.exists() else {}
    pacer = WeightPacer(budget)
    for coin in live_perps():
        have = series.get(coin, [])
        start = have[-1].t + HOUR_MS if have else now_ms - KEEP_HOURS * HOUR_MS
        new = fetch_candles_since(coin, start_ms=start, now_ms=now_ms, pacer=pacer) if start < now_ms else []
        by_t = {c.t: c for c in have}
        by_t.update({c.t: c for c in new})
        merged = [by_t[t] for t in sorted(by_t)][-KEEP_HOURS:]
        if merged:
            series[coin] = merged
    save_candles(cache, series)
    return series
