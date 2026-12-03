"""HYBRID's open gates (``autoresearch_trading_plan_hybrid_dd.md``, 2026-12-03).

The drawdown search changes only which positions may be OPENED. Two kinds:

  * ``HalfGate``  — one half's market filters: no new SHORT / LONG in the listed
    Dukas phases, no new LONG below a fast daily SMA;
  * ``LossPause`` — one for the whole strategy: after the closed trades' percent
    equity falls ``dd_pct`` from its peak, no new position for ``days`` days.

``GatedRoutedTrader`` asks them when a half's signal would open from flat. A close,
a stop and a live roll's re-open are never gated.
"""
from datetime import timedelta
from typing import Any, Dict, Optional, Sequence

from ...events import MarketEvent, OrderEvent
from .night_half.phase import PHASES, DailyCloses, DailyTrend, PhaseClock
from .opener import OpenerBook, OpenerRoutedTrader
from .router import Direction


class HalfGate:
    # Tech: an optional PhaseClock with the phases blocking each side, and an
    #       optional DailyTrend over log(day close / SMA_N) blocking LONGs when < 0.
    # Why:  both read only daily closes stamped at or before the asked time, so
    #       the gate is look-ahead free; no phase ('') or NaN never blocks, as in
    #       night iter22's emitter.
    def __init__(self, clock: Optional[PhaseClock] = None, block_short: Sequence[str] = (),
                 block_long: Sequence[str] = (), fast_sma: Optional[int] = None,
                 closes: Optional[DailyCloses] = None):
        bad = (set(block_short) | set(block_long)) - set(PHASES)
        if bad:
            raise ValueError(f"unknown phase(s) {sorted(bad)}; phases are {list(PHASES)}")
        if (block_short or block_long) and clock is None:
            raise ValueError("blocked phases need a phase clock")
        self.clock = clock
        self.blocked = {"SELL": frozenset(block_short), "BUY": frozenset(block_long)}
        self.fast = DailyTrend([f"day_c_sma{int(fast_sma)}"], closes=closes) if fast_sma is not None else None

    def allows(self, direction: Direction, timestamp: Any) -> bool:
        if self.blocked[direction] and self.clock.at(timestamp) in self.blocked[direction]:
            return False
        return not (direction == "BUY" and self.fast is not None and self.fast.at(timestamp)[0] < 0)


class LossPause:
    # Tech: running sum of closed trades' gross percent P&L and its peak; a close
    #       that leaves the sum `dd_pct` or more below the peak blocks opens until
    #       `days` calendar days later and restarts the peak at the current sum.
    # Why:  it needs only the strategy's own fills, so live can compute it. The
    #       11-26 equity pause needed the trades it had NOT taken to know when to
    #       resume, and its peak never reset, so it sat out for years; a fixed
    #       length with a reset peak cannot.
    def __init__(self, dd_pct: float, days: float):
        if not 0.0 < dd_pct < 1.0 or not days > 0:
            raise ValueError(f"loss pause needs 0 < dd_pct ({dd_pct}) < 1 and days ({days}) > 0")
        self.dd_pct, self.length = dd_pct, timedelta(days=days)
        self.equity = self.peak = 0.0
        self.until: Optional[Any] = None

    def closed(self, pct: float, timestamp: Any) -> None:
        self.equity += pct
        self.peak = max(self.peak, self.equity)
        if self.peak - self.equity >= self.dd_pct:
            self.until = timestamp + self.length
            self.peak = self.equity

    def allows(self, timestamp: Any) -> bool:
        return self.until is None or timestamp >= self.until


class GatedRoutedTrader(OpenerRoutedTrader):
    # Tech: a signal that would open from flat and that a gate refuses is passed
    #       on as HOLD; every closing fill reports its percent P&L to the pause.
    # Why:  HOLD cancels the resting order and places nothing, which is what a
    #       refused open must do (SPEC §4.4). Gating here leaves both halves'
    #       emitters and traders untouched. A roll leg is skipped on both sides:
    #       its re-open carries an existing lot, and its close is not a result.
    def __init__(self, day: Any, night: Any, *, book: OpenerBook,
                 gates: Dict[str, Optional[HalfGate]], pause: Optional[LossPause] = None):
        super().__init__(day, night, book=book)
        self.gates, self.pause = gates, pause

    def on_signal(
        self, direction: Direction, market: MarketEvent, *, strength: float = 1.0
    ) -> Optional[OrderEvent]:
        if direction != "HOLD" and self.position == 0 and not self._rolling:
            gate = self.gates[market.session]
            if ((gate is not None and not gate.allows(direction, market.timestamp))
                    or (self.pause is not None and not self.pause.allows(market.timestamp))):
                direction = "HOLD"
        return super().on_signal(direction, market, strength=strength)

    def on_fill(self, side: str, quantity: int, **kw: Any) -> None:
        prev, entry = self.position, self.entry_price
        super().on_fill(side, quantity, **kw)
        if self.pause is not None and prev != 0 and self.position == 0 and not self._rolling:
            sign = 1 if prev > 0 else -1
            self.pause.closed(sign * (kw["fill_price"] - entry) / entry, kw["timestamp"])
