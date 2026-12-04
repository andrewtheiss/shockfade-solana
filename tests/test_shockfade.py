import numpy as np

from shockfade.backtest import ExecParams, day_clustered_t, run, simulate_event
from shockfade.data import DAY_MS, HOUR_MS, Candle, parse_candles
from shockfade.signal import Params, detect_shocks, rolling_z

T0 = 1_700_000_000_000 // DAY_MS * DAY_MS


def make(n=400, shock_at=300, move=-0.06, after=0.03, vol=100.0, shock_vol=5000.0, price=10.0, seed=0):
    """A flat coin with noisy volume, one shock candle, then a rebound of `after` over the next day."""
    rng = np.random.default_rng(seed)
    out, px = [], price
    for i in range(n):
        o = px
        if i == shock_at:
            px = px * (1 + move)
            v = shock_vol
        elif i > shock_at:
            px = px * (1 + after / 24)
            v = vol
        else:
            v = vol * (1 + 0.1 * rng.standard_normal())
        out.append(Candle(T0 + i * HOUR_MS, o, max(o, px), min(o, px), px, v * px))
    return out


def universe(n_coins=100, **kw):
    series = {}
    for k in range(n_coins):
        # decreasing volume so that coin k has rank k+1
        cs = make(seed=k, vol=1000.0 - 5 * k, shock_vol=1e9 if k == 40 else 1000.0 - 5 * k)
        series[f"C{k}"] = cs
    return series


def test_rolling_z_matches_definition():
    nv = np.random.default_rng(1).uniform(1, 2, 300)
    z = rolling_z(nv, 168)
    i = 250
    w = nv[i - 168 : i]
    assert abs(z[i] - (nv[i] - w.mean()) / w.std()) < 1e-9
    assert np.isnan(z[:168]).all()


def test_parse_candles_drops_open_candle():
    rows = [
        {"t": 0, "T": HOUR_MS - 1, "o": "1", "h": "2", "l": "1", "c": "2", "v": "3"},
        {"t": HOUR_MS, "T": 2 * HOUR_MS - 1, "o": "2", "h": "2", "l": "2", "c": "2", "v": "1"},
    ]
    assert len(parse_candles(rows, now_ms=HOUR_MS + 5)) == 1


def test_detects_the_planted_shock_only_in_ranked_band():
    series = universe()
    shocks = detect_shocks(series, Params())
    # coin C40 has rank ~41 on the shock day: inside 26-80, so it is found
    assert [s.coin for s in shocks] == ["C40"]
    s = shocks[0]
    assert s.side == "buy" and s.idx == 300 and s.z > 3
    # tighten the band so rank 41 is excluded
    assert detect_shocks(series, Params(rank_lo=60, rank_hi=80)) == []


def test_move_filter():
    series = universe()
    assert detect_shocks(series, Params(move_min=0.07, move_max=0.08)) == []


def test_buy_fade_wins_on_rebound_and_pays_fees():
    series = universe()
    s = detect_shocks(series, Params())[0]
    tr = simulate_event(s, series[s.coin], ExecParams())
    assert tr is not None and tr.side == "buy"
    # price rebounds ~3 % over 24 h from the entry open; net of 9 bps taker round trip
    assert 200 < tr.ret_bps < 330
    assert tr.pnl > 0


def test_stop_exits_early():
    series = universe()
    cs = series["C40"]
    # make the market keep falling after the shock
    for i in range(301, 330):
        c = cs[i]
        px = cs[300].c * (1 - 0.01 * (i - 300))
        cs[i] = Candle(c.t, cs[i - 1].c, max(cs[i - 1].c, px), min(cs[i - 1].c, px), px, c.nv)
    s = detect_shocks(series, Params())[0]
    tr = simulate_event(s, cs, ExecParams(stop=0.06))
    assert tr is not None and tr.reason == "stop" and tr.ret_bps < -500


def test_portfolio_caps_positions():
    series = {}
    for k in range(100):
        series[f"C{k}"] = make(seed=k, vol=1000.0 - 5 * k, shock_vol=1e9 if 30 <= k < 50 else 1000.0 - 5 * k)
    p = Params()
    rep_all, _ = run(series, p, ExecParams(max_positions=100))
    rep_cap, trades = run(series, p, ExecParams(max_positions=5))
    assert rep_all.n_trades > 5
    assert rep_cap.n_trades == 5


def test_day_clustered_t_basic():
    m, t, n = day_clustered_t([10.0, 20.0, 30.0, 40.0], [1, 1, 2, 2])
    assert m == 25.0 and n == 2


def test_no_lookahead_signal_ignores_future():
    """Truncating the series right after the shock candle must not change the detected signal."""
    series = universe()
    full = detect_shocks(series, Params())
    cut = {c: cs[:302] for c, cs in series.items()}
    short = detect_shocks(cut, Params())
    assert [(s.coin, s.idx, round(s.z, 9), s.rank) for s in short] == [(s.coin, s.idx, round(s.z, 9), s.rank) for s in full]


def test_gap_in_series_blocks_event():
    series = universe()
    cs = series["C40"]
    # drop one hour inside the 24 h hold window
    series["C40"] = cs[:310] + cs[311:]
    s = detect_shocks(series, Params())[0]
    assert simulate_event(s, series["C40"], ExecParams()) is None


def test_fee_and_pnl_accounting_consistent():
    series = universe()
    rep, trades = run(series, Params(), ExecParams())
    assert rep.n_trades == len(trades) == 1
    assert abs(rep.fees - 10_000 * 9 / 1e4) < 1e-9
    gross = trades[0].pnl + rep.fees
    assert abs(gross - 10_000 * (trades[0].ret_bps + 9) / 1e4) < 1e-6


def test_maker_fills_only_if_next_candle_trades_through():
    series = universe()
    s = detect_shocks(series, Params())[0]
    cs = series["C40"]
    # the planted rebound starts above the shock close, so a resting buy at the close never fills
    assert simulate_event(s, cs, ExecParams(entry="rest")) is None
    nxt = cs[301]
    cs[301] = Candle(nxt.t, nxt.o, nxt.h, nxt.l - 0.5, nxt.c, nxt.nv)  # wick through the resting price
    tr = simulate_event(s, cs, ExecParams(entry="rest"))
    assert tr is not None and tr.entry_px == cs[300].c
    assert abs((tr.ret_bps) - (1e4 * (cs[324].c / cs[300].c - 1) - 6.0)) < 1e-6  # maker 1.5 + taker 4.5
