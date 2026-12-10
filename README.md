# ShockFade — a rules-based perps reversal bot with a Pacifica (Solana) execution adapter

> Submission to **Solana: Perps and Prediction Markets** (Trading → *bots and agents*).
>
> **Judges: start with [SUBMISSION.md](SUBMISSION.md)** — pitch, backtest proof with numbers, and the live mainnet evidence.

Perp markets overreact. When a mid-liquidity coin prints a violent hour — volume several standard deviations
above normal and a 4–8 % move — the move often partly reverses over the next day. ShockFade finds those hours
across every listed perp, fades them with a fixed-size position for 24 hours, and (new) can execute them on
**Pacifica**, a Solana perpetuals DEX, through a trade-only agent wallet. Every decision is a fixed, testable
rule; there is no model in the loop at run time.

## Status (read this first)

| | |
|---|---|
| Signal + backtest + scanner | working, tested, reproducible from public data with no keys |
| Pacifica trader: signed orders (agent wallet), TP/SL, close, positions | built; tested offline (docs signing example, mocked HTTP) **and on mainnet with real funds** ([results/mainnet_run.md](results/mainnet_run.md)) |
| Hourly runner (`scripts/run_live.py`) | built; **dry-run by default**; live requires `--live` *and* `SHOCKFADE_LIVE=1`; mainnet needs a third switch |
| Real orders on Pacifica **mainnet** | **done 2026-12-08**: 49.55 USDC deposited on-chain, agent bound, BTC open + reduce-only close filled (order ids 15571660075 / 15571661101, net -0.0127 USDC). Hourly runner live at $20/position, max 3. Evidence: [results/mainnet_run.md](results/mainnet_run.md) |
| On-chain users / volume / fees | one account (the author's); volume so far is the proof round trip plus whatever the runner trades |

`pytest -q` runs 41 tests offline (signing, order building, runner, signal, backtest).

### Provenance, stated plainly
* **Came from the author's earlier private research:** the signal definition (volume-shock z ≥ 3, 4–8 % move,
  rank band 26–80, 24 h fade) and the original 60-day study (+197 bps/trade, t 2.44, in-sample).
* **New in this repository (written for this hackathon):** the standalone point-in-time backtester and its tests,
  the independent re-test on ~200 days, the Pacifica data/trader/signing modules, the hourly runner with its
  safety layers, the testnet shake-down, the Solana-fit analysis and the docs.

## What it does

```
every closed hour, for every perp ranked 26–80 by trailing 7-day volume:
    shock   = volume z-score ≥ 3  and  4 % ≤ |close-to-close move| < 8 %
    signal  = fade it: buy a drop, sell a rise
    trade   = fixed USD notional, one position per coin, ≤ max_positions, disaster stop attached, exit 24 h later
```

Moves ≥ 8 % are skipped on purpose (news, listings, delistings). Ranks are recomputed once per UTC day from the
168 h *before* the day starts, so a coin cannot enter the band because of the shock being tested.

Signal source is Hyperliquid's public candles (deep history, ranks need the whole universe); execution venue is
Pacifica. Live, the signal is only acted on for the *tradable universe* (`shockfade/universe.py`), rebuilt every hourly cycle:
Hyperliquid perps that also have a Pacifica perp with an orderbook mode, a size the account can place (min/max order, lot and tick),
leverage headroom, a sane price vs Hyperliquid, a spread under 40 bps and enough resting depth. Anything else is logged as `signal filtered`.

## Backtest results (real output, `results/`)

Data: Hyperliquid public hourly candles for all 179 live perps, 2026-05-10 → 2026-12-04 14:00 UTC (≈ 201 days).
Fills: next-hour open as taker in and out (4.5 bps per side; a testnet account showed a 4 bps taker fee),
fixed $10k per position, ≤ 10 concurrent, one per coin. No funding, no market impact, delisted coins absent.
Source: `results/backtest_output.txt`, `results/research_window_output.txt`, `results/solana_fit_output.txt`.

| window | trades | mean / trade (net) | day-clustered t | hit | $ / day | max DD |
|---|---|---|---|---|---|---|
| **all 201 days, all coins** | 527 | +80 bps | 1.30 | 57 % | $210 | −$15.9k |
| **all 201 days, Pacifica-listed coins only** | 254 | +93 bps | 1.40 | 57 % | $117 | −$12.7k |
| 2026-09-14 → 11-12 (the original study window) | 190 | +166 bps | 1.10 | 64 % | $535 | −$9.8k |
| before 2026-11-13 | 465 | +86 bps | 1.29 | 58 % | $224 | −$15.9k |
| **from 2026-11-13 (after the thresholds were fixed)** | 62 | +38 bps | 0.23 | 53 % | $106 | −$7.2k |

How to read this, honestly:

* The edge is **positive but not statistically significant** over the full period (t ≈ 1.3). The earlier private
  study reported +197 bps per event (t 2.44) on 60 days; the same window re-run here with an independent
  implementation gives the same sign and similar size (+166 bps) but a lower t.
* The thresholds (z ≥ 3, 4–8 %, ranks 26–80) were chosen in-sample on that earlier window. The three weeks
  after they were fixed (62 trades) are positive but indistinguishable from zero.
* Stops: a 6 % stop looks better in-sample (+102 bps) and **loses** out of sample (−70 bps, 78 trades). The runner
  attaches a 10 % *disaster* stop only; it backtests at +77 bps overall (+92 before Nov 13, −28 after, t −0.15).
  No stop level here is evidence of an improvement.
* Doubling fees leaves the full-period mean at +71 bps. 97 of 201 calendar days are positive.
* The Pacifica-only run uses Hyperliquid prices as a proxy for Pacifica's; Pacifica's own books are far thinner
  than Hyperliquid's, so real slippage will be worse than modelled.

Re-run: `python scripts/pull_candles.py && python scripts/run_backtest.py --split 2026-11-13 && python scripts/solana_fit.py`.

## Why Solana, and how much of this is tradable there

* Pacifica lists 80 perps; 52 of the 179 backtested coins are among them → **353 of 859 signals (41 %)**.
* Drift (now *Velocity*) is not a target: new-account and deposit flows were suspended as of late Nov 2026.
  Jupiter Perps lists a handful of majors and its API was still marked work-in-progress.
* Port design and status: [`docs/SOLANA_PORT.md`](docs/SOLANA_PORT.md). Layers: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

### Safety layers of the runner
1. **Dry-run by default.** Orders are built, signed, locally signature-verified and logged (`state/orders.jsonl`); nothing is sent.
2. **Live needs two switches** (`--live` and `SHOCKFADE_LIVE=1`); **mainnet needs a third** (`SHOCKFADE_I_UNDERSTAND_MAINNET=1`).
3. **Agent wallet only.** The main wallet's secret key is never loaded. Orders are signed by a trade-only agent key.
4. **Caps:** `SHOCKFADE_MAX_USD` per order (refused above), `SHOCKFADE_MAX_POSITIONS`, venue minimum order size, lot-size flooring.
5. **Disaster stop attached to every entry; reduce-only closes** sized from the venue's reported position.
6. **Venue is the source of truth:** positions the runner did not open are never touched; a daily-loss halt and a kill file block new entries (exits always run).

## Running it yourself

*Testnet:* a Solana wallet (main account) with a Pacifica testnet account and test collateral, a trade-only agent
wallet bound to it (create at app.pacifica.fi/apikey), and `.env` filled with `PACIFICA_ACCOUNT`,
`PACIFICA_AGENT_KEYPAIR_PATH`, `SHOCKFADE_LIVE=1`; then `python scripts/run_live.py --once --live`.
*Small mainnet run (what was done, see [results/mainnet_run.md](results/mainnet_run.md)):*
`SHOCKFADE_I_UNDERSTAND_MAINNET=1 PACIFICA_MAIN_KEYPAIR_PATH=... python scripts/mainnet_fund.py deposit 49.55` (on-chain USDC deposit,
min 10), `SHOCKFADE_I_UNDERSTAND_MAINNET=1 PACIFICA_SECRETS_DIR=... python scripts/mainnet_proof.py` (bind agent, tiny BTC open/close),
then `.env` with `PACIFICA_API_URL=https://api.pacifica.fi/api/v1`, `SHOCKFADE_LIVE=1`, `SHOCKFADE_I_UNDERSTAND_MAINNET=1` and
`scripts/live_runner.sh start|stop|status` (hourly loop; `touch $SHOCKFADE_STATE_DIR/KILL` blocks new entries).

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pytest -q                                          # 41 tests, offline
python scripts/pull_candles.py                     # ~25 min, public data, no key -> data/candles_1h.json
python scripts/run_backtest.py --split 2026-11-13
python scripts/solana_fit.py
python scripts/testnet_shakedown.py                # read-only + dry-run order building against Pacifica testnet
python scripts/run_live.py --once --demo-signer    # full dry-run cycle with a public worthless key, no wallet
```

## Layout

```
shockfade/signal.py             rolling volume z, daily point-in-time ranks, shock filter (gap-safe)
shockfade/backtest.py           event + portfolio simulation, day-clustered t-stat
shockfade/data.py, live_data.py Hyperliquid public candles; rolling cache for the runner
shockfade/venues/signing.py     Pacifica Ed25519 signing, agent wallet, key loading
shockfade/venues/pacifica.py    REST client + trader (market order, TP/SL, close, leverage, positions)
shockfade/runner.py             one hourly cycle: venue truth -> exits -> fresh-data check -> entries
scripts/                        pull_candles, run_backtest, solana_fit, scan_now, testnet_*, mainnet_fund, mainnet_proof, run_live, live_runner.sh
tests/                          41 tests (mocked HTTP; docs signing example reproduced byte for byte)
results/                        real outputs quoted above
```

## Limits and risks

Hourly bars hide intra-hour moves, so stops and fills are optimistic. The runner enters a few minutes after the
hour rather than at the open the backtest assumes. Pacifica's books are thin and its testnet prices are synthetic.
Backtests of 200 days in one market regime are not evidence of a durable edge. Research software, not financial advice.
