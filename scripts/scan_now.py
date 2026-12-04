"""Read-only live scan: which perps just printed a qualifying volume shock on the latest closed hour?

Needs no key and places no orders. Pulls ~15 days of candles for every live perp (paced).

    python scripts/scan_now.py
"""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shockfade.data import WeightPacer, fetch_candles, live_perps  # noqa: E402
from shockfade.signal import Params, latest_shocks  # noqa: E402

HOURS = 24 * 8 + 24  # 168 h baseline + 168 h rank window (the rank uses the day-start window) + margin


def main() -> None:
    p = Params()
    now_ms = int(time.time() * 1000)
    pacer = WeightPacer(900)
    series = {}
    for coin in live_perps():
        cs = fetch_candles(coin, hours=HOURS + 168, now_ms=now_ms, pacer=pacer)
        if cs:
            series[coin] = cs
    hits = latest_shocks(series, p)
    newest = max(cs[-1].t for cs in series.values())
    print(f"latest closed hour: {datetime.fromtimestamp(newest / 1000, UTC):%Y-%m-%d %H:00} UTC; {len(hits)} signal(s)")
    for s in hits:
        print(f"  {s.side.upper():4s} {s.coin:10s} rank {s.rank:3d} move {s.r0:+.1%} z {s.z:.1f} close {s.close}")


if __name__ == "__main__":
    main()
