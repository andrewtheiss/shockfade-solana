import json
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from shockfade.data import HOUR_MS
from shockfade.runner import Config, State, build_trader, run_once
from shockfade.venues.pacifica import PacificaClient, PacificaTrader
from shockfade.venues.signing import AgentSigner
from test_pacifica import Fake
from test_shockfade import T0, make

SEED = b"unit-test-seed-not-a-real-wallet"


def fresh_universe(shock_coin="C40"):
    series = {}
    for k in range(100):
        shock = k == int(shock_coin[1:])
        series[f"C{k}"] = make(n=400, shock_at=399 if shock else 10_000, vol=1000.0 - 5 * k,
                               shock_vol=1e9 if shock else 0.0, seed=k)
    return series


NOW = T0 + 400 * HOUR_MS + 6 * 60_000  # six minutes after the hour that closes candle 399


def setup(tmp_path, listed=("C40",), live=False):
    http = Fake()
    http.routes["/info"] = [{"symbol": s, "tick_size": "0.01", "lot_size": "0.01", "max_leverage": 5, "min_order_size": "10",
                             "max_order_size": "1000000", "instrument_type": "perpetual"} for s in listed]
    http.routes["/info/prices"] = [{"symbol": s, "mark": "9.4"} for s in listed]
    http.routes["/book"] = {"s": "X", "l": [[{"p": "9.39", "a": "1000", "n": 3}], [{"p": "9.41", "a": "1000", "n": 3}]]}
    http.routes["/positions"] = []
    cfg = Config(universe_path=str(tmp_path / "u.json"), account="MainWallet", state_path=str(tmp_path / "s.json"), kill_file=str(tmp_path / "KILL"),
                 log_path=str(tmp_path / "o.jsonl"), live=live)
    client = PacificaClient(cfg.api_url, transport=http)
    signer = AgentSigner(account="MainWallet", key=Ed25519PrivateKey.from_private_bytes(SEED))
    return cfg, client, PacificaTrader(client=client, signer=signer, dry_run=not live, max_usd=Decimal("50")), http


def test_dry_run_cycle_opens_signal_logs_and_posts_nothing(tmp_path):
    cfg, client, trader, http = setup(tmp_path)
    series = fresh_universe()
    rep = run_once(cfg, client, trader, lambda now: series, now_ms=NOW)
    assert rep.opened == ["C40"] and not rep.live
    assert not http.posts()
    lines = [json.loads(x) for x in open(cfg.log_path)]
    assert [x["op"] for x in lines] == ["update_leverage", "create_market_order"]
    assert all(x["signature_ok"] and not x["sent"] for x in lines)
    order = lines[1]["body"]
    assert order["side"] == "bid" and "stop_loss" in order  # shock was a drop -> buy, disaster stop attached
    assert State.load(cfg.state_path).opened["C40"]["side"] == "buy"


def test_same_signal_is_not_acted_on_twice(tmp_path):
    cfg, client, trader, http = setup(tmp_path)
    series = fresh_universe()
    run_once(cfg, client, trader, lambda now: series, now_ms=NOW)
    rep = run_once(cfg, client, trader, lambda now: series, now_ms=NOW + 60_000)
    assert rep.opened == [] and ("C40", "already acted on this signal") in rep.skipped


def test_live_cycle_posts_orders(tmp_path):
    cfg, client, trader, http = setup(tmp_path, live=True)
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW)
    assert rep.live and len(http.posts()) == 2


def test_unlisted_coin_is_skipped(tmp_path):
    cfg, client, trader, http = setup(tmp_path, listed=("OTHER",))
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW)
    assert rep.opened == [] and not http.posts()
    assert any(n.startswith("signal filtered: C40") and "not listed on Pacifica" in n for n in rep.notes)
    assert json.load(open(cfg.universe_path))["dropped"]["C40"] == "not listed on Pacifica"


def test_untradable_coin_is_filtered_before_ordering(tmp_path):
    cfg, client, trader, http = setup(tmp_path)
    http.routes["/book"] = {"s": "C40", "l": [[{"p": "9.0", "a": "1000", "n": 3}], [{"p": "9.8", "a": "1000", "n": 3}]]}  # ~8 % spread
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW)
    assert rep.opened == [] and not http.posts() and not rep.skipped
    assert any("signal filtered: C40" in n and "spread" in n for n in rep.notes)


def test_universe_failure_fails_closed(tmp_path):
    cfg, client, trader, http = setup(tmp_path, live=True)
    del http.routes["/book"]  # Fake raises KeyError -> treated as no universe -> no entries
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW)
    assert rep.opened == [] and not http.posts()


def test_stale_signal_data_blocks_entries(tmp_path):
    cfg, client, trader, http = setup(tmp_path)
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW + 2 * HOUR_MS)
    assert rep.opened == [] and any("not fresh" in n for n in rep.notes)


def test_kill_file_blocks_entries_but_exits_still_run(tmp_path):
    cfg, client, trader, http = setup(tmp_path)
    open(cfg.kill_file, "w").close()
    http.routes["/positions"] = [{"symbol": "C40", "side": "bid", "amount": "2.5", "entry_price": "9", "isolated": False,
                                  "created_at": 1}]
    State(opened={"C40": {"t_open_ms": NOW - 25 * HOUR_MS, "side": "buy", "signal_t": 0}}).save(cfg.state_path)
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW)
    assert rep.opened == [] and rep.closed == ["C40"]
    lines = [json.loads(x) for x in open(cfg.log_path)]
    close = lines[-1]["body"]
    assert close["reduce_only"] is True and close["side"] == "ask" and close["amount"] == "2.5"


def test_position_not_yet_due_is_kept(tmp_path):
    cfg, client, trader, http = setup(tmp_path)
    http.routes["/positions"] = [{"symbol": "C40", "side": "bid", "amount": "2.5", "entry_price": "9", "isolated": False,
                                  "created_at": 1}]
    State(opened={"C40": {"t_open_ms": NOW - 3 * HOUR_MS, "side": "buy", "signal_t": 0}}).save(cfg.state_path)
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW)
    assert rep.closed == [] and "C40" in State.load(cfg.state_path).opened


def test_unmanaged_venue_position_is_left_alone(tmp_path):
    cfg, client, trader, http = setup(tmp_path, listed=("C40", "ETH"))
    http.routes["/positions"] = [{"symbol": "ETH", "side": "bid", "amount": "1", "entry_price": "1", "isolated": False,
                                  "created_at": 1}]
    rep = run_once(cfg, client, trader, lambda now: {}, now_ms=NOW)
    assert rep.closed == [] and any("did not open" in n for n in rep.notes)


def test_daily_loss_halt(tmp_path):
    cfg, client, trader, http = setup(tmp_path)
    State(day=NOW // 86_400_000, day_start_equity="1100").save(cfg.state_path)  # equity now 1000.5 -> down 99.5 > 30
    rep = run_once(cfg, client, trader, lambda now: fresh_universe(), now_ms=NOW)
    assert rep.opened == [] and any("daily loss halt" in n for n in rep.notes)


def test_live_needs_both_flag_and_env(monkeypatch):
    monkeypatch.delenv("SHOCKFADE_LIVE", raising=False)
    assert Config.from_env(live_flag=True).live is False
    monkeypatch.setenv("SHOCKFADE_LIVE", "1")
    assert Config.from_env(live_flag=False).live is False
    assert Config.from_env(live_flag=True).live is True


def test_mainnet_live_needs_extra_acknowledgement(monkeypatch):
    monkeypatch.delenv("SHOCKFADE_I_UNDERSTAND_MAINNET", raising=False)
    cfg = Config(api_url="https://api.pacifica.fi/api/v1", live=True)
    client = PacificaClient(cfg.api_url, transport=Fake())
    signer = AgentSigner(account="a", key=Ed25519PrivateKey.from_private_bytes(SEED))
    with pytest.raises(SystemExit):
        build_trader(cfg, signer, client)
    monkeypatch.setenv("SHOCKFADE_I_UNDERSTAND_MAINNET", "1")
    assert build_trader(cfg, signer, client).dry_run is False
