"""How much of the strategy's historical trading could have been done on Pacifica (Solana)?

Compares every backtested trade's coin with Pacifica's live perp list and re-runs the backtest on the
tradable subset (Hyperliquid candles as the price proxy; Pacifica's own history is too short to backtest on).

    python scripts/solana_fit.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shockfade.backtest import ExecParams, run  # noqa: E402
from shockfade.data import load_candles  # noqa: E402
from shockfade.signal import Params, detect_shocks  # noqa: E402
from shockfade.venues.pacifica import perp_symbols  # noqa: E402


def main() -> None:
    series = load_candles(Path("data/candles_1h.json"))
    listed = perp_symbols()
    p, x = Params(), ExecParams()
    shocks = detect_shocks(series, p)
    on = [s for s in shocks if s.coin in listed]
    rep_all, tr_all = run(series, p, x, shocks=shocks, label="all HL signals")
    rep_sol, tr_sol = run(series, p, x, shocks=on, label="signals on Pacifica-listed coins")
    cover_events = len(on) / len(shocks)
    cover_trades = sum(1 for t in tr_all if t.coin in listed) / len(tr_all)
    print(f"Pacifica lists {len(listed)} perps; Hyperliquid universe in file: {len(series)} coins; overlap {len(set(series) & listed)}")
    print(f"signals on Pacifica-listed coins: {len(on)}/{len(shocks)} ({cover_events:.0%}); of taken trades: {cover_trades:.0%}")
    print(rep_all.line())
    print(rep_sol.line())
    top = {}
    for t in tr_sol:
        top[t.coin] = top.get(t.coin, 0) + 1
    print("most frequent tradable coins:", sorted(top.items(), key=lambda kv: -kv[1])[:12])
    Path("results").mkdir(exist_ok=True)
    Path("results/solana_fit.json").write_text(json.dumps({
        "pacifica_perps": len(listed), "overlap_coins": len(set(series) & listed),
        "signals_total": len(shocks), "signals_on_pacifica": len(on),
        "all": rep_all.as_dict(), "pacifica_subset": rep_sol.as_dict(),
    }, indent=2, default=float))


if __name__ == "__main__":
    main()
