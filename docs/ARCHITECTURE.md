# Architecture

```
 Hyperliquid public info API (no key)                       Pacifica REST (testnet / mainnet)
        │ hourly candles, all perps                              ▲ GET /info, /info/prices, /account, /positions
        ▼                                                        │ POST /orders/create_market, /positions/tpsl,
 shockfade/data.py ─► live_data.py (rolling cache)               │      /account/leverage   (signed, dry-run by default)
        │                                                        │
        ▼                                                        │
 shockfade/signal.py  rolling z, daily ranks, shock filter       │
        │                                                        │
   ┌────┴───────────────────────┐                  shockfade/venues/pacifica.py  client + trader
   ▼                            ▼                                ▲   uses
 backtest.py               runner.py  ──────────────────────────┘   venues/signing.py (Ed25519, agent wallet)
 (event + portfolio sim)   one hourly cycle
   │                            │
   ▼                            ▼
 results/*.txt           state/state.json, state/orders.jsonl (git-ignored)
```

## Modules

* `signal.py` — pure function of closed candles. Used unchanged by the backtest, the scanner and the runner, so what
  is tested is what trades. Guards against gaps in the hourly series (a missing hour invalidates the baseline window
  or the event instead of silently shifting the index).
* `backtest.py` — explicit fill model (see docstring): taker at next open, or maker at the shock close if the next
  candle trades through; optional stop on hourly closes; portfolio layer with one position per coin and a cap.
* `venues/signing.py` — implements Pacifica's documented recipe exactly (canonical sorted compact JSON of
  `{type, timestamp, expiry_window, data}`, Ed25519, base58). `account` is the main wallet's public key; the agent
  key signs and its public key goes in `agent_wallet`. A test reproduces the docs' example message byte for byte.
* `venues/pacifica.py` — `PacificaClient` (reads, injectable HTTP transport) and `PacificaTrader` (order building from
  a USD notional, lot/tick rounding, size caps, local signature self-check before anything is sent, dry-run flag).
* `runner.py` — one cycle: read venue positions (source of truth) → time exits → freshness check on the signal data →
  entries with idempotency (a signal is acted on once) → state/log. Halts: kill file, daily-loss limit (entries only).

## Design choices

1. Hourly bars and a 24 h hold: fees (~9 bps round trip) are small against the targeted move, so this is not a
   latency game; a laptop can run it.
2. Ranks are computed at the UTC day start from the 168 h before it; moves ≥ 8 % are skipped.
3. Signal data from Hyperliquid, execution on Pacifica: Hyperliquid has the deep history and the whole-universe
   volume ranking the signal needs; Pacifica has the Solana liquidity. Computing the signal from Pacifica's own
   candles would change ranks and z-scores (its volume is a fraction of Hyperliquid's) and is not done.
4. No parameter in this repo is fitted by the code here; thresholds are inherited from the earlier study, which
   chose them in-sample. Out-of-sample results are in `results/`.
