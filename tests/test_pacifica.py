from decimal import Decimal

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from shockfade.venues.pacifica import PacificaClient, PacificaError, PacificaTrader, Position, fmt
from shockfade.venues.signing import AgentSigner, verify

SEED = b"unit-test-seed-not-a-real-wallet"

INFO = [
    {"symbol": "ETH", "tick_size": "0.1", "lot_size": "0.0001", "max_leverage": 50, "min_order_size": "10",
     "max_order_size": "5000000", "isolated_only": False, "instrument_type": "perpetual"},
    {"symbol": "PENGU", "tick_size": "0.000001", "lot_size": "1", "max_leverage": 5, "min_order_size": "10",
     "max_order_size": "100000", "isolated_only": False, "instrument_type": "perpetual"},
]


class Fake:
    """Records every request; canned GET answers; POST answers {'success': True}."""

    def __init__(self):
        self.calls = []
        self.routes = {
            "/info": INFO,
            "/info/prices": [{"symbol": "ETH", "mark": "3000.55"}, {"symbol": "PENGU", "mark": "0.012345"}],
            "/positions": [{"symbol": "ETH", "side": "bid", "amount": "0.0123", "entry_price": "3000", "isolated": False,
                            "created_at": 1}],
            "/account": {"account_equity": "1000.5", "balance": "1000"},
            "/orders": [],
        }

    def __call__(self, method, url, body):
        self.calls.append((method, url, body))
        if method == "POST":
            return 200, {"success": True}
        path = url.split("/api/v1")[-1].split("?")[0]
        return 200, {"success": True, "data": self.routes[path], "error": None, "code": None}

    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


def trader(dry_run=True, **kw):
    http = Fake()
    client = PacificaClient("https://test-api.pacifica.fi/api/v1", transport=http)
    signer = AgentSigner(account="MainWallet", key=Ed25519PrivateKey.from_private_bytes(SEED))
    return PacificaTrader(client=client, signer=signer, dry_run=dry_run, **kw), http


def test_reads():
    t, _ = trader()
    assert set(t.client.markets()) == {"ETH", "PENGU"}
    assert t.client.prices()["ETH"]["mark"] == "3000.55"
    pos = t.client.positions("MainWallet")
    assert pos == [Position("ETH", "bid", Decimal("0.0123"), Decimal("3000"), False, 1)]
    assert t.client.account("MainWallet")["account_equity"] == "1000.5"


def test_dry_run_builds_signs_and_sends_nothing():
    t, http = trader(dry_run=True)
    rec = t.open_market("ETH", "buy", Decimal("20"), Decimal("3000.55"), stop_loss_pct=Decimal("0.10"))
    assert not http.posts() and not rec.sent and rec.signature_ok
    b = rec.body
    assert b["side"] == "bid" and b["reduce_only"] is False and b["symbol"] == "ETH"
    assert b["amount"] == "0.0066"  # 20 / 3000.55 = 0.006665 floored to lot 0.0001
    assert b["account"] == "MainWallet" and b["agent_wallet"] == t.signer.public_key
    assert verify(t.signer.public_key, rec.message, b["signature"])


def test_stop_loss_is_on_the_losing_side_and_tick_aligned():
    t, _ = trader()
    long = t.open_market("ETH", "buy", Decimal("20"), Decimal("3000.55"), stop_loss_pct=Decimal("0.10")).body
    assert long["stop_loss"] == {"stop_price": "2700.4", "trigger_price_type": "mark_price"}  # 2700.495 rounded down to tick
    short = t.open_market("ETH", "sell", Decimal("20"), Decimal("3000.55"), stop_loss_pct=Decimal("0.10")).body
    assert short["side"] == "ask" and short["stop_loss"]["stop_price"] == "3300.7"  # 3300.605 rounded up
    assert "take_profit" not in long


def test_size_guards():
    t, _ = trader(max_usd=Decimal("50"))
    with pytest.raises(PacificaError, match="max_usd"):
        t.open_market("ETH", "buy", Decimal("51"), Decimal("3000"))
    with pytest.raises(PacificaError, match="minimum"):
        t.open_market("ETH", "buy", Decimal("5"), Decimal("3000"))
    with pytest.raises(PacificaError, match="not listed"):
        t.open_market("NOPE", "buy", Decimal("20"), Decimal("1"))
    # PENGU lot size 1: 20 USD at 0.012345 -> 1620 coins exactly an integer
    assert t.open_market("PENGU", "buy", Decimal("20"), Decimal("0.012345")).body["amount"] == "1620"


def test_close_is_reduce_only_opposite_side_full_size():
    t, _ = trader()
    pos = t.client.positions("MainWallet")[0]
    b = t.close_position(pos).body
    assert b["reduce_only"] is True and b["side"] == "ask" and b["amount"] == "0.0123"


def test_live_posts_to_the_documented_paths_and_records_response():
    t, http = trader(dry_run=False)
    t.set_leverage("ETH", 3)
    rec = t.open_market("ETH", "buy", Decimal("20"), Decimal("3000"))
    paths = [c[1].split("/api/v1")[1] for c in http.posts()]
    assert paths == ["/account/leverage", "/orders/create_market"]
    assert rec.sent and rec.response == {"success": True}
    assert http.posts()[0][2]["leverage"] == 3


def test_leverage_bounds():
    t, _ = trader()
    with pytest.raises(PacificaError):
        t.set_leverage("PENGU", 6)
    with pytest.raises(PacificaError):
        t.set_leverage("ETH", 0)


def test_position_tpsl_body():
    t, _ = trader()
    b = t.set_position_tpsl("ETH", "bid", stop_price=Decimal("2700.45"), take_price=Decimal("3300.01")).body
    assert b["side"] == "bid" and b["stop_loss"]["stop_price"] == "2700.4" and b["take_profit"]["stop_price"] == "3300.1"
    with pytest.raises(ValueError):
        t.set_position_tpsl("ETH", "bid")


def test_http_error_surfaces():
    client = PacificaClient("https://x/api/v1", transport=lambda m, u, b: (500, {"error": "boom"}))
    with pytest.raises(PacificaError, match="500"):
        client.markets()


def test_fmt_never_scientific():
    assert fmt(Decimal("0.00001")) == "0.00001" and fmt(Decimal("1E+3")) == "1000"
