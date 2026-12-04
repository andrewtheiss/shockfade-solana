"""Run the shock-fade backtest on data/candles_1h.json and write results/.

    python scripts/run_backtest.py                       # whole file
    python scripts/run_backtest.py --split 2026-11-13    # also report before / after that UTC date
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shockfade.backtest import ExecParams, run  # noqa: E402
from shockfade.data import load_candles  # noqa: E402
from shockfade.signal import Params, detect_shocks  # noqa: E402


def ms(date: str) -> int:
    return int(datetime.fromisoformat(date).replace(tzinfo=UTC).timestamp() * 1000)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=Path("data/candles_1h.json"))
    ap.add_argument("--out", type=Path, default=Path("results"))
    ap.add_argument("--split", help="UTC date (YYYY-MM-DD): also report in-sample (before) and held-out (from)")
    ap.add_argument("--start", help="UTC date to start from (default: first shock)")
    ap.add_argument("--end", help="UTC date to stop before (default: all)")
    ap.add_argument("--summary", default="summary.json")
    args = ap.parse_args()

    series = load_candles(args.data)
    p = Params()
    shocks = detect_shocks(series, p)
    first = min(cs[0].t for cs in series.values())
    last = max(cs[-1].t for cs in series.values())
    hdr = (
        f"data: {len(series)} perps, candles {datetime.fromtimestamp(first / 1000, UTC):%Y-%m-%d} -> "
        f"{datetime.fromtimestamp(last / 1000, UTC):%Y-%m-%d %H:%M} UTC; {len(shocks)} shock signals "
        f"(z>={p.z_min}, |move| {p.move_min:.0%}-{p.move_max:.0%}, ranks {p.rank_lo}-{p.rank_hi})"
    )
    print(hdr)
    start = ms(args.start) if args.start else None
    end = ms(args.end) if args.end else None

    variants = {
        "taker, hold 24h, no stop": ExecParams(),
        "taker, hold 48h, no stop": ExecParams(hold_h=48),
        "taker, hold 24h, stop 6%": ExecParams(stop=0.06),
        "taker, hold 24h, stop 10% (the runner's disaster stop)": ExecParams(stop=0.10),
        "maker-at-close, hold 24h": ExecParams(entry="rest"),
        "taker, hold 24h, max 5 positions": ExecParams(max_positions=5),
        "taker, hold 24h, fees x2": ExecParams(taker_bps=9.0),
    }
    out: dict = {"header": hdr, "variants": {}}
    for name, x in variants.items():
        rep, _ = run(series, p, x, start_ms=start, end_ms=end, label=name, shocks=shocks)
        print(rep.line())
        out["variants"][name] = rep.as_dict()

    if args.split:
        cut = ms(args.split)
        out["split"] = {"date": args.split, "variants": {}}
        for name in (
            "taker, hold 24h, no stop",
            "maker-at-close, hold 24h",
            "taker, hold 24h, stop 6%",
            "taker, hold 24h, stop 10% (the runner's disaster stop)",
        ):
            x = variants[name]
            a, _ = run(series, p, x, start_ms=start, end_ms=cut, label=f"{name} | before {args.split}", shocks=shocks)
            b, _ = run(series, p, x, start_ms=cut, label=f"{name} | from {args.split}", shocks=shocks)
            print(a.line())
            print(b.line())
            out["split"]["variants"][name] = {"before": a.as_dict(), "from": b.as_dict()}

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / args.summary).write_text(json.dumps(out, indent=2, default=float))


if __name__ == "__main__":
    main()
