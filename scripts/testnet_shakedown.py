"""Read-only + dry-run shake-down against Pacifica testnet. No wallet, no funds, nothing is POSTed.

    python scripts/testnet_shakedown.py

1. reads: /info (all markets parse), /info/prices, /kline 1h, /account + /positions for a public address
2. builds, signs and self-verifies orders for real testnet market specs with a fixed, public, WORTHLESS demo key
   (lot-size flooring, tick-aligned stop, reduce-only close, TP/SL, leverage)
3. replays one historical signal through `run_once` in dry-run, against the live testnet reads
Testnet prices are synthetic and differ from mainnet; this checks plumbing and formats only.
"""

from __future__ import annotations

import sys
import tempfile
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from shockfade.data import HOUR_MS, load_candles  # noqa: E402
from shockfade.runner import Config, run_once  # noqa: E402
from shockfade.signal import detect_shocks  # noqa: E402
from shockfade.venues.pacifica import TESTNET, PacificaClient, PacificaTrader  # noqa: E402
from shockfade.venues.signing import AgentSigner  # noqa: E402

DEMO_SEED = b"shockfade-demo-key-do-not-fund!!"
PUBLIC_DOC_ADDRESS = "6ETnufiec2CxVWTS4u5Wiq33Zh5Y3Qm6Pkdpi375fuxP"  # address used in Pacifica's own docs; read-only


def main() -> None:
    client = PacificaClient(TESTNET)
    markets = client.markets()
    print(f"[read] /info: {len(markets)} markets parsed; sample {next(iter(markets.values()))}")
    prices = client.prices()
    print(f"[read] /info/prices: {len(prices)} symbols; SOL mark {prices['SOL']['mark']}")
    import time

    now = int(time.time() * 1000)
    c = client.candles_1h("SOL", now - 24 * HOUR_MS)
    print(f"[read] /kline 1h SOL: {len(c)} closed candles")
    acct = client.account(PUBLIC_DOC_ADDRESS)
    print(f"[read] /account (public docs address): equity {acct['account_equity']}, positions {acct['positions_count']}")
    print(f"[read] /positions: {client.positions(PUBLIC_DOC_ADDRESS)}")

    signer = AgentSigner(account=PUBLIC_DOC_ADDRESS, key=Ed25519PrivateKey.from_private_bytes(DEMO_SEED))
    trader = PacificaTrader(client=client, signer=signer, dry_run=True)
    ok = 0
    for sym in ("SOL", "ETH", "PENGU", "kBONK", "ZRO"):
        if sym not in markets:
            print(f"[build] {sym}: not on testnet")
            continue
        ref = Decimal(prices[sym]["mark"])
        trader.set_leverage(sym, min(3, markets[sym].max_leverage))
        o = trader.open_market(sym, "buy", Decimal("20"), ref, stop_loss_pct=Decimal("0.10"))
        assert o.signature_ok and not o.sent
        ok += 1
        print(f"[build] {sym}: lot {markets[sym].lot_size} tick {markets[sym].tick_size} -> amount {o.body['amount']} "
              f"stop {o.body['stop_loss']['stop_price']} (mark {ref}); signature verifies locally")
    print(f"[build] {ok} orders built + signed + verified; POSTs sent: 0")
    print("[sample signed message]", trader.log[-1].message)

    # replay one historical signal on a Pacifica-listed coin through the runner (dry-run, live testnet reads)
    cache = Path("data/candles_1h.json")
    if not cache.exists():
        print("[replay] skipped: run scripts/pull_candles.py first")
        return
    series = load_candles(cache)
    listed = client.perp_symbols()
    shocks = [s for s in detect_shocks(series) if s.coin in listed and s.idx + 1 < len(series[s.coin])]
    s = shocks[len(shocks) // 2]
    cut = {k: [x for x in v if x.t <= s.t] for k, v in series.items()}
    cut = {k: v for k, v in cut.items() if v}
    now_ms = s.t + HOUR_MS + 6 * 60_000
    with tempfile.TemporaryDirectory() as d:
        cfg = Config(account=PUBLIC_DOC_ADDRESS, state_path=f"{d}/s.json", kill_file=f"{d}/KILL", log_path=f"{d}/o.jsonl",
                     api_url=TESTNET)
        rep = run_once(cfg, client, trader, lambda _n: cut, now_ms=now_ms)
        print(f"[replay] signal {s.coin} {s.side} (move {s.r0:+.1%}, z {s.z:.1f}) -> opened={rep.opened} "
              f"skipped={rep.skipped} notes={rep.notes}")
        print(f"[replay] log lines: {sum(1 for _ in open(cfg.log_path))}; POSTs sent: 0 (dry-run)")


if __name__ == "__main__":
    main()
