"""Deposit real USDC from the MAIN wallet into Pacifica MAINNET (Solana mainnet-beta). Real funds: guarded.

Mirrors Pacifica's official python-sdk `rest/deposit.py` (https://github.com/pacifica-fi/python-sdk):
the Anchor `deposit(amount: u64)` instruction on program PCFA5iYgmqK6MqPhWNKg7Yv7auX7VZ4Cx7T1eJyrAMH,
moving USDC from the depositor's ATA into Pacifica's vault (minimum deposit 10 USDC). Same account layout as
the devnet path in scripts/testnet_fund.py. The transaction is simulated first and only sent if simulation passes.

    python scripts/mainnet_fund.py balance
    SHOCKFADE_I_UNDERSTAND_MAINNET=1 python scripts/mainnet_fund.py deposit 49.5

The keypair is read from PACIFICA_MAIN_KEYPAIR_PATH and never printed.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import time
from pathlib import Path

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.system_program import ID as SYS_PROGRAM
from solders.token import ID as TOKEN_PROGRAM
from solders.token.associated import get_associated_token_address

sys.path.insert(0, str(Path(__file__).resolve().parent))
from testnet_fund import Client, load_keypair, send  # noqa: E402  (generic JSON-RPC + simulate-then-send helpers)

RPC = os.environ.get("SOLANA_MAINNET_RPC", "https://api.mainnet-beta.solana.com")
PROGRAM = Pubkey.from_string("PCFA5iYgmqK6MqPhWNKg7Yv7auX7VZ4Cx7T1eJyrAMH")
CENTRAL_STATE = Pubkey.from_string("9Gdmhq4Gv1LnNMp7aiS1HSVd7pNnXNMsbuXALCQRmGjY")
PACIFICA_VAULT = Pubkey.from_string("72R843XwZxqWhsJceARQQTTbYtWy6Zw9et2YV4FpRHTa")  # USDC token acct owned by CENTRAL_STATE
USDC_MINT = Pubkey.from_string("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v")
ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
DECIMALS = 6
MIN_DEPOSIT = 10.0
MIN_SOL_LEFT = 0.01
EXPLORER = "https://solscan.io/tx/{sig}"


def disc(name: str) -> bytes:
    return hashlib.sha256(f"global:{name}".encode()).digest()[:8]


def deposit_ix(user: Pubkey, amount_usd: float) -> Instruction:
    event_authority = Pubkey.find_program_address([b"__event_authority"], PROGRAM)[0]
    metas = [
        AccountMeta(user, True, True),
        AccountMeta(get_associated_token_address(user, USDC_MINT), False, True),
        AccountMeta(CENTRAL_STATE, False, True),
        AccountMeta(PACIFICA_VAULT, False, True),
        AccountMeta(TOKEN_PROGRAM, False, False),
        AccountMeta(ATA_PROGRAM, False, False),
        AccountMeta(USDC_MINT, False, False),
        AccountMeta(SYS_PROGRAM, False, False),
        AccountMeta(event_authority, False, False),
        AccountMeta(PROGRAM, False, False),
    ]
    return Instruction(PROGRAM, disc("deposit") + struct.pack("<Q", int(round(amount_usd * 10**DECIMALS))), metas)


def balances(client: Client, user: Pubkey) -> dict:
    sol = client.call("getBalance", [str(user), {"commitment": "confirmed"}])["value"] / 1e9
    try:
        ata = get_associated_token_address(user, USDC_MINT)
        usdc = float(client.call("getTokenAccountBalance", [str(ata), {"commitment": "confirmed"}])["value"]["uiAmount"] or 0)
    except Exception:
        usdc = 0.0
    return {"address": str(user), "sol": sol, "usdc_in_wallet": usdc}


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "balance"
    kp = load_keypair(os.environ["PACIFICA_MAIN_KEYPAIR_PATH"])
    client = Client(RPC)
    bal = balances(client, kp.pubkey())
    if cmd == "balance":
        print(json.dumps(bal))
        return 0
    if cmd != "deposit":
        raise SystemExit("usage: mainnet_fund.py balance | deposit <usd>")
    if os.environ.get("SHOCKFADE_I_UNDERSTAND_MAINNET") != "1":
        raise SystemExit("refusing: real funds. Set SHOCKFADE_I_UNDERSTAND_MAINNET=1")
    amount = float(argv[2])
    if amount < MIN_DEPOSIT:
        raise SystemExit(f"Pacifica minimum deposit is {MIN_DEPOSIT} USDC")
    if amount > bal["usdc_in_wallet"]:
        raise SystemExit(f"wallet only holds {bal['usdc_in_wallet']} USDC")
    if bal["sol"] < MIN_SOL_LEFT:
        raise SystemExit(f"need >= {MIN_SOL_LEFT} SOL for fees (have {bal['sol']})")
    sig = send(client, kp, deposit_ix(kp.pubkey(), amount))
    print(json.dumps({"action": "deposit", "amount": amount, "signature": sig, "explorer": EXPLORER.format(sig=sig), "at": int(time.time())}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
