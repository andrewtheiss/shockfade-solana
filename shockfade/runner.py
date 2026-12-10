"""Hourly runner: Hyperliquid candles -> shock signal -> Pacifica (Solana) orders.

DRY-RUN IS THE DEFAULT. Nothing is ever POSTed unless the config says ``live`` (see ``Config.from_env``: both
``SHOCKFADE_LIVE=1`` and the ``--live`` flag are required). Every built order, signed and self-verified, is
appended to the run log whether or not it was sent.

One cycle (``run_once``), meant to run a few minutes after each UTC hour:
1. read venue positions (the venue is the source of truth; the local state only remembers *when* we opened)
2. close positions that have been open ``hold_h`` hours (reduce-only market order, full venue size)
3. check the signal data is fresh (newest candle == the hour that just closed)
3b. rebuild the tradable universe (``universe.py``: Pacifica perps that pass size/lot/tick/spread/depth checks, intersected
   with Hyperliquid perps); signals on any other coin are dropped and logged as ``signal filtered``
4. for each remaining shock on the latest closed hour, in time order: skip coins already held,
   and anything beyond ``max_positions``; size from ``usd_per_position``; open with an attached disaster stop
5. save state
Halts: kill file present, daily loss over ``daily_loss_halt_usd`` (entries only; exits always run).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from .data import DAY_MS, HOUR_MS, Candle
from .signal import Params, Shock, latest_shocks
from .universe import UniverseRules, build_universe, hl_prices_from_series
from .venues.pacifica import PacificaClient, PacificaError, PacificaTrader
from .venues.signing import AgentSigner

SeriesProvider = Callable[[int], dict[str, list[Candle]]]


def load_dotenv(path: str | Path = ".env") -> None:
    """Minimal .env reader (KEY=VALUE, # comments). Existing environment variables win."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class Config:
    api_url: str = "https://test-api.pacifica.fi/api/v1"
    account: str = ""
    agent_keypair_path: str = ""
    usd_per_position: Decimal = Decimal("20")
    max_positions: int = 3
    hold_h: int = 24
    stop_loss_pct: Decimal | None = Decimal("0.10")  # disaster stop only, not tuned (see README)
    leverage: int = 3
    slippage_percent: str = "0.5"
    max_usd: Decimal = Decimal("50")
    daily_loss_halt_usd: Decimal = Decimal("30")
    state_path: str = "state/state.json"
    kill_file: str = "state/KILL"
    log_path: str = "state/orders.jsonl"
    candle_cache: str = "data/live_candles.json"
    universe_path: str = "state/universe.json"
    max_spread_bps: Decimal = Decimal("40")
    depth_mult: Decimal = Decimal("5")
    live: bool = False

    @classmethod
    def from_env(cls, *, live_flag: bool = False) -> Config:
        e = os.environ.get
        c = cls(
            api_url=e("PACIFICA_API_URL", cls.api_url),
            account=e("PACIFICA_ACCOUNT", ""),
            agent_keypair_path=e("PACIFICA_AGENT_KEYPAIR_PATH", ""),
            usd_per_position=Decimal(e("SHOCKFADE_USD_PER_POSITION", "20")),
            max_positions=int(e("SHOCKFADE_MAX_POSITIONS", "3")),
            hold_h=int(e("SHOCKFADE_HOLD_H", "24")),
            leverage=int(e("SHOCKFADE_LEVERAGE", "3")),
            slippage_percent=e("SHOCKFADE_SLIPPAGE_PERCENT", "0.5"),
            max_usd=Decimal(e("SHOCKFADE_MAX_USD", "50")),
            daily_loss_halt_usd=Decimal(e("SHOCKFADE_DAILY_LOSS_HALT_USD", "30")),
            max_spread_bps=Decimal(e("SHOCKFADE_MAX_SPREAD_BPS", "40")),
            depth_mult=Decimal(e("SHOCKFADE_DEPTH_MULT", "5")),
        )
        sd = e("SHOCKFADE_STATE_DIR")  # optional: keep testnet and mainnet state apart
        if sd:
            c.state_path, c.kill_file, c.log_path = f"{sd}/state.json", f"{sd}/KILL", f"{sd}/orders.jsonl"
            c.universe_path = f"{sd}/universe.json"
        stop = e("SHOCKFADE_STOP_LOSS_PCT", "0.10")
        c.stop_loss_pct = Decimal(stop) if stop and Decimal(stop) > 0 else None
        c.live = live_flag and e("SHOCKFADE_LIVE") == "1"
        return c

    @property
    def is_mainnet(self) -> bool:
        return "test" not in self.api_url


@dataclass
class State:
    opened: dict[str, dict[str, Any]] = field(default_factory=dict)  # symbol -> {"t_open_ms", "side", "signal_t"}
    signaled: list[list] = field(default_factory=list)  # [[coin, t], ...] already acted on
    day: int = 0
    day_start_equity: str | None = None

    @classmethod
    def load(cls, path: str | Path) -> State:
        p = Path(path)
        return cls(**json.loads(p.read_text())) if p.exists() else cls()

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.__dict__, indent=1))


@dataclass
class CycleReport:
    now_ms: int
    live: bool
    closed: list[str] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _log_orders(path: str | Path, trader: PacificaTrader, start: int, live: bool) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as fh:
        for rec in trader.log[start:]:
            fh.write(json.dumps({"ts": int(time.time() * 1000), "live": live, "sent": rec.sent, "op": rec.op, "path": rec.path,
                                 "body": rec.body, "message": rec.message, "signature_ok": rec.signature_ok,
                                 "response": rec.response}) + "\n")


def run_once(
    cfg: Config,
    client: PacificaClient,
    trader: PacificaTrader,
    series_provider: SeriesProvider,
    *,
    now_ms: int | None = None,
    params: Params = Params(),
) -> CycleReport:
    now_ms = now_ms or int(time.time() * 1000)
    rep = CycleReport(now_ms=now_ms, live=not trader.dry_run)
    state = State.load(cfg.state_path)
    log_start = len(trader.log)

    # 1. venue truth
    venue = {p.symbol: p for p in client.positions(cfg.account)}
    for sym in list(state.opened):
        if sym not in venue:
            rep.notes.append(f"{sym}: no longer on the venue (stopped out or closed elsewhere); forgetting it")
            del state.opened[sym]
    for sym in venue:
        if sym not in state.opened:
            rep.notes.append(f"{sym}: position on the venue that this runner did not open; leaving it alone")

    # 2. time exits
    for sym, meta in list(state.opened.items()):
        if now_ms - meta["t_open_ms"] >= cfg.hold_h * HOUR_MS and sym in venue:
            trader.close_position(venue[sym])
            rep.closed.append(sym)
            del state.opened[sym]

    # daily loss halt (entries only)
    halted = Path(cfg.kill_file).exists()
    if halted:
        rep.notes.append("kill file present: no new entries")
    day = now_ms // DAY_MS
    try:
        equity = Decimal(client.account(cfg.account)["account_equity"])
        if state.day != day or state.day_start_equity is None:
            state.day, state.day_start_equity = day, str(equity)
        if Decimal(state.day_start_equity) - equity >= cfg.daily_loss_halt_usd:
            halted = True
            rep.notes.append(f"daily loss halt: equity {equity} vs day start {state.day_start_equity}")
    except (PacificaError, KeyError, ValueError) as exc:
        rep.notes.append(f"account equity unavailable ({exc}); daily-loss halt not evaluated")

    # 3-4. entries
    uni = None
    if not halted:
        series = series_provider(now_ms)
        expected = (now_ms // HOUR_MS - 1) * HOUR_MS  # open time of the hour that just closed
        newest = max((cs[-1].t for cs in series.values()), default=0)
        if newest != expected:
            rep.notes.append(f"signal data not fresh (newest candle {newest}, expected {expected}); no entries")
        else:
            # Tradable universe, rebuilt every cycle (hourly, and at startup) from Pacifica's live markets and books.
            # Fail closed: if it cannot be built, no entries this cycle (exits above already ran).
            try:
                uni = build_universe(client, hl_prices_from_series(series, newest), UniverseRules(
                    usd=cfg.usd_per_position, leverage=cfg.leverage, max_usd=cfg.max_usd,
                    max_price_dev=Decimal("0.15") if cfg.is_mainnet else None,
                    max_spread_bps=cfg.max_spread_bps, depth_mult=cfg.depth_mult))
            except (PacificaError, KeyError, ValueError) as exc:
                uni = None
                rep.notes.append(f"tradable universe unavailable ({exc}); no entries this cycle")
        if uni is not None:
            trader._markets = uni.markets  # refresh cached lot/tick/min sizes so orders use current market rules
            uni.save(cfg.universe_path, now_ms)
            rep.notes.append(f"tradable universe: {len(uni.tradable)} coins ({' '.join(sorted(uni.tradable))})")
            marks = client.prices()
            done = {tuple(x) for x in state.signaled}
            slots = cfg.max_positions - len(venue) + len(rep.closed)
            all_shocks: list[Shock] = latest_shocks(series, params)
            shocks = [s for s in all_shocks if s.coin in uni.tradable]
            for s in all_shocks:
                if s.coin not in uni.tradable:  # never traded; kept visible so the filter is auditable
                    rep.notes.append(f"signal filtered: {s.coin} {s.side} z={s.z:.1f} - {uni.dropped.get(s.coin, 'not tradable')}")
            for s in shocks:
                if (s.coin, s.t) in done:
                    rep.skipped.append((s.coin, "already acted on this signal"))
                    continue
                if s.coin in venue and s.coin not in rep.closed:
                    rep.skipped.append((s.coin, "position already open"))
                    continue
                if slots <= 0:
                    rep.skipped.append((s.coin, "max_positions reached"))
                    continue
                try:
                    ref = Decimal(marks[s.coin]["mark"])
                    trader.set_leverage(s.coin, cfg.leverage)
                    trader.open_market(s.coin, s.side, cfg.usd_per_position, ref, stop_loss_pct=cfg.stop_loss_pct)
                except (PacificaError, KeyError) as exc:
                    rep.skipped.append((s.coin, f"order refused: {exc}"))
                    continue
                state.opened[s.coin] = {"t_open_ms": now_ms, "side": s.side, "signal_t": s.t}
                state.signaled.append([s.coin, s.t])
                rep.opened.append(s.coin)
                slots -= 1
            state.signaled = state.signaled[-500:]

    _log_orders(cfg.log_path, trader, log_start, rep.live)
    state.save(cfg.state_path)
    return rep


def build_trader(cfg: Config, signer: AgentSigner, client: PacificaClient) -> PacificaTrader:
    if cfg.live and cfg.is_mainnet and os.environ.get("SHOCKFADE_I_UNDERSTAND_MAINNET") != "1":
        raise SystemExit("refusing mainnet: set SHOCKFADE_I_UNDERSTAND_MAINNET=1 as well (real funds)")
    return PacificaTrader(client=client, signer=signer, dry_run=not cfg.live, slippage_percent=cfg.slippage_percent,
                          max_usd=cfg.max_usd)
