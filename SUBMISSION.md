# ShockFade — submission for Solana: Perps and Prediction Markets

**One-line pitch:** a rules-based bot that fades violent hourly volume shocks in mid-liquidity perps and executes on
**Pacifica**, a Solana perps DEX — backtested on ~200 days of public data and running live on Pacifica mainnet with real funds.

Repo: https://github.com/andrewtheiss/shockfade-solana · Evidence: [`results/mainnet_run.md`](results/mainnet_run.md) ·
Backtest outputs: [`results/backtest_output.txt`](results/backtest_output.txt), [`results/solana_fit_output.txt`](results/solana_fit_output.txt)

## Problem

Mid-liquidity perps overreact. When a coin ranked 26–80 by volume prints an hour with volume several standard
deviations above normal and a 4–8 % move, part of that move often reverses over the next day. Traders who want to
take the other side need (a) an unambiguous signal, (b) a test of whether it survives fees and out-of-sample data,
and (c) a safe way to execute it on-chain. ShockFade is that pipeline, end to end.

## Strategy (`hl_shock_fade`)

```
every closed hour, for every perp ranked 26–80 by trailing 7-day volume:
    shock   = volume z-score ≥ 3  and  4 % ≤ |close-to-close move| < 8 %
    signal  = fade it: buy a drop, sell a rise
    trade   = fixed USD notional, one position per coin, ≤ max_positions, disaster stop attached, exit 24 h later
```

Moves ≥ 8 % are skipped on purpose (news, listings, delistings). Ranks are recomputed once per UTC day from the 168 h
*before* the day starts, so a coin cannot enter the band because of the shock being tested. No model runs at trade time;
every decision is a fixed, testable rule.

## Why Solana / Pacifica

* Pacifica is a Solana-native perps DEX with an Ed25519-signed REST API and **trade-only agent wallets**: the bot can
  trade without ever holding the key that controls withdrawals.
* Coverage: Pacifica lists **80 perps**; **52 of the 179** backtested coins are among them → **353 of 859 signals (41 %)**.
* The Solana program deposit, the agent bind, and real orders were all exercised on mainnet (see "Live on mainnet").

## Architecture

```
Hyperliquid public 1h candles ──► shockfade/signal.py (point-in-time ranks, volume z, shock filter)
                                         │
                                         ▼
                              shockfade/runner.py  (hourly: venue truth → exits → fresh-data check → entries)
                                         │  builds + signs orders (Ed25519), self-verifies signature
                                         ▼
                    shockfade/venues/pacifica.py ──REST──► Pacifica (Solana)   [dry-run: logged only]
```

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/SOLANA_PORT.md`](docs/SOLANA_PORT.md).

## Safety

1. **Dry-run by default.** Orders are built, signed, locally signature-verified and logged; nothing is sent.
2. **Live needs two switches** (`--live` and `SHOCKFADE_LIVE=1`); **mainnet needs a third** (`SHOCKFADE_I_UNDERSTAND_MAINNET=1`).
3. **Agent wallet only** for trading. The main wallet signs only the one-time agent bind / deposit.
4. **Caps:** max USD per order, max concurrent positions, venue minimum order size, lot-size flooring.
5. **10 % disaster stop on every entry; reduce-only closes** sized from the venue's reported position.
6. **Venue is the source of truth:** positions the runner did not open are never touched; a daily-loss halt ($30)
   and a `KILL` file block new entries (exits always run).

## Backtest proof

Source files (verbatim output): [`results/backtest_output.txt`](results/backtest_output.txt),
[`results/research_window_output.txt`](results/research_window_output.txt), [`results/solana_fit_output.txt`](results/solana_fit_output.txt),
[`results/summary.json`](results/summary.json). **Re-run on 2026-12-08: all three outputs reproduced byte-for-byte.**

Data: Hyperliquid public hourly candles for all 179 live perps, **2026-05-10 → 2026-12-04 14:00 UTC (≈ 201 days)**,
**859 shock signals**. Fills: next-hour open, taker in and out at **4.5 bps per side**; fixed **$10k per position**,
≤ 10 concurrent, one per coin. No funding, no market impact, delisted coins absent. (The live runner is sized far
smaller: $20 per position, max 3.)

| window (taker, hold 24h, no stop unless noted) | trades | mean / trade (net) | day-clustered t | hit | $ / day | Sharpe | max DD |
|---|---|---|---|---|---|---|---|
| **all 201 days, all coins** | 527 (of 859 signals) | +80 bps | +1.30 | 57 % | $210 | 2.2 | −$15,923 |
| **all 201 days, Pacifica-listed coins only** | 254 (of 353 signals) | +93 bps | +1.40 | 57 % | $117 | 2.0 | −$12,656 |
| 2026-09-14 → 11-12 (the original 60-day research window) | 190 (of 328 signals) | +166 bps | +1.10 | 64 % | $535 | 5.2 | −$9,838 |
| before 2026-11-13 | 465 (of 746 signals) | +86 bps | +1.29 | 58 % | $224 | 2.4 | −$15,923 |
| **from 2026-11-13 (after the thresholds were fixed)** | 62 (of 113 signals) | +38 bps | +0.23 | 53 % | $106 | 0.8 | −$7,203 |
| all 201 days, runner's 10 % disaster stop | 559 (of 859 signals) | +77 bps | +1.31 | 57 % | $215 | 2.2 | −$15,037 |
| all 201 days, fees ×2 | 527 | +71 bps | +1.15 | 57 % | $186 | 1.9 | −$17,372 |

Total PnL over all 201 days: **$42,190** on $10k per position (fees $4,743; 97 of 201 calendar days positive).
Pacifica-listed coins only: **$23,585**.

![Backtest equity curve](results/equity_curve.png)

*Cumulative PnL booked on each trade's exit day, $10k per position, net of fees. Generated by `python scripts/plot_equity.py`.*

**Honest read:**
* The edge is **positive but not statistically significant** over the full period (day-clustered t ≈ 1.3).
* The thresholds (z ≥ 3, 4–8 %, ranks 26–80) were chosen in-sample on the earlier 60-day window. The three weeks
  after they were fixed (62 trades) are positive (+38 bps) but indistinguishable from zero (t +0.23).
* Stops: a 6 % stop looks better in-sample (+102 bps) and loses out of sample (−70 bps, 78 trades). The runner's
  10 % disaster stop is protection, not a tuned edge.
* The Pacifica-only run uses Hyperliquid prices as a proxy; Pacifica's books are thinner, so real slippage will be
  worse than modelled.

Reproduce:

```bash
python scripts/pull_candles.py && python scripts/run_backtest.py --split 2026-11-13 && python scripts/solana_fit.py
python scripts/run_backtest.py --start 2026-09-14 --end 2026-11-13 --summary research_window.json
python scripts/plot_equity.py          # needs matplotlib
pytest -q                               # 41 tests, offline
```

## Live on mainnet (real funds, 2026-12-08)

Full log: [`results/mainnet_run.md`](results/mainnet_run.md).

| step | result |
|---|---|
| Account (public) | `GKmkMGZybHyaRxJBNbMEx8DizBadfxHhd4GwGi76i2Ls` — [Solscan](https://solscan.io/account/GKmkMGZybHyaRxJBNbMEx8DizBadfxHhd4GwGi76i2Ls) |
| On-chain deposit, 49.55 USDC | [tx 2tBNPovypk…gCX](https://solscan.io/tx/2tBNPovypkQPcWdxCcAuUeBHLzzBi8tUw9MdtRsCqn5Rc1m5eJhzfVgRFHZmonh4nxem5FspdQiTxkUtYytbwgCX) via Pacifica program `PCFA5iYgmqK6MqPhWNKg7Yv7auX7VZ4Cx7T1eJyrAMH`; credited in ~10 s |
| Agent bind | trade-only agent `GooKXG4x7SQ2vpoJjUNYoeGGPV4FGygHHHd61rwQSs7z`, signed by the main key: `success: true` |
| BTC open (agent-signed, ~$15) | order **15571660075**, 0.00031 BTC @ 47,471 |
| BTC close (agent-signed, reduce-only) | order **15571661101**, 0.00031 BTC @ 47,468 |
| Cost of round trip | fees 0.011772 USDC (4 bps taker each side) + price move −0.00093 → net **−0.012702 USDC** |
| Balance after | **49.537298 USDC**, flat |

Venue trade history: `https://api.pacifica.fi/api/v1/trades/history?account=GKmkMGZybHyaRxJBNbMEx8DizBadfxHhd4GwGi76i2Ls`
· account: `https://api.pacifica.fi/api/v1/account?account=GKmkMGZybHyaRxJBNbMEx8DizBadfxHhd4GwGi76i2Ls`

**Hourly runner:** `scripts/live_runner.sh` runs `scripts/run_live.py --loop --live` against mainnet with $20 per
position, max 3 positions, 3x leverage. Started 2026-12-08 08:46 UTC; its first live cycle ran cleanly and
opened nothing (no qualifying shock that hour). It re-checks every hour at HH:06 UTC.

## What was built during the hackathon

From the author's earlier private research: the signal definition and the original 60-day study. **New for this
hackathon:** the standalone point-in-time backtester and its tests, the independent ~200-day re-test, the Pacifica
data/signing/trading modules, the hourly runner with its safety layers, testnet tooling, the mainnet deposit +
agent bind + proof trade, the live mainnet runner, the Solana-fit analysis and the docs.

## Limitations / next steps

* Statistical significance is weak (see above); live results will be the real test.
* Pacifica mid-cap order-book depth and slippage are untested beyond the BTC proof trade.
* Traction today: one account (the author's).
