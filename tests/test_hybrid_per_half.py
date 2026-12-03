"""HYBRID's per-half modes (2026-11-26, `autoresearch_trading_plan_hybrid_ridge.md` Step 0c-main).

Two switches, both off by default so every existing hybrid config runs unchanged:

  * ``horizon_bars`` None: each half keeps its own horizon, and the forecast
    cache, which decodes with one horizon, refuses the forecaster;
  * ``day_emitter_feed`` / ``night_emitter_feed`` = ``own``: that half's emitter
    sees only its own session's forecasts.
"""
from datetime import datetime

import pytest

from forecast_eval import forecast_cache
from forecast_eval.events import Forecast
from forecast_eval.strategy.hybrid import wiring
from forecast_eval.strategy.hybrid.forecaster import RoutedForecaster
from forecast_eval.strategy.hybrid.router import RoutedEmitter

DAY_TS = datetime(2024, 3, 4, 10, 0)
NIGHT_TS = datetime(2024, 3, 4, 20, 0)
AFTER_MIDNIGHT_TS = datetime(2024, 3, 5, 2, 0)


class Fake:
    def __init__(self, horizon, context_length=8):
        self.forecast_horizon_bars, self.context_length = horizon, context_length
        self.checkpoint, self.bar_freq, self.signal_step, self.device = "ck", None, "last", "cpu"

    def forecast_series_batch(self, timestamps, prices, boundaries, *, batch_size="auto",
                              progress=False):
        return [Forecast(timestamps[b], self.forecast_horizon_bars, {}) for b in boundaries]


def test_a_none_horizon_keeps_each_halfs_own():
    r = RoutedForecaster(Fake(300), Fake(1140, 16), warmup_bars=0, stride_bars=15,
                         horizon_bars=None)
    assert r.forecast_horizon_bars is None
    out = r.forecast_series_batch([DAY_TS, NIGHT_TS], [1.0, 1.0], [0, 1])
    assert [f.horizon_bars for f in out] == [300, 1140]


def test_a_shared_horizon_still_refuses_a_half_that_differs():
    with pytest.raises(ValueError, match="horizon"):
        RoutedForecaster(Fake(300), Fake(1140), warmup_bars=0, stride_bars=15, horizon_bars=300)


def test_the_cache_refuses_a_forecaster_with_no_single_horizon(tmp_path):
    r = RoutedForecaster(Fake(300), Fake(1140, 16), warmup_bars=0, stride_bars=15,
                         horizon_bars=None)
    with pytest.raises(ValueError, match="forecast_horizon_bars"):
        forecast_cache.load_or_compute(r, None, tmp_path)
    assert list(tmp_path.iterdir()) == []          # refused before writing anything


class Rec:
    def __init__(self, sess, seen):
        self.sess, self.seen = sess, seen

    def emit(self, f):
        self.seen[self.sess].append(f.timestamp)
        return "BUY" if self.sess == "DAY" else "SELL"

    def emit_signal(self, f):
        return self.emit(f)


def _fc(ts):
    return Forecast(ts, 30, {"predicted_return": 0.0})


def test_an_own_feed_half_sees_only_its_own_sessions_forecasts():
    seen = {"DAY": [], "NIGHT": []}
    em = RoutedEmitter(Rec("DAY", seen), Rec("NIGHT", seen), night_feed="own")
    out = [em.emit_signal(_fc(ts)) for ts in (DAY_TS, NIGHT_TS, AFTER_MIDNIGHT_TS)]
    assert out == ["BUY", "SELL", "SELL"]
    assert seen == {"DAY": [DAY_TS, NIGHT_TS, AFTER_MIDNIGHT_TS],
                    "NIGHT": [NIGHT_TS, AFTER_MIDNIGHT_TS]}


def test_both_feeds_own_split_the_stream():
    seen = {"DAY": [], "NIGHT": []}
    em = RoutedEmitter(Rec("DAY", seen), Rec("NIGHT", seen), day_feed="own", night_feed="own")
    for ts in (DAY_TS, NIGHT_TS, AFTER_MIDNIGHT_TS):
        em.emit(_fc(ts))
    assert seen == {"DAY": [DAY_TS], "NIGHT": [NIGHT_TS, AFTER_MIDNIGHT_TS]}


def test_an_unknown_feed_is_refused():
    with pytest.raises(ValueError, match="night_feed"):
        RoutedEmitter(Rec("DAY", {}), Rec("NIGHT", {}), night_feed="session")


def test_own_feed_keeps_the_trend_filter_on_its_own_prices():
    """The night emitter's trend filter must not see the day half's prices. The
    filter stores the price of every forecast that clears the band, so a
    band-crossing day forecast at a far higher price makes an 'all' night half
    veto a SELL that an 'own' night half, seeing only night prices, takes."""
    def build(feed):
        # day band out of reach: the day forecast below only feeds the filter
        return wiring.make_strategy(warmup_bars=0, night_emitter_feed=feed,
                                    day_buy_threshold=10, day_sell_threshold=-10)["emitter"]

    def night(ts, px):
        return Forecast(ts, 30, {"predicted_return": -0.002, "prob_up": 0.1, "last_price": px})

    stamps = [datetime(2024, 3, 4, 20, m) for m in (0, 5, 10)]
    out = {}
    for feed in ("all", "own"):
        em = build(feed)
        for ts, px in zip(stamps, (140.0, 120.0, 100.0)):
            em.emit_signal(night(ts, px))
        em.emit_signal(night(datetime(2024, 3, 5, 9, 0), 200.0))   # a DAY-session forecast
        out[feed] = em.emit_signal(night(datetime(2024, 3, 5, 20, 0), 80.0)).direction
    assert out == {"all": "HOLD", "own": "SELL"}


def test_the_ridge_branch_feeds_each_half_its_own_session():
    # main's package defaults to "all" / a shared horizon; the ridge hybrid
    # branch (2026-11-26) sets "own" / None (plan decisions 3 and 5).
    em = wiring.make_strategy(warmup_bars=0)["emitter"]
    assert em.feeds == {"DAY": "own", "NIGHT": "own"}
    assert wiring.PARAMS["horizon_bars"] is None
