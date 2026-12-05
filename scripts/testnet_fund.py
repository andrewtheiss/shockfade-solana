"""Fund a THROWAWAY Pacifica *testnet* account (Solana devnet): mint mock USDP, deposit it as collateral.

These are the same two instructions the test-app.pacifica.fi "Faucet" and "Deposit" buttons send to Pacifica's
devnet program (program id and accounts taken from the test app's public config / IDL):
  mint_test_usdc(amount)  -> mints mock USDP to the signer's token account (the program enforces a cooldown / limit)
  deposit(amount)         -> moves USDP into Pacifica's vault; the exchange then credits the account

Needs `pip install solders` (plain JSON-RPC over urllib, no other Solana SDK). The MAIN wallet keypair is read from a file (default
/home/box/secrets/pacifica-testnet/main.json, override with PACIFICA_MAIN_KEYPAIR_PATH) and is never printed.
Devnet only: the RPC must be a devnet endpoint and the program ids are the devnet ones.

    python scripts/testnet_fund.py balance
    python scripts/testnet_fund.py mint 10000
    python scripts/testnet_fund.py deposit 5000
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import time
from pathlib import Path

import base64
import urllib.request

from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import ID as SYS_PROGRAM
from solders.token import ID as TOKEN_PROGRAM
from solders.token.associated import get_associated_token_address
from solders.hash import Hash
from solders.transaction import Transaction

RPC = os.environ.get("SOLANA_DEVNET_RPC", "https://api.devnet.solana.com")
PROGRAM = Pubkey.from_string("peRPsYCcB1J9jvrs29jiGdjkytxs8uHLmSPLKKP9ptm")
CENTRAL_STATE = Pubkey.from_string("2zPRq1Qvdq5A4Ld6WsH7usgCge4ApZRYfhhf5VAjfXxv")
PACIFICA_VAULT = Pubkey.from_string("5SDFdHZGTZbyRYu54CgmRkCGnPHC5pYaN27p7XGLqnBs")
USDP_MINT = Pubkey.from_string("USDPqRbLidFGufty2s3oizmDEKdqx7ePTqzDMbf5ZKM")  # mock USDC on Pacifica devnet
ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
DECIMALS = 6
EXPLORER = "https://explorer.solana.com/tx/{sig}?cluster=devnet"
DEFAULT_KEY = "/home/box/secrets/pacifica-testnet/main.json"


def disc(name: str) -> bytes:
    return hashlib.sha256(f"global:{name}".encode()).digest()[:8]  # Anchor discriminator (matches the IDL)


def load_keypair(path: str) -> Keypair:
    return Keypair.from_bytes(bytes(json.loads(Path(path).read_text())))


def event_authority() -> Pubkey:
    return Pubkey.find_program_address([b"__event_authority"], PROGRAM)[0]


def user_account_pda(user: Pubkey) -> Pubkey:
    return Pubkey.find_program_address([b"user_account", bytes(user)], PROGRAM)[0]


def mint_ix(user: Pubkey, amount_usd: float) -> Instruction:
    ata = get_associated_token_address(user, USDP_MINT)
    metas = [
        AccountMeta(user, True, True),
        AccountMeta(user_account_pda(user), False, True),
        AccountMeta(ata, False, True),
        AccountMeta(USDP_MINT, False, True),
        AccountMeta(CENTRAL_STATE, False, False),
        AccountMeta(ATA_PROGRAM, False, False),
        AccountMeta(TOKEN_PROGRAM, False, False),
        AccountMeta(SYS_PROGRAM, False, False),
    ]
    return Instruction(PROGRAM, disc("mint_test_usdc") + struct.pack("<Q", int(round(amount_usd * 10**DECIMALS))), metas)


def deposit_ix(user: Pubkey, amount_usd: float) -> Instruction:
    ata = get_associated_token_address(user, USDP_MINT)
    metas = [
        AccountMeta(user, True, True),
        AccountMeta(ata, False, True),
        AccountMeta(CENTRAL_STATE, False, True),
        AccountMeta(PACIFICA_VAULT, False, True),
        AccountMeta(TOKEN_PROGRAM, False, False),
        AccountMeta(ATA_PROGRAM, False, False),
        AccountMeta(USDP_MINT, False, False),
        AccountMeta(SYS_PROGRAM, False, False),
        AccountMeta(event_authority(), False, False),
        AccountMeta(PROGRAM, False, False),
    ]
    return Instruction(PROGRAM, disc("deposit") + struct.pack("<Q", int(round(amount_usd * 10**DECIMALS))), metas)


class Client:
    """Minimal Solana JSON-RPC client (just what this script needs)."""

    def __init__(self, url: str) -> None:
        self.url = url

    def call(self, method: str, params: list):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        for attempt in range(4):
            try:
                req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
                out = json.loads(urllib.request.urlopen(req, timeout=30).read())
                break
            except Exception:
                if attempt == 3:
                    raise
                time.sleep(2 * (attempt + 1))
        if "error" in out:
            raise RuntimeError(f"{method}: {out['error']}")
        return out["result"]


def send(client: Client, kp: Keypair, ix: Instruction) -> str:
    bh = Hash.from_string(client.call("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]["blockhash"])
    tx = Transaction.new_signed_with_payer([ix], kp.pubkey(), [kp], bh)
    raw = base64.b64encode(bytes(tx)).decode()
    sim = client.call("simulateTransaction", [raw, {"encoding": "base64", "commitment": "confirmed"}])["value"]
    if sim.get("err"):
        raise SystemExit(f"simulation failed: {sim['err']}\n" + "\n".join(sim.get("logs") or []))
    sig = client.call("sendTransaction", [raw, {"encoding": "base64", "skipPreflight": True}])
    for _ in range(60):
        st = client.call("getSignatureStatuses", [[sig]])["value"][0]
        if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
            if st.get("err"):
                raise SystemExit(f"transaction failed on chain: {st['err']} ({sig})")
            return sig
        time.sleep(1.5)
    raise SystemExit(f"transaction {sig} not confirmed in time")


def balances(client: Client, user: Pubkey) -> dict:
    sol = client.call("getBalance", [str(user), {"commitment": "confirmed"}])["value"] / 1e9
    ata = get_associated_token_address(user, USDP_MINT)
    try:
        usdp = float(client.call("getTokenAccountBalance", [str(ata), {"commitment": "confirmed"}])["value"]["uiAmount"] or 0)
    except Exception:
        usdp = 0.0
    return {"address": str(user), "devnet_sol": sol, "usdp_in_wallet": usdp}


def main(argv: list[str]) -> int:
    if "devnet" not in RPC and "localhost" not in RPC and "127.0.0.1" not in RPC:
        raise SystemExit("refusing to run: SOLANA_DEVNET_RPC must be a devnet endpoint")
    cmd = argv[1] if len(argv) > 1 else "balance"
    kp = load_keypair(os.environ.get("PACIFICA_MAIN_KEYPAIR_PATH", DEFAULT_KEY))
    client = Client(RPC)
    if cmd == "balance":
        print(json.dumps(balances(client, kp.pubkey())))
        return 0
    amount = float(argv[2])
    ix = {"mint": mint_ix, "deposit": deposit_ix}[cmd](kp.pubkey(), amount)
    sig = send(client, kp, ix)
    print(json.dumps({"action": cmd, "amount": amount, "signature": sig, "explorer": EXPLORER.format(sig=sig), "at": int(time.time())}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
