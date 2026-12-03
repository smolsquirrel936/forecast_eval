"""Hybrid SL/TP search setup (autoresearch_trading_plan_hybrid_sltp.md): the fixed target, the
position-wide stop / trail / target knobs, and night iter22's phase gate in the night half."""
from datetime import datetime

import pytest

from forecast_eval.events import MarketEvent
from forecast_eval.exits.any_of import AnyOf
from forecast_eval.exits.base import PositionState
from forecast_eval.exits.pct_stop import EntryPercentStop
from forecast_eval.exits.profit_trail import ProfitTrail
from forecast_eval.strategy.hybrid.router import RoutedExitRule
from forecast_eval.strategy.hybrid.target import EntryPercentTarget
from forecast_eval.strategy.hybrid.wiring import make_strategy

TS = datetime(2026, 11, 20, 10, 0)
NIGHT22 = dict(night_checkpoint="ridge_h1140_front.json", night_phase_source="day", night_phase_fast=75,
               night_phase_slow=200, night_phase_block_short="bullish,warning",
               night_phase_block_long="bearish,distribution", day_stop_pct=None, night_stop_pct=None)
NO_NIGHT_EXITS = dict(night_tp_arm_pct=None, night_tp_trail_pct=None, night_tp_trail_min_pct=None,
                      night_tp_trail_span=None)


def _pos(side, entry=1000.0):
    return PositionState(side=side, size=1, entry_price=entry, entry_bar_idx=0, entry_timestamp=TS)


def _mkt(price, session="DAY"):
    return MarketEvent(timestamp=TS, price=price, volume=1, session=session)


def test_target_fires_at_the_target_for_both_sides():
    t = EntryPercentTarget(0.05)
    assert not t.should_exit(_pos("LONG"), _mkt(1049.0), bar_idx=0)
    assert t.should_exit(_pos("LONG"), _mkt(1050.0), bar_idx=0)
    assert not t.should_exit(_pos("SHORT"), _mkt(951.0), bar_idx=0)
    assert t.should_exit(_pos("SHORT"), _mkt(950.0), bar_idx=0)
    assert not t.should_exit(_pos("LONG"), _mkt(900.0), bar_idx=0)  # a loss never fires it
    assert t.adoptable


@pytest.mark.parametrize("bad", [0.0, -0.01, 1.0, 5])
def test_target_refuses_a_non_fraction(bad):
    with pytest.raises(ValueError):
        EntryPercentTarget(bad)


def test_the_position_wide_knobs_are_off_by_default():
    s = make_strategy(warmup_bars=15000)
    assert isinstance(s["exit_rule"], RoutedExitRule)
    assert s["params"]["stop_pct"] is None and s["params"]["tp_target_pct"] is None


def test_position_wide_stop_and_trail_replace_the_halves():
    s = make_strategy(warmup_bars=15000, **NIGHT22, **NO_NIGHT_EXITS, stop_pct=0.05, tp_arm_pct=0.07,
                      tp_trail_pct=0.04, tp_trail_min_pct=0.032, tp_trail_span=0.10)
    rule = s["exit_rule"]
    assert isinstance(rule, AnyOf)
    kinds = [type(r) for r in rule.rules]
    assert kinds == [EntryPercentStop, ProfitTrail]
    assert rule.rules[1].trail_min_pct == 0.032 and rule.rules[1].trail_span_pct == 0.10
    # the stop fires on a DAY print for a position whichever half opened it
    assert rule.should_exit(_pos("LONG"), _mkt(949.0, "DAY"), bar_idx=0)
    assert rule.should_exit(_pos("LONG"), _mkt(949.0, "NIGHT"), bar_idx=0)


def test_position_wide_target_alone():
    s = make_strategy(warmup_bars=15000, **NIGHT22, **NO_NIGHT_EXITS, tp_target_pct=0.07)
    assert isinstance(s["exit_rule"], EntryPercentTarget)


def test_no_exit_at_all_is_none():
    s = make_strategy(warmup_bars=15000, **NIGHT22, **NO_NIGHT_EXITS)
    assert s["exit_rule"] is None


@pytest.mark.parametrize("extra", [
    dict(stop_pct=0.05, night_stop_pct=0.05),                      # stop beside a half's stop
    dict(tp_target_pct=0.05),                                       # target beside the night trail (defaults on)
    dict(**NO_NIGHT_EXITS, tp_target_pct=0.05, tp_arm_pct=0.07, tp_trail_pct=0.04),  # target beside the shared trail
    dict(tp_arm_pct=0.07, tp_trail_pct=0.04),                       # shared trail beside the night trail
])
def test_mixed_scopes_are_refused(extra):
    with pytest.raises(ValueError):
        make_strategy(warmup_bars=15000, **extra)


def test_night_phase_gate_wires_the_open_gate():
    from forecast_eval.execution import Execution
    s = make_strategy(warmup_bars=15000, **NIGHT22)
    trader = s["make_trader"](Execution(fee_rate=0.0002))
    night = trader.halves["NIGHT"]
    assert night.open_gate is not None
    assert trader.halves["DAY"].__dict__.get("open_gate") is None
    em = s["emitter"].halves["NIGHT"]
    assert em.phase_block_short == frozenset({"bullish", "warning"})
    assert em.phase_block_long == frozenset({"bearish", "distribution"})
    assert night.open_gate == em.open_allowed


def test_night_phase_list_without_source_is_refused():
    with pytest.raises(ValueError):
        make_strategy(warmup_bars=15000, night_phase_source="off", night_phase_block_long="bearish")
