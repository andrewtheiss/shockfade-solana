# Porting ShockFade to Solana (scope, not yet built)

## Venue choice (checked 2026-12-04)

| venue | fit | notes |
|---|---|---|
| **Pacifica** | best | 80 perps listed (incl. many mid-caps the strategy trades: PENGU, kBONK, MON, ZRO, STRK, VIRTUAL, JUP, ...), `GET /kline?interval=1h`, signed REST orders (`create_market`, with TP/SL), mainnet + testnet, builder codes. Docs: docs.pacifica.fi |
| Flash Trade v2 | possible | REST + WS, no API key, server-built *unsigned* Solana transactions you sign and submit; fewer markets, pool-based |
| Jupiter Perps | poor | few majors, API "work in progress" |
| Drift / Velocity | no | Drift paused after the April 2026 exploit; successor Velocity had new accounts and deposits disabled as of 2026-11-26 |

## Minimal adapter (the whole port)

1. `shockfade/venues/pacifica.py` already reads markets and 1h candles. Add `PacificaTrader`:
   * `open(symbol, side, usd)` → `POST /orders/create_market` with `slippage_percent`, optional `stop_loss`
   * `close(symbol)` → reduce-only market order
   * `positions()` / `balance()` → reconcile against the venue on every cycle (venue is the source of truth)
   * signing per Pacifica's scheme: compact, key-sorted JSON of `{timestamp, expiry_window, type, data}`, Ed25519
     with a Solana keypair, base58 signature. Use an **agent wallet** with trade-only rights; never the main key.
2. `shockfade/runner.py`: every hour at HH:00:30 UTC → pull the latest candles of the tradable universe →
   `latest_shocks` → size (fixed USD, venue min order size) → open; close positions at +24 h.
3. Universe: use the signal on Pacifica's *own* candles for ranks/z (its volume is a fraction of Hyperliquid's,
   so ranks and z-scores must be recomputed locally), or keep Hyperliquid as the signal source and Pacifica as the
   execution venue. The second is faster to ship; the first is cleaner. Decide before building.
4. Safety: testnet first; hard caps (max positions, max USD per position, daily loss halt); kill file; dry-run flag.

## What would make it a credible *hackathon* entry (the judging brief is real, on-chain usage)

* A funded wallet trading small size on mainnet from the first days, with the wallet address public and a
  dashboard (positions, P&L, every signal and every order) read from the venue.
* A short demo: scanner → verdict → on-chain order → close.
* Honest framing of the backtest (see README) rather than headline P&L.

Estimated effort: adapter + runner + testnet shake-down ≈ 1.5–2 days; dashboard ≈ 1 day. Deadline in this brief:
Tue 8 Dec 2026, 4:00 pm ET = Wed 9 Dec, 5:00 am Manila.
