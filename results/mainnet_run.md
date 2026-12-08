# Pacifica MAINNET run (real funds)

Everything below happened on Pacifica **mainnet** (Solana mainnet-beta) with the author's own small account.
Public addresses only; no keys are in this repository.

* Account (main wallet, public): `GKmkMGZybHyaRxJBNbMEx8DizBadfxHhd4GwGi76i2Ls` ([Solscan](https://solscan.io/account/GKmkMGZybHyaRxJBNbMEx8DizBadfxHhd4GwGi76i2Ls))
* Trade-only agent wallet (public): `GooKXG4x7SQ2vpoJjUNYoeGGPV4FGygHHHd61rwQSs7z`

## 1. Deposit (scripts/mainnet_fund.py, 2026-12-08 08:35 UTC)

* 49.55 USDC deposited via Pacifica program `PCFA5iYgmqK6MqPhWNKg7Yv7auX7VZ4Cx7T1eJyrAMH` `deposit` instruction
  (same accounts as Pacifica's official python-sdk `rest/deposit.py`; simulated first, then sent):
  [2tBNPovypkQPcWdxCcAuUeBHLzzBi8tUw9MdtRsCqn5Rc1m5eJhzfVgRFHZmonh4nxem5FspdQiTxkUtYytbwgCX](https://solscan.io/tx/2tBNPovypkQPcWdxCcAuUeBHLzzBi8tUw9MdtRsCqn5Rc1m5eJhzfVgRFHZmonh4nxem5FspdQiTxkUtYytbwgCX)
* Credited by Pacifica within ~10 s: `GET /account` -> balance 49.55, equity 49.55.

## 2. Proof trade (scripts/mainnet_proof.py)

## Proof trade 2026-12-08 08:36 UTC

* Mainnet account (public): `GKmkMGZybHyaRxJBNbMEx8DizBadfxHhd4GwGi76i2Ls`
* Agent wallet (public, trade-only): `GooKXG4x7SQ2vpoJjUNYoeGGPV4FGygHHHd61rwQSs7z`
* Balance before: 49.55 USDC (equity 49.55)
* Bound agent wallet (signed by main key): `{"success": true, "data": null, "error": null, "code": null}`
* Set leverage BTC 3x: `{"success": true, "data": null, "error": null, "code": null}`
* OPEN BTC long 0.00031 (~$15 @ mark 47505.752432), agent-signed: client_order_id `6932c584-d6b0-4d39-985b-ff64f6dce591` response `{"success": true, "data": {"order_id": 15571660075}, "error": null, "code": null}`
* Venue-reported position: BTC bid 0.00031 @ 47471
* CLOSE reduce-only market: client_order_id `0fe9fa37-0baa-4319-8e4e-8a6f11e34ed6` response `{"success": true, "data": {"order_id": 15571661101}, "error": null, "code": null}`
* Positions after close: []
* Balance after: 49.537298 USDC (equity 49.537298)

### Fills (`GET /trades/history?account=GKmk...`)

| order_id | side | amount BTC | price | fee USDC | pnl USDC |
|---|---|---|---|---|---|
| 15571660075 | open_long (taker) | 0.00031 | 47,471 | 0.005886 | -0.005886 |
| 15571661101 | close_long (taker, reduce-only) | 0.00031 | 47,468 | 0.005886 | -0.006816 |

Round trip: ~$14.72 notional, fees 0.011772 USDC (4 bps taker each side), price move -0.00093 USDC,
**net -0.012702 USDC** (49.55 -> 49.537298). The flow proved: agent bind signed by the main key, leverage update,
agent-signed market open, venue-reported position, agent-signed reduce-only close, flat afterwards.

## 3. Hourly strategy runner (live, mainnet)

`scripts/live_runner.sh start` runs `scripts/run_live.py --loop --live` with `.env` pointing at mainnet
(`SHOCKFADE_LIVE=1`, `SHOCKFADE_I_UNDERSTAND_MAINNET=1`, default sizing $20/position, max 3, 3x, 10 % disaster stop,
$30 daily-loss halt). Started 2026-12-08 ~08:47 UTC; cycles at HH:06 UTC. Orders it sends are in the venue's trade history
for the account above and in the runner's local `orders.jsonl`.

First live mainnet cycle, 2026-12-08 08:46 UTC: `opened=[] closed=[] skipped=[]` (no qualifying volume shock that hour; it re-checks every hour).
