"""Event and portfolio backtest of the shock-fade strategy on hourly candles.

Execution model (deliberately simple and stated, so it can be argued with):

* ``entry="take"`` - enter at the OPEN of the candle after the shock (taker), exit at the CLOSE of the
  candle ``hold_h`` hours later (taker). Round trip = 2 x ``taker_bps``.
* ``entry="rest"`` - a resting order at the shock close is assumed filled only if the next candle trades
  through it (low < price for a buy, high > price for a sell); maker in, taker out.
* optional ``stop``: exit at the first hourly CLOSE that is ``stop`` or more against the entry
  (intra-hour excursions are not modelled, so stops are optimistic).
* funding payments and market impact are NOT modelled; delisted coins are absent from the data.
* portfolio: fixed ``notional`` per position, one position per coin, at most ``max_positions`` at once,
  signals taken in time order and skipped when the book is full.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from .data import DAY_MS, HOUR_MS, Candle
from .signal import Params, Shock, detect_shocks


@dataclass(frozen=True)
class ExecParams:
    entry: Literal["take", "rest"] = "take"
    hold_h: int = 24
    stop: float | None = None  # e.g. 0.06 = exit when 6 % under water at an hourly close
    taker_bps: float = 4.5
    maker_bps: float = 1.5
    notional: float = 10_000.0
    max_positions: int = 10


@dataclass(frozen=True)
class Trade:
    coin: str
    side: str
    t_signal: int
    t_entry: int
    t_exit: int
    entry_px: float
    exit_px: float
    ret_bps: float  # net of fees
    pnl: float  # dollars, net of fees
    reason: str  # "time" | "stop"


def simulate_event(
    s: Shock, cs: list[Candle], x: ExecParams
) -> Trade | None:
    i, d = s.idx, s.direction
    if i + 1 >= len(cs) or i + x.hold_h >= len(cs):
        return None  # not enough future data to resolve this event
    if cs[i + x.hold_h].t - cs[i].t != x.hold_h * HOUR_MS:
        return None  # a gap in the hourly series: positional indexing would no longer mean "hold_h hours"
    nxt = cs[i + 1]
    if x.entry == "take":
        entry_px, fee_bps, t_entry = nxt.o, 2 * x.taker_bps, nxt.t
    else:
        entry_px, fee_bps, t_entry = cs[i].c, x.maker_bps + x.taker_bps, nxt.t
        crossed = nxt.l < entry_px if d == 1 else nxt.h > entry_px
        if not crossed:
            return None
    exit_i, reason = i + x.hold_h, "time"
    if x.stop:
        for j in range(i + 1, i + x.hold_h):  # the final bar is the time exit itself
            if d * (cs[j].c / entry_px - 1.0) <= -x.stop:
                exit_i, reason = j, "stop"
                break
    exit_px = cs[exit_i].c
    gross = d * (exit_px / entry_px - 1.0) * 1e4
    net = gross - fee_bps
    return Trade(
        s.coin, s.side, s.t, t_entry, cs[exit_i].t + HOUR_MS, entry_px, exit_px,
        net, net / 1e4 * x.notional, reason,
    )


def day_clustered_t(values: list[float], days: list[int]) -> tuple[float, float, int]:
    """(mean, t, n_days): t uses the std of per-day means (events within a day are not independent)."""
    if not values:
        return float("nan"), float("nan"), 0
    by: dict[int, list[float]] = {}
    for v, d in zip(values, days, strict=True):
        by.setdefault(d, []).append(v)
    dm = [sum(v) / len(v) for v in by.values()]
    mean = sum(values) / len(values)
    se = float(np.std(dm)) / math.sqrt(max(1, len(dm) - 1))
    return mean, (mean / se if se > 0 else float("nan")), len(dm)


@dataclass
class Report:
    label: str
    n_events: int = 0
    n_trades: int = 0
    mean_bps: float = float("nan")
    t_stat: float = float("nan")
    hit: float = float("nan")
    days_with_trades: int = 0
    total_pnl: float = 0.0
    pnl_per_day: float = 0.0
    sharpe: float = float("nan")
    max_drawdown: float = 0.0
    fees: float = 0.0
    positive_days: int = 0
    calendar_days: int = 0
    stops: int = 0
    avg_exposure: float = 0.0
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "extra"}
        d.update(self.extra)
        return d

    def line(self) -> str:
        return (
            f"{self.label}: trades {self.n_trades} (of {self.n_events} signals), mean {self.mean_bps:+.0f} bps, "
            f"t {self.t_stat:+.2f}, hit {self.hit * 100:.0f} %, total ${self.total_pnl:,.0f}, "
            f"${self.pnl_per_day:,.0f}/day, Sharpe {self.sharpe:.1f}, maxDD ${self.max_drawdown:,.0f}, "
            f"fees ${self.fees:,.0f}, +days {self.positive_days}/{self.calendar_days}, stops {self.stops}"
        )


def run(
    series: dict[str, list[Candle]],
    p: Params = Params(),
    x: ExecParams = ExecParams(),
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    label: str = "shock-fade",
    shocks: list[Shock] | None = None,
) -> tuple[Report, list[Trade]]:
    """Backtest signals whose shock candle opens in [start_ms, end_ms)."""
    shocks = shocks if shocks is not None else detect_shocks(series, p)
    shocks = [s for s in shocks if (start_ms is None or s.t >= start_ms) and (end_ms is None or s.t < end_ms)]
    events = [t for s in shocks if (t := simulate_event(s, series[s.coin], x)) is not None]
    events.sort(key=lambda t: (t.t_entry, t.coin))

    live: list[tuple[int, str]] = []  # (t_exit, coin)
    taken: list[Trade] = []
    for tr in events:
        live = [(te, c) for te, c in live if te > tr.t_entry]
        if len(live) >= x.max_positions or any(c == tr.coin for _, c in live):
            continue
        live.append((tr.t_exit, tr.coin))
        taken.append(tr)

    rep = Report(label=label, n_events=len(shocks), n_trades=len(taken))
    if not taken:
        return rep, taken

    # event-level statistics on the trades actually taken
    vals = [t.ret_bps for t in taken]
    days = [t.t_entry // DAY_MS for t in taken]
    rep.mean_bps, rep.t_stat, rep.days_with_trades = day_clustered_t(vals, days)
    rep.hit = sum(1 for v in vals if v > 0) / len(vals)
    rep.stops = sum(1 for t in taken if t.reason == "stop")
    rep.total_pnl = sum(t.pnl for t in taken)
    fee_bps = 2 * x.taker_bps if x.entry == "take" else x.maker_bps + x.taker_bps
    rep.fees = len(taken) * x.notional * fee_bps / 1e4

    # daily series over the whole calendar span, PnL booked on the exit day, flat days count as zero
    d0 = min(t.t_entry for t in taken) // DAY_MS
    d1 = max(t.t_exit for t in taken) // DAY_MS
    daily = np.zeros(d1 - d0 + 1)
    for t in taken:
        daily[t.t_exit // DAY_MS - d0] += t.pnl
    rep.calendar_days = len(daily)
    rep.pnl_per_day = float(daily.mean())
    rep.positive_days = int((daily > 0).sum())
    sd = float(daily.std())
    rep.sharpe = float(daily.mean() / sd * math.sqrt(365)) if sd > 0 else float("nan")
    cum = np.cumsum(daily)
    rep.max_drawdown = float((cum - np.maximum.accumulate(np.maximum(cum, 0))).min())
    held_ms = sum(t.t_exit - t.t_entry for t in taken)
    rep.avg_exposure = x.notional * held_ms / (len(daily) * DAY_MS)
    rep.extra = {
        "buy_trades": sum(1 for t in taken if t.side == "buy"),
        "buy_mean_bps": float(np.mean([t.ret_bps for t in taken if t.side == "buy"])) if any(t.side == "buy" for t in taken) else float("nan"),
        "sell_trades": sum(1 for t in taken if t.side == "sell"),
        "sell_mean_bps": float(np.mean([t.ret_bps for t in taken if t.side == "sell"])) if any(t.side == "sell" for t in taken) else float("nan"),
    }
    return rep, taken
