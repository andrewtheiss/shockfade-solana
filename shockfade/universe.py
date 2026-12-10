"""The tradable universe: coins that have a live, orderable perp on Pacifica *right now* and that the account can size.

The signal is computed on Hyperliquid candles for every Hyperliquid perp (volume ranks are taken over that whole
universe, exactly as backtested). A shock is only acted on if the coin is also in the set built here, which is the
intersection of

* Hyperliquid's live (non-delisted) perps, the signal source, and
* Pacifica markets that pass every check below, evaluated from public endpoints (``/info``, ``/info/prices``, ``/book``).

Checks, in order (the first failure is recorded as the reason the coin is dropped):

1. ``instrument_type == "perpetual"`` and the ``orderbook`` execution mode is available (market orders need it)
2. not ``isolated_only`` (the runner sets cross leverage) and ``max_leverage`` >= the configured leverage
3. a mark price exists, and (mainnet only) it is within ``max_price_dev`` of the Hyperliquid price of the same name,
   a guard against two different assets sharing a ticker
4. the configured USD size, floored to the lot size, still meets ``min_order_size`` and ``max_order_size``, and lot
   rounding (always down, so never above the configured size) shrinks it by at most ``max_lot_loss``
5. the tick is at most ``max_tick_frac`` of the price, so the disaster stop can be placed at its intended level
6. the order book has both sides, a spread of at most ``max_spread_bps`` (kept well inside the order's ``slippage_percent`` cap) and at
   least ``depth_mult`` x the position size resting on each side within the top levels the API returns

Pacifica's ``/info`` has no halted flag; a market that is paused or empty shows up as a missing/empty book (check 6)
or is refused by the venue at order time (the runner records that as ``order refused``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from .data import Candle
from .venues.pacifica import Market, PacificaClient, PacificaError, floor_to


@dataclass
class UniverseRules:
    usd: Decimal
    leverage: int
    max_usd: Decimal
    max_price_dev: Decimal | None = Decimal("0.15")  # None disables (testnet prices are synthetic)
    max_lot_loss: Decimal = Decimal("0.30")
    max_tick_frac: Decimal = Decimal("0.005")
    max_spread_bps: Decimal = Decimal("40")
    depth_mult: Decimal = Decimal("5")
    check_books: bool = True


@dataclass
class Universe:
    tradable: dict[str, dict[str, Any]] = field(default_factory=dict)  # coin -> facts used (mark, spread_bps, depth, ...)
    dropped: dict[str, str] = field(default_factory=dict)  # coin -> reason (only coins that exist on Pacifica or HL)
    markets: dict[str, Market] = field(default_factory=dict)

    @property
    def symbols(self) -> set[str]:
        return set(self.tradable)

    def save(self, path: str | Path, now_ms: int) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"ts": now_ms, "tradable": self.tradable, "dropped": self.dropped}, indent=1, default=str))


def _book_stats(book: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal] | None:
    """(spread_bps, bid_depth_usd, ask_depth_usd) from a /book payload, or None if a side is empty."""
    try:
        bids, asks = book["l"]
        bb, ba = Decimal(bids[0]["p"]), Decimal(asks[0]["p"])
    except (KeyError, IndexError, ValueError, TypeError):
        return None
    if bb <= 0 or ba <= 0 or ba < bb:
        return None
    mid = (bb + ba) / 2
    spread = (ba - bb) / mid * 10_000
    depth = lambda side: sum((Decimal(x["p"]) * Decimal(x["a"]) for x in side), Decimal(0))  # noqa: E731
    return spread, depth(bids), depth(asks)


def build_universe(
    client: PacificaClient,
    hl_prices: dict[str, float],
    rules: UniverseRules,
) -> Universe:
    """``hl_prices``: coin -> latest Hyperliquid close for every live Hyperliquid perp (defines the signal side)."""
    markets = client.markets()
    marks = client.prices()
    uni = Universe(markets=markets)
    for coin in sorted(set(hl_prices) | set(markets)):
        m = markets.get(coin)
        if coin not in hl_prices:
            if m is not None and m.instrument_type == "perpetual":
                uni.dropped[coin] = "no Hyperliquid perp (no signal source)"
            continue
        if m is None:
            uni.dropped[coin] = "not listed on Pacifica"
            continue
        reason = _check_market(coin, m, marks.get(coin), hl_prices[coin], rules)
        if reason:
            uni.dropped[coin] = reason
            continue
        facts: dict[str, Any] = {"mark": marks[coin]["mark"], "lot": str(m.lot_size), "tick": str(m.tick_size),
                                 "min_usd": str(m.min_order_size), "max_leverage": m.max_leverage}
        if rules.check_books:
            try:
                stats = _book_stats(client.book(coin))
            except PacificaError as exc:
                uni.dropped[coin] = f"book unavailable: {exc}"[:120]
                continue
            if stats is None:
                uni.dropped[coin] = "empty or one-sided order book"
                continue
            spread, bid_d, ask_d = stats
            need = rules.usd * rules.depth_mult
            if spread > rules.max_spread_bps:
                uni.dropped[coin] = f"spread {spread:.1f} bps > {rules.max_spread_bps}"
                continue
            if min(bid_d, ask_d) < need:
                uni.dropped[coin] = f"thin book: top-level depth bid ${bid_d:.0f} / ask ${ask_d:.0f} < ${need:.0f}"
                continue
            facts.update(spread_bps=f"{spread:.1f}", bid_depth_usd=f"{bid_d:.0f}", ask_depth_usd=f"{ask_d:.0f}")
        uni.tradable[coin] = facts
    return uni


def _check_market(coin: str, m: Market, px: dict[str, Any] | None, hl_px: float, r: UniverseRules) -> str | None:
    if m.instrument_type != "perpetual":
        return f"not a perpetual ({m.instrument_type})"
    modes = getattr(m, "execution_modes", None)
    if modes is not None and "orderbook" not in modes:
        return f"no orderbook execution mode ({','.join(modes)})"
    if m.isolated_only:
        return "isolated-margin only"
    if m.max_leverage < r.leverage:
        return f"max leverage {m.max_leverage} < configured {r.leverage}"
    try:
        mark = Decimal(px["mark"]) if px else Decimal(0)
    except (KeyError, ValueError, ArithmeticError):
        mark = Decimal(0)
    if mark <= 0:
        return "no mark price"
    if r.max_price_dev is not None and hl_px > 0:
        dev = abs(mark / Decimal(str(hl_px)) - 1)
        if dev > r.max_price_dev:
            return f"price mismatch vs Hyperliquid ({dev:.0%}); possibly a different asset"
    if r.usd > r.max_usd:
        return f"configured size {r.usd} above max_usd {r.max_usd}"
    amt = floor_to(r.usd / mark, m.lot_size)
    notional = amt * mark
    if amt <= 0 or notional < m.min_order_size:
        return f"account size ${r.usd} rounds to ${notional:.2f}, below min order ${m.min_order_size}"
    if m.max_order_size and notional > m.max_order_size:
        return f"size above market max order ${m.max_order_size}"
    if (r.usd - notional) / r.usd > r.max_lot_loss:
        return f"lot size {m.lot_size} too coarse: ${r.usd} rounds to ${notional:.2f}"
    if m.tick_size / mark > r.max_tick_frac:
        return f"tick {m.tick_size} too coarse for price {mark}"
    return None


def hl_prices_from_series(series: dict[str, list[Candle]], newest: int | None = None) -> dict[str, float]:
    """Latest close per coin among coins whose series is current (a stale series means the coin is delisted/idle)."""
    top = newest if newest is not None else max((cs[-1].t for cs in series.values()), default=0)
    return {c: cs[-1].c for c, cs in series.items() if cs and cs[-1].t == top}
