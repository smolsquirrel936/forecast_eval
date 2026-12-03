"""GPU-free tests for the hybrid's Timestral forecaster (rebuild of 2026-11-25).

The model needs the GPU; these pin what must not regress: the defaults (both
halves Timestral-209M at context 2048, horizon and stride 5), the per-half
`forecaster` knob, the router's instance sharing over one class, the model lend
between halves that differ in context (it needs `_patch_size`), and that the
batched path matches the per-tick path through the router.
"""
import types

import numpy as np
import pandas as pd
import pytest

from forecast_eval.forecaster.toto2 import Toto2Forecaster
from forecast_eval.strategy.hybrid.day_half.forecaster import make_forecaster as day_make
from forecast_eval.strategy.hybrid.forecaster import RoutedForecaster
from forecast_eval.strategy.hybrid.night_half.forecaster import make_forecaster as night_make
from forecast_eval.strategy.hybrid.timestral import TimestralForecaster
from forecast_eval.strategy.hybrid.wiring import PARAMS, make_strategy


class _FakeTimestral:
    """Stands in for the loaded timestral runner: quantile level i at
    last price + i, so every window gives a distinct, known fan."""

    def __init__(self):
        self.calls = 0

    def forecast(self, ctx, prediction_length):
        self.calls += 1
        ctx = np.atleast_2d(ctx)
        q = np.zeros((ctx.shape[0], 1, prediction_length, 21))
        for i in range(21):
            q[:, 0, :, i] = ctx[:, -1:] + i - 10
        return types.SimpleNamespace(quantiles=q)


def _tape():
    # 12 DAY bars then 12 NIGHT bars, one minute apart within each block.
    day = pd.date_range("2024-01-02 09:00", periods=12, freq="min")
    night = pd.date_range("2024-01-02 21:00", periods=12, freq="min")
    ts = list(day) + list(night)
    prices = np.linspace(100.0, 123.0, len(ts))
    return ts, prices


# SIMTRADE_0929: the package default stays the adopted Toto2 config (2026-11-26
# merge of main's Timestral rebuild); main's defaults are reached by override.
TIMESTRAL = dict(context_length=2048, horizon_bars=5, stride_bars=5,
                 day_forecaster="timestral", night_forecaster="timestral",
                 day_checkpoint="mistralai/Timestral-209M",
                 night_checkpoint="mistralai/Timestral-209M",
                 day_context_length=2048, night_context_length=2048)


def test_ridge_branch_defaults_are_the_ridge_hybrid():
    # autoresearch_hybrid_ridge_1126 (2026-11-26): both halves are ridges; the
    # Timestral and Toto2 paths stay buildable through the overrides above.
    assert (PARAMS["context_length"], PARAMS["horizon_bars"], PARAMS["stride_bars"]) == (15000, None, 15)
    for half in ("day", "night"):
        assert PARAMS[f"{half}_forecaster"] == "ridge"
    fc = make_strategy(warmup_bars=15000)["forecaster"]
    assert fc.forecast_horizon_bars is None
    assert (fc.halves["DAY"].forecast_horizon_bars, fc.halves["NIGHT"].forecast_horizon_bars) == (300, 1140)
    assert not isinstance(fc.halves["DAY"], Toto2Forecaster)


def test_bare_make_strategy_shares_one_unloaded_timestral_instance():
    fc = make_strategy(warmup_bars=5000, **TIMESTRAL)["forecaster"]
    assert isinstance(fc, RoutedForecaster)
    assert fc.shared
    day, night = fc.halves["DAY"], fc.halves["NIGHT"]
    assert day is night
    assert isinstance(day, TimestralForecaster)
    assert (day.context_length, day.forecast_horizon_bars, day.forecast_stride_bars) == (2048, 5, 5)
    assert day._model is None  # lazy: no torch/timestral needed to build


def test_toto2_is_still_reachable_per_half():
    s = make_strategy(warmup_bars=5000, **{**TIMESTRAL, "context_length": 3008,
                      "night_forecaster": "toto2", "night_checkpoint": "Datadog/Toto-2.0-1B",
                      "night_context_length": 3008})
    fc = s["forecaster"]
    assert not fc.shared
    assert isinstance(fc.halves["DAY"], TimestralForecaster)
    assert isinstance(fc.halves["NIGHT"], Toto2Forecaster)


@pytest.mark.parametrize("make", [day_make, night_make])
def test_unknown_forecaster_and_timestral_bar_freq_are_refused(make):
    kw = dict(warmup_bars=5000, stride_bars=5, horizon_bars=5,
              context_length=2048, checkpoint="x")
    with pytest.raises(ValueError, match="unknown forecaster"):
        make(**kw, forecaster="chronos2")
    with pytest.raises(ValueError, match="bar_freq"):
        make(**kw, forecaster="timestral", bar_freq="5min")


def test_halves_on_one_checkpoint_with_different_contexts_share_the_model():
    # The frozen router lends _model/_torch/_patch_size; without _patch_size on
    # the Timestral class this raised AttributeError.
    fc = make_strategy(warmup_bars=5000, **{**TIMESTRAL, "night_context_length": 1024})["forecaster"]
    assert not fc.shared
    day, night = fc.halves["DAY"], fc.halves["NIGHT"]
    day._model, day._torch = _FakeTimestral(), object()
    assert fc._ready("NIGHT") is night
    assert night._model is day._model
    assert night._patch_size is None


def test_batched_path_matches_per_tick_path_through_the_router():
    fc = make_strategy(warmup_bars=8, **{**TIMESTRAL, "context_length": 8,
                       "day_context_length": 8, "night_context_length": 8})["forecaster"]
    fc.halves["DAY"]._model = _FakeTimestral()
    ts, prices = _tape()
    boundaries = [9, 11, 21, 23]  # two DAY, two NIGHT
    batch = fc.forecast_series_batch(ts, prices, boundaries)
    assert fc.halves["DAY"]._model.calls == 1  # shared: one batched call
    for b, f in zip(boundaries, batch):
        one = fc.forecast(pd.DataFrame({"timestamp": ts[: b + 1], "price": prices[: b + 1]}))
        assert one.timestamp == f.timestamp == ts[b]
        assert one.payload == f.payload
        assert f.payload["last_price"] == pytest.approx(prices[b])
