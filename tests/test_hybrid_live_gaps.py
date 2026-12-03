"""What the adopted hybrid needs beyond its backtest (2026-12-03): daily closes that
follow the live bars, and a night trail a restart can restore."""
import numpy as np
import pandas as pd
import pytest

from forecast_eval.events import MarketEvent
from forecast_eval.exits.any_of import any_of
from forecast_eval.exits.base import PositionState
from forecast_eval.exits.pct_stop import EntryPercentStop
from forecast_eval.exits.profit_trail import ProfitTrail
from forecast_eval.strategy.hybrid.night_half.phase import (SOURCES, DailyCloses, DailyTrend, PhaseClock,
                                                            refresh_file)
from forecast_eval.strategy.hybrid.router import RoutedExitRule
from forecast_eval.strategy.hybrid.wiring import make_strategy


def _bars(days, end=None):
    """Full-day minutes (DAY 08:45-13:44, then NIGHT 15:00-04:59); the price is the minute's index."""
    stamps = []
    for d in days:
        stamps += list(pd.date_range(pd.Timestamp(d) + pd.Timedelta("08:45:00"), periods=300, freq="1min"))
        stamps += list(pd.date_range(pd.Timestamp(d) + pd.Timedelta("15:00:00"), periods=840, freq="1min"))
    s = pd.Series(stamps)
    if end is not None:
        s = s[s <= pd.Timestamp(end)]
    return s.reset_index(drop=True), pd.Series(np.arange(len(s), dtype=float) + 1000.0)


@pytest.fixture
def folder(tmp_path):
    days = pd.bdate_range("2026-01-05", periods=20)
    rows = "".join(f"{d + pd.Timedelta('13:44:00')},{100.0 + i}\n" for i, d in enumerate(days))
    (tmp_path / SOURCES["day"]).write_text("timestamp,close\n" + rows)
    return tmp_path, days


def test_closes_extend_with_finished_days_only(folder):
    path, days = folder
    nxt = pd.bdate_range(days[-1], periods=3)               # the last known day and two new ones
    ts, px = _bars(nxt, end=nxt[2] + pd.Timedelta("10:00:00"))
    c = DailyCloses("day", path)
    assert c.extend(ts, px) == 1                            # day 2 is finished, day 3 is at 10:00
    i = ts[ts == nxt[1] + pd.Timedelta("13:44:00")].index[0]
    assert pd.Timestamp(c.ts[-1]) == ts[i] and c.close[-1] == px[i]
    assert c.extend(ts, px) == 0                            # nothing twice
    ts, px = _bars(nxt, end=nxt[2] + pd.Timedelta("13:44:00"))
    assert c.extend(list(ts), list(px)) == 1                # the closing bar finishes day 3; lists work too


def test_a_day_whose_last_minute_never_traded_closes_once_the_night_opens(folder):
    path, days = folder
    nxt = pd.bdate_range(days[-1], periods=2)
    ts, px = _bars(nxt)
    keep = ~((ts > nxt[1] + pd.Timedelta("13:40:00")) & (ts < nxt[1] + pd.Timedelta("15:00:00")))
    ts, px = ts[keep].reset_index(drop=True), px[keep].reset_index(drop=True)
    c = DailyCloses("day", path)
    upto = ts <= nxt[1] + pd.Timedelta("13:40:00")
    assert c.extend(ts[upto], px[upto]) == 0
    assert c.extend(ts, px) == 1 and pd.Timestamp(c.ts[-1]) == nxt[1] + pd.Timedelta("13:40:00")


def test_missing_days_are_refused(folder):
    path, days = folder
    ts, px = _bars([days[-1] + pd.Timedelta(days=30)])
    with pytest.raises(RuntimeError, match="Refresh the file"):
        DailyCloses("day", path).extend(ts, px)


def test_readers_follow_the_extension_without_look_ahead(folder):
    path, days = folder
    c = DailyCloses("day", path)
    clock, trend = PhaseClock("day", 2, 5, closes=c), DailyTrend(["day_c_sma5"], closes=c)
    before = [pd.Timestamp(days[k]) + pd.Timedelta("13:44:00") for k in (8, 12, 19)]
    old = [(clock.at(t), trend.at(t)[0]) for t in before]
    nxt = pd.bdate_range(days[-1], periods=2)
    ts = pd.Series([pd.Timestamp(days[-1]) + pd.Timedelta("15:00:00"), nxt[1] + pd.Timedelta("13:44:00")])
    c.extend(ts, pd.Series([90.0, 50.0]))                   # a crash day
    assert [(clock.at(t), trend.at(t)[0]) for t in before] == old
    assert clock.at(ts[1]) in ("distribution", "bearish") and trend.at(ts[1])[0] < 0
    assert trend.at(ts[1] - pd.Timedelta(minutes=1))[0] > 0  # one minute earlier: the day before


def test_the_forecaster_feeds_every_gate_of_the_package():
    s = make_strategy(warmup_bars=0)
    closes = s["forecaster"].daily_closes
    from forecast_eval.execution import Execution
    tr = s["make_trader"](Execution(fee_rate=0.0))
    assert tr.gates["DAY"].clock.closes is closes and tr.gates["NIGHT"].fast.closes is closes
    assert s["emitter"].halves["NIGHT"].phase_clock.closes is closes
    last = pd.Timestamp(closes.ts[-1]).normalize()
    ts, px = _bars(pd.bdate_range(last, periods=3))
    n = len(closes.ts)
    s["forecaster"].forecast(pd.DataFrame({"timestamp": ts, "price": px}))
    assert len(closes.ts) == n + 2
    batch = make_strategy(warmup_bars=0)["forecaster"]
    batch.forecast_series_batch(list(ts), px.to_numpy(), [len(ts) - 1])
    assert np.array_equal(batch.daily_closes.close, closes.close)


def test_refresh_file_appends_from_a_bar_cache(folder):
    path, days = folder
    before = (path / SOURCES["day"]).read_text()
    ts, px = _bars(pd.bdate_range(days[-1], periods=4))
    cache = path / "bars_cache_hybrid.csv"
    pd.DataFrame({"timestamp": ts, "price": px, "volume": 1.0, "contract": "202612"}).to_csv(cache, index=False)
    assert refresh_file(str(cache), path) == 3 and refresh_file(str(cache), path) == 0
    assert (path / SOURCES["day"]).read_text().startswith(before)
    assert len(DailyCloses("day", path).ts) == len(days) + 3


# ---- the night trail across a restart ----------------------------------------

D, N = pd.Timestamp("2026-11-20 10:00"), pd.Timestamp("2026-11-20 16:00")


def _mkt(price, night):
    return MarketEvent(timestamp=N if night else D, price=price, volume=1, session="NIGHT" if night else "DAY")


def _pos(entry=1000.0, bar=5, side="LONG"):
    return PositionState(side=side, size=1, entry_price=entry, entry_bar_idx=bar, entry_timestamp=D.to_pydatetime())


def _rule():
    return RoutedExitRule(EntryPercentStop(stop_pct=0.02),
                          any_of([EntryPercentStop(stop_pct=0.04), ProfitTrail(0.07, trail_pct=0.04)]))


def test_a_restored_trail_fires_where_the_old_one_would():
    old, new = _rule(), _rule()
    for p in (1010.0, 1100.0):
        assert not old.should_exit(_pos(), _mkt(p, True), bar_idx=6)
    assert old.export_state() == {"best_price": 1100.0}
    resumed = _pos(bar=-1)                                  # a restart does not know the entry bar
    new.restore_state(resumed, old.export_state())
    assert new.export_state() == {"best_price": 1100.0}
    assert not new.should_exit(resumed, _mkt(1050.0, False), bar_idx=0)   # day bars never ask the trail
    assert new.should_exit(resumed, _mkt(1050.0, True), bar_idx=1)
    assert old.should_exit(_pos(), _mkt(1050.0, True), bar_idx=7)


def test_a_lot_the_night_trail_has_not_seen_exports_its_entry_not_the_last_lots_best():
    r = _rule()
    assert r.export_state() is None
    r.should_exit(_pos(), _mkt(1200.0, True), bar_idx=6)
    r.should_exit(_pos(entry=900.0, bar=50), _mkt(905.0, False), bar_idx=51)
    assert r.export_state() == {"best_price": 900.0}


def test_two_trails_stay_unresumable():
    t = lambda: ProfitTrail(0.07, trail_pct=0.04)
    r = RoutedExitRule(t(), t())
    assert not r.adoptable and not r.restorable and r.state_keys == ()
