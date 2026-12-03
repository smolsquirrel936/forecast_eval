"""Hybrid SL/TP grid setup (autoresearch_trading_plan_hybrid_grid.md): each half's own
stop / trail / fixed target, routed to the lots that half opened, on every bar."""
import pandas as pd
import pytest

from forecast_eval.events import MarketEvent
from forecast_eval.execution import Execution
from forecast_eval.exits.any_of import AnyOf
from forecast_eval.exits.base import PositionState
from forecast_eval.exits.pct_stop import EntryPercentStop
from forecast_eval.strategy.hybrid.day_half.trader import Trader as DayHalfTrader
from forecast_eval.strategy.hybrid.night_half.trader import Trader as NightHalfTrader
from forecast_eval.strategy.hybrid.opener import OpenerBook, OpenerRoutedExit, OpenerRoutedTrader
from forecast_eval.strategy.hybrid.router import RoutedExitRule
from forecast_eval.strategy.hybrid.target import EntryPercentTarget
from forecast_eval.strategy.hybrid.wiring import make_strategy

T_DAY = pd.Timestamp("2026-11-20 13:44:00")
T_NIGHT = pd.Timestamp("2026-11-20 15:00:00")
T_ROLL = pd.Timestamp("2026-11-18 12:45:00")
NO_NIGHT_TRAIL = dict(night_tp_arm_pct=None, night_tp_trail_pct=None, night_tp_trail_min_pct=None,
                      night_tp_trail_span=None)


def _mkt(price, ts=T_DAY, session="DAY"):
    return MarketEvent(timestamp=ts, price=price, volume=1, session=session)


def _pos(side="LONG", entry=1000.0):
    return PositionState(side=side, size=1, entry_price=entry, entry_bar_idx=0,
                         entry_timestamp=T_DAY.to_pydatetime())


def _trader(book):
    ex = Execution(fee_rate=0.0)
    return OpenerRoutedTrader(DayHalfTrader(ex, aggression_ticks=0),
                              NightHalfTrader(ex, aggression_ticks=0), book=book)


def test_opener_is_the_half_whose_open_order_filled_even_across_sessions():
    book = OpenerBook(); tr = _trader(book)
    assert tr.on_signal("BUY", _mkt(1000.0)).intent == "OPEN"        # day half, last day bar
    tr.on_fill("BUY", 1, fill_price=1001.0, bar_idx=1, timestamp=T_NIGHT)  # fills at night
    assert book.opener == "DAY"
    tr.on_fill("SELL", 1, fill_price=1002.0, bar_idx=2, timestamp=T_NIGHT)
    assert book.opener is None and book.closed == ("DAY", 1)
    assert tr.on_signal("SELL", _mkt(1002.0, T_NIGHT, "NIGHT")).intent == "OPEN"
    tr.on_fill("SELL", 1, fill_price=1001.0, bar_idx=3, timestamp=T_NIGHT)
    assert book.opener == "NIGHT"


def test_a_roll_re_open_keeps_the_opener():
    book = OpenerBook(); tr = _trader(book)
    tr.on_signal("BUY", _mkt(1000.0, T_NIGHT, "NIGHT"))
    tr.on_fill("BUY", 1, fill_price=1000.0, bar_idx=1, timestamp=T_NIGHT)
    with tr.rolling():
        tr.on_fill("SELL", 1, fill_price=1010.0, bar_idx=-1, timestamp=T_ROLL)
        assert tr.on_signal("BUY", _mkt(1011.0, T_ROLL)) is not None   # placed in the DAY session
    tr.on_fill("BUY", 1, fill_price=1012.0, bar_idx=5, timestamp=T_ROLL)
    assert book.opener == "NIGHT"


def test_exit_asks_the_openers_rule_on_every_bar():
    book = OpenerBook()
    rule = OpenerRoutedExit(None, EntryPercentStop(stop_pct=0.05), book)
    book.opener = "NIGHT"
    assert rule.should_exit(_pos(), _mkt(949.0, T_DAY, "DAY"), bar_idx=0)        # night stop on a day bar
    book.opener = "DAY"
    assert not rule.should_exit(_pos(), _mkt(900.0, T_NIGHT, "NIGHT"), bar_idx=0)  # day half has no rule
    book.opener = None                                                              # adopted lot
    assert rule.should_exit(_pos(), _mkt(949.0, T_NIGHT, "NIGHT"), bar_idx=0)


def test_defaults_keep_session_routing():
    s = make_strategy(warmup_bars=15000)
    assert s["params"]["exit_route"] == "session"
    assert isinstance(s["exit_rule"], RoutedExitRule)
    assert s["params"]["day_tp_target_pct"] is None and s["params"]["night_tp_target_pct"] is None


def test_opener_route_wires_one_book_into_trader_and_exit():
    s = make_strategy(warmup_bars=15000, exit_route="opener", day_stop_pct=0.03,
                      day_tp_target_pct=0.05, night_stop_pct=0.05)
    rule = s["exit_rule"]
    assert isinstance(rule, OpenerRoutedExit)
    day = rule.halves["DAY"]
    assert isinstance(day, AnyOf) and [type(r) for r in day.rules] == [EntryPercentStop, EntryPercentTarget]
    tr = s["make_trader"](Execution(fee_rate=0.0))
    assert isinstance(tr, OpenerRoutedTrader) and tr.book is rule.book
    rule.book.opener = "DAY"
    s["make_trader"](Execution(fee_rate=0.0))
    assert rule.book.opener is None                                   # reset per trader


def test_no_exit_on_either_half_is_none():
    s = make_strategy(warmup_bars=15000, exit_route="opener", day_stop_pct=None, night_stop_pct=None, **NO_NIGHT_TRAIL)
    assert s["exit_rule"] is None


@pytest.mark.parametrize("extra", [
    dict(exit_route="bar"),
    dict(day_tp_target_pct=0.05, day_tp_arm_pct=0.07, day_tp_trail_pct=0.04),   # target beside own trail
    dict(night_tp_target_pct=0.05),                                             # night trail on by default
    dict(**NO_NIGHT_TRAIL, tp_target_pct=0.05, day_tp_target_pct=0.05),         # position-wide beside a half's
])
def test_refused(extra):
    with pytest.raises(ValueError):
        make_strategy(warmup_bars=15000, **extra)
