"""The shock-fade signal: an hourly volume shock with a 4-8 % move in a mid-liquidity perp.

Definitions (all point-in-time, nothing looks ahead of the candle that just closed):

* baseline  - mean and population std of the notional volume of the previous `baseline_h` candles
* shock     - (nv_i - mean) / std >= `z_min`  and  `move_min` <= |close_i / close_{i-1} - 1| < `move_max`
* universe  - coins whose 1-based rank, by notional volume over the 168 h before the UTC day start,
              lies in [`rank_lo`, `rank_hi`] (ranks are recomputed once per UTC day)
* side      - fade the move: buy after a drop, sell after a rise
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

from .data import DAY_MS, HOUR_MS, Candle


@dataclass(frozen=True)
class Params:
    baseline_h: int = 168
    z_min: float = 3.0
    move_min: float = 0.04
    move_max: float = 0.08
    rank_lo: int = 26
    rank_hi: int = 80
    rank_window_h: int = 168
    sides: Literal["both", "buy", "sell"] = "both"


@dataclass(frozen=True)
class Shock:
    coin: str
    idx: int  # index of the shock candle in that coin's series
    t: int  # open time of the shock candle, ms
    close: float
    z: float
    r0: float  # close-to-close return of the shock candle
    rank: int

    @property
    def side(self) -> str:
        return "buy" if self.r0 < 0 else "sell"

    @property
    def direction(self) -> int:
        return 1 if self.r0 < 0 else -1


def rolling_z(nv: np.ndarray, baseline_h: int) -> np.ndarray:
    """z[i] = (nv[i] - mean(nv[i-B:i])) / pstd(nv[i-B:i]); NaN where undefined."""
    n = len(nv)
    z = np.full(n, np.nan)
    if n <= baseline_h:
        return z
    win = np.lib.stride_tricks.sliding_window_view(nv, baseline_h)[:-1]  # windows ending at i-1
    mu = win.mean(axis=1)
    sd = win.std(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        z[baseline_h:] = np.where(sd > 0, (nv[baseline_h:] - mu) / sd, np.nan)
    return z


def rank_tables(series: dict[str, list[Candle]], p: Params) -> dict[int, dict[str, int]]:
    """UTC day number -> {coin: 1-based rank}, by notional volume of the `rank_window_h` candles
    that open before that day starts. Coins without a full window are unranked."""
    first = min(cs[0].t for cs in series.values())
    last = max(cs[-1].t for cs in series.values())
    ts = {coin: np.array([c.t for c in cs]) for coin, cs in series.items()}
    nv = {coin: np.array([c.nv for c in cs]) for coin, cs in series.items()}
    out: dict[int, dict[str, int]] = {}
    for day in range(first // DAY_MS + 1, last // DAY_MS + 1):
        start = day * DAY_MS
        vols: dict[str, float] = {}
        for coin in series:
            k = int(np.searchsorted(ts[coin], start, side="left"))  # candles opening before `start`
            if k >= p.rank_window_h and ts[coin][k - p.rank_window_h] == start - p.rank_window_h * HOUR_MS:
                # a full, gap-free window: the 168 hours that end exactly at the day start
                vols[coin] = float(nv[coin][k - p.rank_window_h : k].sum())
        order = sorted(vols, key=lambda c: -vols[c])
        out[day] = {c: r + 1 for r, c in enumerate(order)}
    return out


def detect_shocks(series: dict[str, list[Candle]], p: Params = Params()) -> list[Shock]:
    ranks = rank_tables(series, p)
    shocks: list[Shock] = []
    for coin, cs in series.items():
        if len(cs) <= p.baseline_h + 1:
            continue
        nv = np.array([c.nv for c in cs])
        cl = np.array([c.c for c in cs])
        tt = np.array([c.t for c in cs])
        z = rolling_z(nv, p.baseline_h)
        for i in np.flatnonzero(z >= p.z_min):
            i = int(i)
            # candle i-1 must be the previous hour and the baseline must span exactly baseline_h hours
            if i < 1 or tt[i] - tt[i - 1] != HOUR_MS or tt[i] - tt[i - p.baseline_h] != p.baseline_h * HOUR_MS:
                continue
            r0 = cl[i] / cl[i - 1] - 1.0
            if not (p.move_min <= abs(r0) < p.move_max):
                continue
            if (p.sides == "buy" and r0 > 0) or (p.sides == "sell" and r0 < 0):
                continue
            rk = ranks.get(cs[i].t // DAY_MS, {}).get(coin)
            if rk is None or not (p.rank_lo <= rk <= p.rank_hi):
                continue
            shocks.append(Shock(coin, i, cs[i].t, float(cl[i]), float(z[i]), float(r0), rk))
    shocks.sort(key=lambda s: (s.t, s.coin))
    return shocks


def latest_shocks(series: dict[str, list[Candle]], p: Params = Params()) -> list[Shock]:
    """Shocks on the most recent closed candle of the universe (what a live scanner would act on)."""
    newest = max(cs[-1].t for cs in series.values())
    return [s for s in detect_shocks(series, p) if s.t == newest]


__all__ = ["Params", "Shock", "detect_shocks", "latest_shocks", "rank_tables", "rolling_z", "HOUR_MS"]
