"""Pacifica request signing: Ed25519 over deterministic JSON, optionally by a trade-only agent wallet.

Official docs (all implemented exactly as written there):
* Implementation  https://docs.pacifica.fi/api-documentation/api/signing/implementation
* Operation types https://docs.pacifica.fi/api-documentation/api/signing/operation-types
* API agent keys  https://docs.pacifica.fi/api-documentation/api/signing/api-agent-keys
* Python SDK      https://github.com/pacifica-fi/python-sdk  (common/utils.py::prepare_message / sign_message)

Recipe:
1. message = {"type", "timestamp", "expiry_window", "data": <order fields>}   (NOT account / agent_wallet)
2. recursively sort every dict's keys, dump as compact JSON (separators "," and ":"), UTF-8 encode
3. Ed25519-sign the bytes, base58-encode the 64-byte signature
4. request body = {"account", "agent_wallet" (optional), "signature", "timestamp", "expiry_window", **order fields}
   `account` is always the MAIN wallet's public key; with an agent wallet the signature comes from the agent key
   and `agent_wallet` carries the agent's public key.

Key handling: keys are read from a file path (never from code), kept in memory only, and never printed or
logged. `AgentSigner.__repr__` shows only the public keys.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {c: i for i, c in enumerate(_ALPHABET)}


def b58encode(data: bytes) -> str:
    n = int.from_bytes(data, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _ALPHABET[r] + out
    pad = len(data) - len(data.lstrip(b"\0"))
    return "1" * pad + out


def b58decode(text: str) -> bytes:
    n = 0
    for ch in text:
        try:
            n = n * 58 + _INDEX[ch]
        except KeyError:
            raise ValueError(f"invalid base58 character {ch!r}") from None
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(text) - len(text.lstrip("1"))
    return b"\0" * pad + body


def sort_json_keys(value: Any) -> Any:
    """Docs step 5: alphabetical key order at every nesting level, lists keep their order."""
    if isinstance(value, dict):
        return {k: sort_json_keys(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [sort_json_keys(v) for v in value]
    return value


def canonical_message(op_type: str, timestamp_ms: int, expiry_window_ms: int, data: dict[str, Any]) -> str:
    """Docs steps 4-6: header + data at the same level, sorted, compact."""
    msg = {"type": op_type, "timestamp": timestamp_ms, "expiry_window": expiry_window_ms, "data": data}
    return json.dumps(sort_json_keys(msg), separators=(",", ":"))


def _pub_b58(sk: Ed25519PrivateKey) -> str:
    raw = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return b58encode(raw)


def load_secret(path: str | Path) -> Ed25519PrivateKey:
    """Read a Solana keypair file. Accepts the `solana-keygen` JSON array of 64 bytes (seed || public key)
    or a text file holding the base58 secret (64 bytes, or a 32-byte seed)."""
    raw = Path(path).expanduser().read_text().strip()
    if raw.startswith("["):
        secret = bytes(json.loads(raw))
    else:
        secret = b58decode(raw)
    if len(secret) not in (32, 64):
        raise ValueError("keypair file must hold a 32-byte seed or a 64-byte secret key")
    sk = Ed25519PrivateKey.from_private_bytes(secret[:32])
    if len(secret) == 64 and b58encode(secret[32:]) != _pub_b58(sk):
        raise ValueError("keypair file is inconsistent (public half does not match the seed)")
    return sk


@dataclass
class AgentSigner:
    """Signs on behalf of `account` (the main wallet's public key). With `agent_key` the agent wallet signs and
    the main wallet's secret is never needed by this program. Without it (`agent_wallet is None`) the key given
    signs as the account itself -- only use that for a throwaway testnet account."""

    account: str
    key: Ed25519PrivateKey = field(repr=False)  # private half; never printed  # gitleaks:allow (a type annotation, not a secret)
    uses_agent: bool = True

    @classmethod
    def from_files(cls, account: str, agent_keypair_path: str | Path) -> AgentSigner:
        return cls(account=account, key=load_secret(agent_keypair_path), uses_agent=True)

    @property
    def public_key(self) -> str:
        return _pub_b58(self.key)

    @property
    def agent_wallet(self) -> str | None:
        return self.public_key if self.uses_agent else None

    def __repr__(self) -> str:
        return f"AgentSigner(account={self.account!r}, signer_pubkey={self.public_key!r}, agent={self.uses_agent})"

    def sign(
        self,
        op_type: str,
        data: dict[str, Any],
        *,
        timestamp_ms: int | None = None,
        expiry_window_ms: int = 5_000,
    ) -> dict[str, Any]:
        """Returns the JSON body to POST for this operation (docs step 8)."""
        ts = int(time.time() * 1000) if timestamp_ms is None else timestamp_ms
        message = canonical_message(op_type, ts, expiry_window_ms, data)
        signature = b58encode(self.key.sign(message.encode("utf-8")))
        body: dict[str, Any] = {"account": self.account}
        if self.agent_wallet:
            body["agent_wallet"] = self.agent_wallet
        body.update({"signature": signature, "timestamp": ts, "expiry_window": expiry_window_ms})
        body.update(data)
        return body


def verify(public_key_b58: str, message: str, signature_b58: str) -> bool:
    """Local check that a signature matches a message (used by tests and by the dry-run self-check)."""
    from cryptography.exceptions import InvalidSignature

    try:
        Ed25519PublicKey.from_public_bytes(b58decode(public_key_b58)).verify(b58decode(signature_b58), message.encode())
        return True
    except (InvalidSignature, ValueError):
        return False
