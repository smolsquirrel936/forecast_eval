"""Hybrid drawdown search setup (autoresearch_trading_plan_hybrid_dd.md): per-half open gates and the loss pause."""
import pandas as pd
import pytest

from forecast_eval.events import MarketEvent
from forecast_eval.execution import Execution
from forecast_eval.strategy.hybrid.gates import GatedRoutedTrader, HalfGate, LossPause
from forecast_eval.strategy.hybrid.opener import OpenerRoutedTrader
from forecast_eval.strategy.hybrid.router import RoutedTrader
from forecast_eval.strategy.hybrid.wiring import make_strategy

# every gate off (the adopted package has them on since 2026-12-03)
OFF = dict(day_phase_source="off", day_phase_block_short="", day_phase_block_long="", night_phase_source="off",
           night_phase_block_short="", night_phase_block_long="", day_fast_sma=None, night_fast_sma=None,
           pause_dd_pct=None, pause_days=None)
T = pd.Timestamp("2025-03-10 10:00:00")
DAY = pd.Timedelta(days=1)


class Clock:
    def __init__(self, phase):
        self.phase = phase

    def at(self, ts):
        return self.phase


def _mkt(price=1000.0, ts=T, session="DAY"):
    return MarketEvent(timestamp=ts, price=price, volume=1, session=session)


def _trader(**kw):
    return make_strategy(warmup_bars=15000, **{**OFF, **kw})["make_trader"](Execution(fee_rate=0.0))


def _fill(tr, side, price, ts=T):
    tr.on_fill(side, 1, fill_price=price, bar_idx=1, timestamp=ts)


def test_gates_off_build_the_ungated_trader():
    assert type(_trader()) is RoutedTrader
    assert type(_trader(exit_route="opener")) is OpenerRoutedTrader


def test_day_gate_blocks_day_opens_only():
    tr = _trader(day_phase_source="day", day_phase_block_short="bullish,warning", day_phase_block_long="bearish")
    assert isinstance(tr, GatedRoutedTrader) and tr.gates["NIGHT"] is None
    tr.gates["DAY"].clock = Clock("bullish")
    assert tr.on_signal("SELL", _mkt()) is None
    assert tr.on_signal("SELL", _mkt(session="NIGHT")).intent == "OPEN"
    assert tr.on_signal("BUY", _mkt()).intent == "OPEN"
    _fill(tr, "BUY", 1000.0)
    assert tr.on_signal("SELL", _mkt()).intent == "CLOSE"          # a close is never gated


def test_a_refused_open_cancels_the_resting_order():
    tr = _trader(day_phase_source="day", day_phase_block_short="bullish")
    tr.gates["DAY"].clock = Clock("bullish")
    tr.on_signal("BUY", _mkt())
    tr.on_signal("SELL", _mkt())
    assert tr.halves["DAY"].execution.check_fill(_mkt(ts=T + pd.Timedelta(minutes=1))) is None


def test_fast_sma_blocks_longs_below_it():
    g = HalfGate(fast_sma=10)
    below = pd.Timestamp("2025-04-08 10:00")      # the April 2025 crash
    above = pd.Timestamp("2025-07-01 10:00")
    assert not g.allows("BUY", below) and g.allows("SELL", below) and g.allows("BUY", above)


def test_fast_sma_reads_no_later_close():
    g = HalfGate(fast_sma=10)
    ts = g.fast._ts
    i = len(ts) // 2
    t = pd.Timestamp(ts[i])
    assert g.fast.at(t - pd.Timedelta(minutes=1))[0] == g.fast._vals[i - 1][0]
    assert g.fast.at(t)[0] == g.fast._vals[i][0]


def test_pause_starts_after_the_drop_ends_by_itself_and_resets_the_peak():
    p = LossPause(0.05, 10)
    p.closed(0.03, T)
    p.closed(-0.04, T)
    assert p.allows(T)                                   # 4 % below the peak
    p.closed(-0.02, T + DAY)
    assert not p.allows(T + 2 * DAY) and not p.allows(T + 10 * DAY)
    assert p.allows(T + 11 * DAY)
    p.closed(-0.04, T + 12 * DAY)
    assert p.allows(T + 12 * DAY)                        # measured from the restarted peak


def test_pause_is_fed_by_fills_and_blocks_both_halves():
    tr = _trader(pause_dd_pct=0.05, pause_days=10)
    tr.on_signal("SELL", _mkt())
    _fill(tr, "SELL", 1000.0)
    assert tr.on_signal("BUY", _mkt(1060.0)).intent == "CLOSE"
    _fill(tr, "BUY", 1060.0)                             # short loses 6 %
    later = T + DAY
    assert tr.on_signal("BUY", _mkt(ts=later)) is None
    assert tr.on_signal("SELL", _mkt(ts=later, session="NIGHT")) is None
    assert tr.on_signal("SELL", _mkt(ts=T + 11 * DAY)).intent == "OPEN"


def test_a_roll_is_neither_a_result_nor_gated():
    tr = _trader(pause_dd_pct=0.05, pause_days=10, day_phase_source="day", day_phase_block_long="bearish")
    tr.gates["DAY"].clock = Clock("recovery")
    tr.on_signal("BUY", _mkt())
    _fill(tr, "BUY", 1000.0)
    tr.gates["DAY"].clock = Clock("bearish")
    with tr.rolling():
        _fill(tr, "SELL", 900.0)
        assert tr.on_signal("BUY", _mkt(901.0)).intent == "OPEN"
    assert tr.pause.until is None


def test_each_trader_gets_its_own_pause():
    s = make_strategy(warmup_bars=15000, pause_dd_pct=0.05, pause_days=10)
    a, b = s["make_trader"](Execution(fee_rate=0.0)), s["make_trader"](Execution(fee_rate=0.0))
    assert a.pause is not b.pause


@pytest.mark.parametrize("bad", [
    dict(pause_dd_pct=0.05),
    dict(pause_days=10),
    dict(pause_dd_pct=5, pause_days=10),
    dict(day_phase_block_long="bearish"),                         # no clock
    dict(day_phase_source="day", day_phase_block_long="sideways"),
])
def test_refused(bad):
    with pytest.raises(ValueError):
        s = make_strategy(warmup_bars=15000, **{**OFF, **bad})
        s["make_trader"](Execution(fee_rate=0.0))
