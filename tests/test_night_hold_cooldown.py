"""night's Trader gates from the iter28 drawdown study (hold28_cool28, 2027-01-02).

``min_hold_signals``: a signal cannot close a position for N forecasts after its
entry fill. ``loss_cooldown_signals``: no signal opens for N forecasts after a
losing close. Both off at 0; exits (stop, trail) bypass both; a roll's re-open
keeps the hold count and a roll's close never arms the cooldown.
"""
import pandas as pd

from forecast_eval.events import MarketEvent
from forecast_eval.execution import Execution
from forecast_eval.strategy.night import wiring
from forecast_eval.strategy.night.trader import Trader

T0 = pd.Timestamp("2026-09-10 20:00:00")


def _market(price=17000.0):
    return MarketEvent(timestamp=T0, price=price, volume=1, session="NIGHT")


def _trader(**kw):
    return Trader(Execution(fee_rate=0.0), tick_size=1.0, aggression_ticks=0, **kw)


def _long(tr, price=17000.0):
    tr.on_fill("BUY", 1, fill_price=price, bar_idx=1, timestamp=T0)


def test_gates_off_close_and_open_as_before():
    tr = _trader()
    assert tr.on_signal("SELL", _market()).intent == "OPEN"
    tr.on_fill("SELL", 1, fill_price=17000.0, bar_idx=1, timestamp=T0)
    assert tr.on_signal("BUY", _market()).intent == "CLOSE"
    tr.on_fill("BUY", 1, fill_price=17100.0, bar_idx=2, timestamp=T0)   # losing close
    assert tr.on_signal("BUY", _market()).intent == "OPEN"


def test_min_hold_ignores_closing_signals_for_n_forecasts():
    tr = _trader(min_hold_signals=2)
    _long(tr)
    assert tr.on_signal("SELL", _market()) is None      # forecast 1
    assert tr.on_signal("HOLD", _market()) is None      # forecast 2
    assert tr.on_signal("SELL", _market()).intent == "CLOSE"


def test_min_hold_never_blocks_an_exit_rule_close():
    tr = _trader(min_hold_signals=28)
    _long(tr)
    assert tr.on_signal("SELL", _market()) is None
    assert tr.submit_exit(_market()).intent == "CLOSE"


def test_losing_close_starts_a_cooldown_a_winning_one_does_not():
    tr = _trader(loss_cooldown_signals=2)
    _long(tr, 17000.0)
    tr.on_fill("SELL", 1, fill_price=16900.0, bar_idx=2, timestamp=T0)
    assert tr.on_signal("BUY", _market()) is None
    assert tr.on_signal("HOLD", _market()) is None
    assert tr.on_signal("BUY", _market()).intent == "OPEN"
    tr.on_fill("BUY", 1, fill_price=17000.0, bar_idx=3, timestamp=T0)
    tr.on_fill("SELL", 1, fill_price=17100.0, bar_idx=4, timestamp=T0)
    assert tr.on_signal("BUY", _market()).intent == "OPEN"


def test_a_roll_keeps_the_hold_count_and_never_arms_the_cooldown():
    tr = _trader(min_hold_signals=2, loss_cooldown_signals=5)
    _long(tr, 17000.0)
    assert tr.on_signal("HOLD", _market()) is None      # forecast 1
    assert tr.on_signal("HOLD", _market()) is None      # forecast 2
    with tr.rolling():                                  # close at a loss, re-open
        tr.submit_exit(_market(16900.0))
        tr.on_fill("SELL", 1, fill_price=16900.0, bar_idx=3, timestamp=T0)
        tr.on_signal("BUY", _market(16950.0))
    tr.on_fill("BUY", 1, fill_price=16950.0, bar_idx=4, timestamp=T0)
    assert tr.position == 1 and tr.entry_price == 17000.0
    assert tr.on_signal("SELL", _market()).intent == "CLOSE"


def test_package_defaults_are_the_adopted_setup():
    p = wiring.PARAMS
    assert (p["min_hold_signals"], p["loss_cooldown_signals"]) == (28, 28)
    assert (p["stop_pct"], p["tp_arm_pct"], p["tp_trail_pct"]) == (0.05, 0.07, 0.03)
    assert p["tp_giveback_frac"] is None
    assert (p["checkpoint"], p["context_length"], p["horizon_bars"],
            p["stride_bars"]) == ("mistralai/Timestral-209M", 4096, 120, 30)
    assert (p["buy_threshold"], p["sell_threshold"]) == (0.00018, -0.00018)
