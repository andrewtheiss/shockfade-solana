"""Hourly runner. Dry-run unless BOTH --live and SHOCKFADE_LIVE=1 are given.

    python scripts/run_live.py --once                 # one cycle, dry-run, orders built + signed + logged, none sent
    python scripts/run_live.py --loop                 # every hour at HH:06 UTC (after the candle refresh)
    python scripts/run_live.py --once --live          # testnet orders (needs PACIFICA_* env + SHOCKFADE_LIVE=1)

Config: copy .env.example to .env. `--demo-signer` signs with a fixed, public, worthless test key so the whole
dry-run path can be exercised without any wallet; it refuses --live.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shockfade.live_data import refresh  # noqa: E402
from shockfade.runner import Config, build_trader, load_dotenv, run_once  # noqa: E402
from shockfade.venues.pacifica import PacificaClient  # noqa: E402
from shockfade.venues.signing import AgentSigner  # noqa: E402

DEMO_SEED = b"shockfade-demo-key-do-not-fund!!"  # 32 bytes, published, worthless: dry-run demos only


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--live", action="store_true", help="actually POST orders (also needs SHOCKFADE_LIVE=1)")
    ap.add_argument("--demo-signer", action="store_true", help="dry-run with a public worthless key; no wallet needed")
    args = ap.parse_args()
    if not (args.once or args.loop):
        ap.error("choose --once or --loop")

    load_dotenv()
    cfg = Config.from_env(live_flag=args.live)
    if args.demo_signer:
        if args.live:
            raise SystemExit("--demo-signer cannot be combined with --live")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        key = Ed25519PrivateKey.from_private_bytes(DEMO_SEED)
        signer = AgentSigner(account="", key=key, uses_agent=True)
        cfg.account = signer.public_key  # reads only; an unfunded account shows an empty book
        signer.account = cfg.account
    else:
        if not cfg.account or not cfg.agent_keypair_path:
            raise SystemExit("set PACIFICA_ACCOUNT and PACIFICA_AGENT_KEYPAIR_PATH (see .env.example), or use --demo-signer")
        signer = AgentSigner.from_files(cfg.account, cfg.agent_keypair_path)
    client = PacificaClient(cfg.api_url)
    trader = build_trader(cfg, signer, client)
    print(f"network {cfg.api_url} | mode {'LIVE' if not trader.dry_run else 'DRY-RUN'} | signer {signer!r}", flush=True)

    while True:
        series_provider = lambda now_ms: refresh(Path(cfg.candle_cache), now_ms)  # noqa: E731
        try:
            rep = run_once(cfg, client, trader, series_provider)
        except Exception as exc:  # transient network errors must not kill the hourly loop
            if not args.loop:
                raise
            print(f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC cycle failed, retrying next hour: {exc!r}", flush=True)
        else:
            print(f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC opened={rep.opened} closed={rep.closed} skipped={rep.skipped}", flush=True)
            for n in rep.notes:
                print("  note:", n)
        if not args.loop:
            break
        now = time.time()
        nxt = (now // 3600 + 1) * 3600 + 6 * 60
        time.sleep(max(1, nxt - now))


if __name__ == "__main__":
    main()
