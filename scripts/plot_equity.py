"""Equity curve of the backtest (daily PnL booked on exit day, $10k per position) -> results/equity_curve.png.

    python scripts/plot_equity.py
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shockfade.backtest import DAY_MS, ExecParams, run  # noqa: E402
from shockfade.data import load_candles  # noqa: E402
from shockfade.signal import Params, detect_shocks  # noqa: E402
from shockfade.venues.pacifica import perp_symbols  # noqa: E402

SPLIT = datetime(2026, 11, 13, tzinfo=UTC)


def daily_curve(trades):
    d0 = min(t.t_exit for t in trades) // DAY_MS
    d1 = max(t.t_exit for t in trades) // DAY_MS
    daily = np.zeros(d1 - d0 + 1)
    for t in trades:
        daily[t.t_exit // DAY_MS - d0] += t.pnl
    dates = [datetime.fromtimestamp(d * DAY_MS / 1000, UTC) for d in range(d0, d1 + 1)]
    return dates, np.cumsum(daily)


def main() -> None:
    series = load_candles(ROOT / "data" / "candles_1h.json")
    p = Params()
    shocks = detect_shocks(series, p)
    listed = perp_symbols()
    variants = [
        ("taker, hold 24h, no stop: all coins", shocks, ExecParams()),
        ("same, Pacifica-listed coins only", [s for s in shocks if s.coin in listed], ExecParams()),
        ("same, all coins, runner's 10% disaster stop", shocks, ExecParams(stop=0.10)),
    ]
    fig, ax = plt.subplots(figsize=(10, 5.5), dpi=150)
    for label, sh, x in variants:
        rep, trades = run(series, p, x, shocks=sh, label=label)
        dates, cum = daily_curve(trades)
        ax.plot(dates, cum, label=f"{label}  ({rep.n_trades} trades, ${rep.total_pnl:,.0f})", linewidth=1.8)
        print(rep.line())
    ax.axvline(SPLIT, color="grey", linestyle="--", linewidth=1)
    ax.text(SPLIT + timedelta(hours=12), ax.get_ylim()[1] * 0.97, "2026-11-13\nthresholds fixed\nbefore this date", va="top", fontsize=8, color="dimgrey")
    ax.axhline(0, color="black", linewidth=0.6)
    ax.set_title("ShockFade backtest: cumulative PnL, $10k per position, net of 4.5 bps/side taker fees")
    ax.set_ylabel("cumulative PnL (USD)")
    ax.legend(loc="upper left", fontsize=8)
    fig.autofmt_xdate()
    fig.tight_layout()
    out = ROOT / "results" / "equity_curve.png"
    fig.savefig(out)
    print("wrote", out)


if __name__ == "__main__":
    main()
