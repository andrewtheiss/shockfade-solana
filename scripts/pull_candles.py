"""Download hourly candles for every live Hyperliquid perp into data/candles_1h.json.

    python scripts/pull_candles.py --hours 5000      # ~208 days, the venue maximum
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shockfade.data import WeightPacer, fetch_candles, live_perps, save_candles  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--hours", type=int, default=5000)
    ap.add_argument("--out", type=Path, default=Path("data/candles_1h.json"))
    ap.add_argument("--budget", type=int, default=900, help="request weight per minute")
    args = ap.parse_args()

    coins = live_perps()
    now_ms = int(time.time() * 1000)
    pacer = WeightPacer(args.budget)
    series = {}
    for i, coin in enumerate(coins, 1):
        cs = fetch_candles(coin, hours=args.hours, now_ms=now_ms, pacer=pacer)
        if cs:
            series[coin] = cs
        print(f"[{i}/{len(coins)}] {coin}: {len(cs)} candles", flush=True)
    save_candles(args.out, series)
    print(f"wrote {args.out} ({len(series)} coins)")


if __name__ == "__main__":
    main()
