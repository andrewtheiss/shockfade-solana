# Architecture

```
                public venue data (no key)
 Hyperliquid info API  ──►  shockfade/data.py       hourly candles, weight-paced pull, JSON cache
                                   │
                                   ▼
                          shockfade/signal.py       rolling volume z-score, point-in-time daily ranks,
                                   │                shock filter (z, |move|, rank band, side)
                     ┌─────────────┴──────────────┐
                     ▼                            ▼
          shockfade/backtest.py          scripts/scan_now.py
          event + portfolio sim           live read-only scanner
          (fees, caps, stops, splits)     (latest closed hour)
                     │
                     ▼
          scripts/run_backtest.py ──► results/summary.json
```

* **Signal** is pure: a function of closed candles only. The same `detect_shocks` is used by the backtest
  and the live scanner, so what is tested is what would trade.
* **Backtest** books each signal as a trade with an explicit, simple fill model (see the module docstring),
  then applies a portfolio layer: fixed notional, one position per coin, max concurrent positions.
* **Venue adapter (not in this repo yet)** would sit after the signal: `open(symbol, side, notional)` and
  `close(symbol)`. See `SOLANA_PORT.md`.

Design choices worth knowing:

1. Hourly bars, 24 h hold. At this horizon fees (about 9 bps round trip as taker) are small against the
   targeted move, which is why the strategy is not a latency game and can be run from a laptop.
2. Ranks are recomputed once per UTC day from the 168 h before the day starts, so a coin cannot enter the
   band because of the shock being tested.
3. Moves of 8 % or more are skipped on purpose: they are usually news, listings or delistings.
4. No parameter in this repo was fitted by the code here; the thresholds are the ones the original research
   chose in-sample. Treat out-of-sample results (`results/`) as the honest number.
