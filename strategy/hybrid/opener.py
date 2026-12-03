"""HYBRID's opener routing (``autoresearch_trading_plan_hybrid_grid.md``, 2026-12-02).

The grid search gives each half its own SL/TP, and the user's decision is that a
half's SL/TP guards **the positions that half opened, on every bar, day or night**
(``exit_route="opener"`` in the wiring). ``router.RoutedExitRule`` routes by the
bar's session instead, so a night-opened lot held into the day would be checked by
the day half's rule; this module routes by the opener.

  * ``OpenerBook``          — which half ('DAY' / 'NIGHT') opened the current lot;
  * ``OpenerRoutedTrader``  — a ``RoutedTrader`` that writes the book: the half
    whose OPEN order filled; a live roll's re-open keeps the original opener;
  * ``OpenerRoutedExit``    — asks the opener's rule on every print; a lot with
    no recorded opener (one adopted by a live restart) falls back to the bar's
    session, as ``RoutedExitRule`` does.
"""
from typing import Any, Dict, Optional

from ...events import MarketEvent, OrderEvent
from ...exits.base import ExitRule, PositionState
from .router import Direction, RoutedTrader


class OpenerBook:
    # Tech: three slots — the half of the last resting OPEN order, the opener of
    #       the held lot, and (opener, sign) of the lot last flattened.
    # Why:  the trader writes it and the exit rule reads it; the engine hands an
    #       exit rule only a PositionState, which does not say who opened it.
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.pending: Optional[str] = None
        self.opener: Optional[str] = None
        self.closed: Optional[tuple] = None


class OpenerRoutedTrader(RoutedTrader):
    # Tech: RoutedTrader plus the book: note the session of every OPEN order
    #       placed; when a fill takes the position from flat to held, the opener
    #       is that session's half (or, for a roll's re-open on the same side, the
    #       opener of the lot the roll closed).
    # Why:  a fill arrives at the next print, which may fall in the other session
    #       (an order placed on a session's last bar), so the entry timestamp's
    #       session is not always the opener. The roll carry mirrors
    #       RoutedTrader.on_fill's entry carry: a roll is not a new decision.
    def __init__(self, day: Any, night: Any, *, book: OpenerBook):
        super().__init__(day, night)
        self.book = book

    def on_signal(
        self, direction: Direction, market: MarketEvent, *, strength: float = 1.0
    ) -> Optional[OrderEvent]:
        order = super().on_signal(direction, market, strength=strength)
        if order is not None and order.intent == "OPEN":
            self.book.pending = market.session
        return order

    def on_fill(self, side: str, quantity: int, **kw: Any) -> None:
        prev, reopen = self.position, self._roll_reopen
        super().on_fill(side, quantity, **kw)
        new = self.position
        if prev != 0 and new == 0:
            self.book.closed = (self.book.opener, 1 if prev > 0 else -1)
            self.book.opener = None
        elif prev == 0 and new != 0:
            carried = self.book.closed
            if reopen and carried is not None and carried[1] == (1 if new > 0 else -1):
                self.book.opener = carried[0]
            else:
                self.book.opener = self.book.pending
            self.book.closed = None


class OpenerRoutedExit(ExitRule):
    # Tech: hold an optional exit rule per half; on every print ask the rule of
    #       the half that opened the lot (the book), or of `market.session` when
    #       the book has no opener; a half without a rule never fires.
    # Why:  the grid's routing decision (module docstring). Asking only the
    #       opener's rule keeps a stateful trail's best price on that one rule,
    #       fed by every print of the lot. The fallback keeps an adopted lot
    #       guarded; `adoptable` follows the rules present, as RoutedExitRule's.
    def __init__(self, day: Optional[ExitRule], night: Optional[ExitRule], book: OpenerBook):
        self.halves: Dict[str, Optional[ExitRule]] = {"DAY": day, "NIGHT": night}
        self.book = book
        self.adoptable = all(r.adoptable for r in self.halves.values() if r is not None)

    def should_exit(
        self, position: PositionState, market: MarketEvent, *, bar_idx: int
    ) -> bool:
        rule = self.halves[self.book.opener or market.session]
        return False if rule is None else rule.should_exit(position, market, bar_idx=bar_idx)
