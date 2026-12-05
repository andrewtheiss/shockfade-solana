"""End-to-end proof on Pacifica TESTNET (Solana devnet) with a throwaway account. Testnet only: refuses mainnet.

    python scripts/testnet_e2e.py            # fund (if needed) -> bind agent -> minimal order + close -> evidence

Prerequisites (one-time, by hand): the MAIN wallet at PACIFICA_MAIN_KEYPAIR_PATH holds ~0.05 devnet SOL
(https://faucet.solana.com). Everything else is programmatic:
  1. mint mock USDP and deposit it as collateral (scripts/testnet_fund.py instructions, on-chain, devnet)
  2. wait for Pacifica to credit the account
  3. bind the trade-only agent wallet (POST /agent/bind, signed by the main wallet)
  4. set leverage, open the smallest sensible BTC (or SOL) market order signed by the AGENT key, then close it reduce-only
Every order id, tx signature and explorer link is appended to results/testnet_run.md. Keys are never printed.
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
sys.path.insert(0, str(ROOT / "scripts"))

import testnet_fund as fund  # noqa: E402

from shockfade.venues.pacifica import TESTNET, PacificaClient, PacificaError, PacificaTrader  # noqa: E402
from shockfade.venues.signing import AgentSigner, load_secret  # noqa: E402

SECRETS = Path(os.environ.get("PACIFICA_SECRETS_DIR", "/home/box/secrets/pacifica-testnet"))
EVIDENCE = ROOT / "results" / "testnet_run.md"
DEPOSIT_USD = float(os.environ.get("TESTNET_DEPOSIT_USD", "5000"))


def log(line: str) -> None:
    EVIDENCE.parent.mkdir(exist_ok=True)
    if not EVIDENCE.exists():
        EVIDENCE.write_text("# Pacifica testnet run (throwaway account, Solana devnet)\n\n")
    with EVIDENCE.open("a") as f:
        f.write(line + "\n")
    print(line, flush=True)


def credited(client: PacificaClient, address: str) -> Decimal:
    try:
        return Decimal(str(client.account(address).get("balance", "0")))
    except PacificaError:
        return Decimal(0)


def main() -> None:
    main_pub = (SECRETS / "main.pub").read_text().strip()
    client = PacificaClient(TESTNET)
    rpc = fund.Client(fund.RPC)
    kp = fund.load_keypair(str(SECRETS / "main.json"))
    assert str(kp.pubkey()) == main_pub
    log(f"## Run {datetime.now(UTC):%Y-%m-%d %H:%M} UTC\n\n* Testnet account (public): `{main_pub}`\n* Agent wallet (public): `{(SECRETS / 'agent.pub').read_text().strip()}`")

    bal = fund.balances(rpc, kp.pubkey())
    if bal["devnet_sol"] < 0.02 and credited(client, main_pub) <= 0:
        raise SystemExit(f"need devnet SOL on {main_pub} first (have {bal['devnet_sol']}): https://faucet.solana.com")

    if credited(client, main_pub) <= 0:
        if bal["usdp_in_wallet"] < DEPOSIT_USD:
            r = fund.send(rpc, kp, fund.mint_ix(kp.pubkey(), DEPOSIT_USD))
            log(f"* Mint {DEPOSIT_USD:g} mock USDP: [{r}]({fund.EXPLORER.format(sig=r)})")
        r = fund.send(rpc, kp, fund.deposit_ix(kp.pubkey(), DEPOSIT_USD))
        log(f"* Deposit {DEPOSIT_USD:g} USDP collateral: [{r}]({fund.EXPLORER.format(sig=r)})")
        for _ in range(60):
            if credited(client, main_pub) > 0:
                break
            time.sleep(5)
        else:
            raise SystemExit("deposit not credited by Pacifica within 5 minutes")
    acct = client.account(main_pub)
    log(f"* Pacifica account balance: {acct.get('balance')} (equity {acct.get('account_equity')})")

    # bind the agent wallet (idempotent), signed by the main wallet
    main_signer = AgentSigner(account=main_pub, key=load_secret(SECRETS / "main.json"), uses_agent=False)
    body = main_signer.sign("bind_agent_wallet", {"agent_wallet": (SECRETS / "agent.pub").read_text().strip()})
    resp = client.post("/agent/bind", body)
    log(f"* Bound trade-only agent wallet: {json.dumps(resp)}")

    signer = AgentSigner.from_files(main_pub, SECRETS / "agent.json")
    trader = PacificaTrader(client=client, signer=signer, dry_run=False, max_usd=Decimal("100"))
    prices = client.prices()
    for sym in ("BTC", "SOL"):
        if sym in prices:
            break
    ref = Decimal(prices[sym]["mark"])
    mkt = trader.market(sym)
    usd = max(Decimal(mkt.min_order_size) * Decimal("1.5"), Decimal("15"))
    lev = trader.set_leverage(sym, min(3, mkt.max_leverage))
    log(f"* Set leverage {sym}: `{json.dumps(lev.response)}`")
    o = trader.open_market(sym, "buy", usd, ref)
    log(f"* Opened {sym} long (~${usd}) signed by the agent key: request `client_order_id={o.body['client_order_id']}` response `{json.dumps(o.response)}`")
    time.sleep(3)
    pos = [p for p in client.positions(main_pub) if p.symbol == sym]
    if not pos:
        raise SystemExit(f"{sym} position not visible after the order; response was {o.response}")
    log(f"* Venue-reported position: {sym} {pos[0].side} {pos[0].amount} @ {pos[0].entry_price}")
    c = trader.close_position(pos[0])
    log(f"* Closed (reduce-only market): request `client_order_id={c.body['client_order_id']}` response `{json.dumps(c.response)}`")
    time.sleep(3)
    log(f"* Positions after close: {[(p.symbol, p.side, str(p.amount)) for p in client.positions(main_pub)]}\n")


if __name__ == "__main__":
    main()
