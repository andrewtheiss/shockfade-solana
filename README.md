# ShockFade — a rules-based perps reversal bot, scoped for Solana

> Submission to **Solana: Perps and Prediction Markets** (Trading → *bots and agents*).

Perp markets overreact. When a mid-liquidity coin prints a violent hour — volume several standard deviations
above normal and a 4–8 % move — the move often partly reverses over the next day. ShockFade finds those hours
across every listed perp and fades them with a fixed-size position for 24 hours. Every decision is a fixed,
testable rule; there is no discretionary or model-in-the-loop step at run time.

This repository contains the full, runnable stack: signal, honest backtest, live scanner, and a measurement of how much of the strategy is tradable on Solana today.
**It does not yet place orders on a Solana venue** — see [Status](#status-read-this-first).

## Status (read this first)

| | |
|---|---|
| Signal + backtest + scanner | working, tested (`pytest`: 8 tests), reproducible from public data with no keys |
| Solana market data (Pacifica) | working, read-only |
| Solana order execution (Pacifica) | **not built yet**; scoped in [`docs/SOLANA_PORT.md`](docs/SOLANA_PORT.md) |
| On-chain users / volume / fees | **none yet** — nothing here claims any |

Provenance, stated plainly: the signal definition and the original 60-day study come from the author's earlier
private research. Everything else in this repo — the standalone backtester, the day-point-in-time ranking, the
Pacifica data adapter, the Solana-fit analysis, the tests and the docs — was written for
this hackathon.

## What it does

```
every closed hour, for every perp ranked 26–80 by trailing 7-day volume:
    shock   = volume z-score ≥ 3  and  4 % ≤ |close-to-close move| < 8 %
    signal  = fade it: buy a drop, sell a rise
    trade   = fixed notional, one position per coin, ≤ 10 at once, exit 24 h later
```

Moves ≥ 8 % are skipped on purpose (news, listings, delistings). Ranks are recomputed once per UTC day from the
168 h *before* the day starts, so a coin cannot enter the band because of the shock being tested.

## Backtest results (real output, `results/`)

Data: Hyperliquid public hourly candles for all 179 live perps, 2026-05-10 → 2026-12-04 14:00 UTC (≈ 201 days).
Fills: next-hour open as taker in and out (4.5 bps per side), fixed $10k per position, ≤ 10 concurrent, one per
coin. No funding, no market impact, delisted coins absent. Full output: `results/backtest_output.txt`.

| window | trades | mean / trade (net) | day-clustered t | hit | $ / day | max DD |
|---|---|---|---|---|---|---|
| **all 201 days** | 527 | +80 bps | 1.30 | 57 % | $210 | −$15.9k |
| 2026-09-14 → 11-12 (the original study window) | 190 | +166 bps | 1.10 | 64 % | $535 | −$9.8k |
| before 2026-11-13 | 465 | +86 bps | 1.29 | 58 % | $224 | −$15.9k |
| **from 2026-11-13 (after the thresholds were fixed)** | 62 | +38 bps | 0.23 | 53 % | $106 | −$7.2k |

How to read this, honestly:

* The edge is **positive but not statistically significant** over the full period (t ≈ 1.3). The earlier private
  study reported +197 bps per event (t 2.44) on 60 days; the same window re-run here with an independent
  implementation gives the same sign and similar size (+166 bps) but a lower t, partly because positions are
  capped and one-per-coin.
* The thresholds (z ≥ 3, 4–8 %, ranks 26–80) were chosen in-sample on that earlier window. The three weeks
  after they were fixed (62 trades) are positive but statistically indistinguishable from zero.
* A 6 % stop looks better in-sample (+102 bps) and **loses** out of sample (−70 bps, 78 trades). Do not read the
  stop variant as an improvement. Doubling fees leaves the full-period mean at +71 bps.
* Month-level P&L is lumpy; 97 of 201 calendar days are positive.

Re-run: `python scripts/pull_candles.py && python scripts/run_backtest.py --split 2026-11-13`.

## Why Solana, and how much of this is tradable there

Hyperliquid is only the *data source* for the research. The brief asks for products on Solana, and the venue
most similar to the strategy's universe is **Pacifica** (Solana perps DEX: 80 perps listed, hourly candles API,
orders signed with a Solana keypair, testnet). `scripts/solana_fit.py` measures the overlap (`results/solana_fit.json`):

* 52 of the 179 backtested coins are listed on Pacifica; **353 of 859 signals (41 %)** fall on them.
* Backtest restricted to those coins (Hyperliquid prices as proxy): 254 trades, **+93 bps, t 1.40**, $117/day.

Drift (now *Velocity*) is not a target: its new-account and deposit flows were suspended as of late Nov 2026.
Jupiter Perps lists only a handful of majors, which the strategy excludes by design. The port plan —
signal feed → Pacifica order adapter → position reconciler → dashboard — is in
[`docs/SOLANA_PORT.md`](docs/SOLANA_PORT.md).

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pytest -q                                    # 8 tests, offline
python scripts/pull_candles.py               # ~20 min, public data, no key; writes data/candles_1h.json
python scripts/run_backtest.py --split 2026-11-13
python scripts/solana_fit.py                 # how much is tradable on Pacifica
python scripts/scan_now.py                   # live read-only scan, no key
```

No secrets are needed for anything in this repository (`.env.example`).

## Layout

```
shockfade/signal.py       rolling volume z, daily point-in-time ranks, shock filter
shockfade/backtest.py     event + portfolio simulation, day-clustered t-stat
shockfade/data.py         Hyperliquid public candles, weight-paced
shockfade/venues/pacifica.py   Solana venue, read-only data
scripts/                  pull_candles, run_backtest, scan_now, solana_fit
results/                  real outputs quoted above
docs/                     ARCHITECTURE.md, SOLANA_PORT.md
```

## Limits and risks

Hourly bars hide intra-hour moves, so stops and fills are optimistic. Mid-cap perps are thin: the model assumes
fills at the open with 4.5 bps taker fees and no impact, which will not hold at larger size. Backtests of 200 days
in one market regime are not evidence of a durable edge. This is research software, not financial advice.
