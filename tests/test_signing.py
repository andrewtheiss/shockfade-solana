import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from shockfade.venues.signing import (
    AgentSigner,
    b58decode,
    b58encode,
    canonical_message,
    load_secret,
    sort_json_keys,
    verify,
)

SEED = b"unit-test-seed-not-a-real-wallet"  # 32 bytes, public, worthless


def signer(uses_agent=True):
    return AgentSigner(account="MainWalletPubkey111", key=Ed25519PrivateKey.from_private_bytes(SEED), uses_agent=uses_agent)


def test_base58_vectors():
    assert b58encode(b"hello world") == "StV1DL6CwTryKyV"
    assert b58encode(b"\x00\x00a") == "112g"
    assert b58decode("StV1DL6CwTryKyV") == b"hello world"
    assert b58decode(b58encode(b"\x00\x01\x02" * 21)) == b"\x00\x01\x02" * 21
    with pytest.raises(ValueError):
        b58decode("0OIl")


def test_canonical_message_matches_the_docs_example_exactly():
    # https://docs.pacifica.fi/api-documentation/api/signing/implementation (steps 4-6)
    data = {
        "symbol": "BTC", "price": "100000", "amount": "0.1", "side": "bid", "tif": "GTC", "reduce_only": False,
        "client_order_id": "12345678-1234-1234-1234-123456789abc",
    }
    got = canonical_message("create_order", 1748970123456, 5000, data)
    assert got == (
        '{"data":{"amount":"0.1","client_order_id":"12345678-1234-1234-1234-123456789abc","price":"100000",'
        '"reduce_only":false,"side":"bid","symbol":"BTC","tif":"GTC"},"expiry_window":5000,'
        '"timestamp":1748970123456,"type":"create_order"}'
    )


def test_sort_is_recursive_and_keeps_list_order():
    v = {"b": [{"z": 1, "a": 2}, 3], "a": {"d": 1, "c": 2}}
    assert json.dumps(sort_json_keys(v), separators=(",", ":")) == '{"a":{"c":2,"d":1},"b":[{"a":2,"z":1},3]}'


def test_signed_body_shape_with_agent_wallet():
    s = signer()
    data = {"symbol": "BTC", "reduce_only": False, "amount": "0.1", "side": "bid", "slippage_percent": "0.5"}
    body = s.sign("create_market_order", data, timestamp_ms=1748970123456, expiry_window_ms=5000)
    assert body["account"] == "MainWalletPubkey111"          # main wallet is the account...
    assert body["agent_wallet"] == s.public_key               # ...the agent's public key rides in the header
    assert body["timestamp"] == 1748970123456 and body["expiry_window"] == 5000
    assert all(body[k] == v for k, v in data.items())         # order fields are flat in the body
    msg = canonical_message("create_market_order", 1748970123456, 5000, data)
    assert verify(s.public_key, msg, body["signature"])        # signed by the agent key over the canonical message
    assert "account" not in msg and "agent_wallet" not in msg  # neither is part of the signed message
    assert not verify(s.public_key, msg.replace("0.1", "9.9"), body["signature"])


def test_no_agent_wallet_field_when_signing_as_the_account():
    body = signer(uses_agent=False).sign("cancel_all_orders", {"all_symbols": True}, timestamp_ms=1)
    assert "agent_wallet" not in body


def test_signature_is_deterministic():
    s = signer()
    a = s.sign("update_leverage", {"symbol": "ETH", "leverage": 3}, timestamp_ms=5)
    b = s.sign("update_leverage", {"symbol": "ETH", "leverage": 3}, timestamp_ms=5)
    assert a["signature"] == b["signature"]


def test_load_secret_formats_and_consistency(tmp_path):
    sk = Ed25519PrivateKey.from_private_bytes(SEED)
    from cryptography.hazmat.primitives import serialization

    pub = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    secret64 = SEED + pub
    j = tmp_path / "id.json"
    j.write_text(json.dumps(list(secret64)))
    t = tmp_path / "id.b58"
    t.write_text(b58encode(secret64) + "\n")
    expected = b58encode(pub)
    for p in (j, t):
        assert AgentSigner(account="x", key=load_secret(p)).public_key == expected
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(list(SEED + b"\x01" * 32)))
    with pytest.raises(ValueError):
        load_secret(bad)


def test_repr_never_shows_secret_material():
    s = signer()
    text = repr(s)
    assert SEED.decode() not in text and "private" not in text.lower()
    assert s.public_key in text
