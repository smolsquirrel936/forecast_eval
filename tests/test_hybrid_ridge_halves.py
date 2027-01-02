"""The ridge hybrid's half forecasters (research_plan_hybrid_ridge.md Step 0c).

Each half runs its copy of live night's ridge over its own session's bars only.
These cases pin the three properties the parity gate rests on: the session mask
is `classify_session`'s, the batch path equals the sequential one, and a bar of
the other session never reaches a half's features.
"""
import numpy as np
import pandas as pd
import pytest

from forecast_eval.environment import classify_session
from forecast_eval.strategy.hybrid import wiring
from forecast_eval.strategy.hybrid.day_half import forecaster as day_fc
from forecast_eval.strategy.hybrid.night_half import forecaster as night_fc
from forecast_eval.strategy.hybrid.night_half.ridge import LOOKBACK_BARS


def _tape(days=12, seed=0):
    """In-session minutes of `days` weekdays (DAY 08:45-13:44, NIGHT 15:00-04:59)."""
    stamps = []
    for d in pd.bdate_range("2024-03-04", periods=days):
        stamps += list(pd.date_range(d + pd.Timedelta("08:45:00"), periods=300, freq="1min"))
        stamps += list(pd.date_range(d + pd.Timedelta("15:00:00"), periods=840, freq="1min"))
    rng = np.random.default_rng(seed)
    prices = 20000 * np.exp(np.cumsum(rng.normal(0, 4e-4, len(stamps))))
    return pd.Series(stamps), prices


@pytest.mark.parametrize("mod,sess", [(day_fc, "DAY"), (night_fc, "NIGHT")])
def test_the_session_mask_is_classify_sessions(mod, sess):
    stamps = pd.date_range("2024-03-04 00:00", periods=2 * 24 * 60, freq="1min")
    want = np.array([classify_session(t) == sess for t in stamps])
    assert np.array_equal(mod.session_mask(stamps), want)


@pytest.mark.parametrize("half", ["day", "night"])
def test_batch_equals_the_sequential_forecast(half):
    ts, px = _tape()
    fc = wiring.make_strategy(warmup_bars=0)["forecaster"].halves[half.upper()]
    sess = half.upper()
    bounds = [i for i in range(len(ts)) if classify_session(ts[i]) == sess][-40::7]
    batch = fc.forecast_series_batch(list(ts), px, bounds)
    hist = pd.DataFrame({"timestamp": ts, "price": px})
    for b, f in zip(bounds, batch):
        one = fc.forecast(hist.iloc[: b + 1])
        assert f.timestamp == one.timestamp
        assert f.payload["predicted_return"] == pytest.approx(one.payload["predicted_return"], abs=1e-15)
    assert any(f.payload["predicted_return"] != 0.0 for f in batch)


def test_a_day_bar_never_reaches_the_night_features():
    ts, px = _tape()
    fc = wiring.make_strategy(warmup_bars=0)["forecaster"].halves["NIGHT"]
    b = len(ts) - 1                                   # the last night bar
    base = fc.forecast_series_batch(list(ts), px, [b])[0]
    shocked = px.copy()
    shocked[day_fc.session_mask(ts)] *= 1.5            # move every DAY price
    assert fc.forecast_series_batch(list(ts), shocked, [b])[0].payload == base.payload


def test_the_night_half_matches_a_plain_ridge_on_night_bars():
    """The night half on a full-day series = a plain RidgeForecaster on that
    series' NIGHT rows: the exact-parity property, synthetically. (The plain
    ridge was live night's until 2027-01-02; the half's own copy stands in.)"""
    from pathlib import Path
    from forecast_eval.strategy.hybrid.night_half.ridge import RidgeForecaster, load_coefficients
    ts, px = _tape()
    m = night_fc.session_mask(ts)
    # the same weights in both: the half's own are the front-tape refit since 2026-12-03
    coef = load_coefficients(str(Path(night_fc.__file__).with_name("ridge_h1140_front.json")))
    live = RidgeForecaster(warmup_bars=0, forecast_stride_bars=15, coefficients=coef)
    half = wiring.make_strategy(warmup_bars=0)["forecaster"].halves["NIGHT"]
    nts, npx = list(ts[m]), px[m]
    pos = list(range(LOOKBACK_BARS, len(nts), 97))
    full_idx = np.flatnonzero(m)[pos].tolist()
    a = live.forecast_series_batch(nts, npx, pos)
    b = half.forecast_series_batch(list(ts), px, full_idx)
    assert [f.payload for f in a] == [f.payload for f in b]


def test_a_boundary_of_the_other_session_is_refused():
    ts, px = _tape(days=4)
    night = wiring.make_strategy(warmup_bars=0)["forecaster"].halves["NIGHT"]
    with pytest.raises(ValueError, match="outside NIGHT"):
        night.forecast_series_batch(list(ts), px, [0])          # 08:45, a DAY bar
    with pytest.raises(ValueError, match="non-NIGHT"):
        night.forecast(pd.DataFrame({"timestamp": ts[:1], "price": px[:1]}))


def test_the_halves_carry_their_own_horizon_and_weights():
    fc = wiring.make_strategy(warmup_bars=0)["forecaster"]
    day, night = fc.halves["DAY"], fc.halves["NIGHT"]
    assert (day.forecast_horizon_bars, night.forecast_horizon_bars) == (300, 1140)
    assert (day.checkpoint, night.checkpoint) == ("ridge_day_h300.json", "ridge_h1140_front.json")
    with pytest.raises(ValueError, match="target_bars"):
        wiring.make_strategy(warmup_bars=0, horizon_bars=300)   # night's weights are 1140
