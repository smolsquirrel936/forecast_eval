"""HYBRID's fixed take-profit target (``autoresearch_trading_plan_hybrid_sltp.md``, 2026-12-02).

Closes the position as soon as it is ``target_pct`` in its favour from the entry
price, on any print, day or night. The hybrid SL/TP search tries it as the
"fixed profit target" form next to the trailing profit lock and no take profit.
"""
from ...events import MarketEvent
from ...exits.base import ExitRule, PositionState


class EntryPercentTarget(ExitRule):
    # Tech: reads only the side and the entry price, so a restart that adopts a
    #       held lot can run it unchanged.
    # Why:  ExitRule.adoptable's contract (exits/base.py): a rule that never
    #       reads entry_bar_idx / entry_timestamp is safe against an adopted lot.
    adoptable = True

    def __init__(self, target_pct: float):
        # Tech: require a fraction above zero.
        # Why:  zero or less would fire at entry or on a loss; 1.0 or more is a
        #       typed percent (5 for 5 %) rather than the fraction the other
        #       exits take (stop_pct 0.05).
        if not 0.0 < target_pct < 1.0:
            raise ValueError(f"target_pct {target_pct} must be a fraction in (0, 1)")
        self.target_pct = float(target_pct)

    def should_exit(self, position: PositionState, market: MarketEvent, *, bar_idx: int) -> bool:
        # Tech: the gain in the position's favour, against target_pct of entry.
        # Why:  one code path for both sides, like EntryPercentStop's loss test.
        sign = 1.0 if position.side == "LONG" else -1.0
        return sign * (market.price - position.entry_price) >= self.target_pct * position.entry_price
