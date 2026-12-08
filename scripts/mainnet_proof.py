"""One tiny REAL-FUNDS proof trade on Pacifica MAINNET: bind agent -> open smallest sensible BTC long -> close reduce-only.

    SHOCKFADE_I_UNDERSTAND_MAINNET=1 PACIFICA_SECRETS_DIR=/path/to/secrets python scripts/mainnet_proof.py

PACIFICA_SECRETS_DIR holds main.json/main.pub (the funded account, used only to sign the agent bind) and
agent.json/agent.pub (the trade-only agent wallet that signs the orders). Keys are never printed.
Deposit collateral first with scripts/mainnet_fund.py. Evidence is appended to results/mainnet_run.md.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shockfade.venues.pacifica import MAINNET, PacificaClient, PacificaTrader  # noqa: E402
from shockfade.venues.signing import AgentSigner, load_secret  # noqa: E402

EVIDENCE = ROOT / "results" / "mainnet_run.md"
PROOF_USD = Decimal(os.environ.get("MAINNET_PROOF_USD", "15"))  # BTC min order is $10 notional
MAX_PROOF_USD = Decimal("25")


def log(line: str) -> None:
    EVIDENCE.parent.mkdir(exist_ok=True)
    if not EVIDENCE.exists():
        EVIDENCE.write_text("# Pacifica MAINNET run (real funds)\n\n")
    with EVIDENCE.open("a") as f:
        f.write(line + "\n")
    print(line, flush=True)


def main() -> None:
    if os.environ.get("SHOCKFADE_I_UNDERSTAND_MAINNET") != "1":
        raise SystemExit("refusing: this places REAL orders. Set SHOCKFADE_I_UNDERSTAND_MAINNET=1")
    if PROOF_USD > MAX_PROOF_USD:
        raise SystemExit(f"proof size capped at ${MAX_PROOF_USD}")
    secrets = Path(os.environ["PACIFICA_SECRETS_DIR"])
    main_pub = (secrets / "main.pub").read_text().strip()
    agent_pub = (secrets / "agent.pub").read_text().strip()
    client = PacificaClient(MAINNET)
    acct = client.account(main_pub)
    log(f"## Proof trade {datetime.now(UTC):%Y-%m-%d %H:%M} UTC\n\n* Mainnet account (public): `{main_pub}`\n"
        f"* Agent wallet (public, trade-only): `{agent_pub}`\n* Balance before: {acct.get('balance')} USDC (equity {acct.get('account_equity')})")

    main_signer = AgentSigner(account=main_pub, key=load_secret(secrets / "main.json"), uses_agent=False)
    resp = client.post("/agent/bind", main_signer.sign("bind_agent_wallet", {"agent_wallet": agent_pub}))
    log(f"* Bound agent wallet (signed by main key): `{json.dumps(resp)}`")

    trader = PacificaTrader(client=client, signer=AgentSigner.from_files(main_pub, secrets / "agent.json"),
                            dry_run=False, max_usd=MAX_PROOF_USD)
    sym = "BTC"
    ref = Decimal(client.prices()[sym]["mark"])
    lev = trader.set_leverage(sym, 3)
    log(f"* Set leverage {sym} 3x: `{json.dumps(lev.response)}`")
    o = trader.open_market(sym, "buy", PROOF_USD, ref)
    log(f"* OPEN {sym} long {o.body['amount'] if 'amount' in o.body else ''} (~${PROOF_USD} @ mark {ref}), agent-signed: "
        f"client_order_id `{o.body['client_order_id']}` response `{json.dumps(o.response)}`")
    time.sleep(3)
    pos = [p for p in client.positions(main_pub) if p.symbol == sym]
    if not pos:
        raise SystemExit(f"{sym} position not visible after the order; response was {o.response}")
    log(f"* Venue-reported position: {sym} {pos[0].side} {pos[0].amount} @ {pos[0].entry_price}")
    c = trader.close_position(pos[0])
    log(f"* CLOSE reduce-only market: client_order_id `{c.body['client_order_id']}` response `{json.dumps(c.response)}`")
    time.sleep(3)
    left = [(p.symbol, p.side, str(p.amount)) for p in client.positions(main_pub)]
    acct = client.account(main_pub)
    log(f"* Positions after close: {left}\n* Balance after: {acct.get('balance')} USDC (equity {acct.get('account_equity')})\n")


if __name__ == "__main__":
    main()
