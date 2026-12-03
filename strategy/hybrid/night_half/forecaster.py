"""HYBRID's NIGHT-half forecaster construction site.

Since 2026-11-26 (``autoresearch_trading_plan_hybrid_ridge.md`` Step 0c) the
default is ``ridge``: this half's copy of live night's price ridge
(``night_half/ridge.py``) with frozen weights from ``night_half/ridge_h1140_front.json``,
fed **only NIGHT bars**. The weights are live night's fit redone on the front-only night tape
(``fit_end`` 2024-01-18 03:35), so the half computes the features live night computes.

``timestral`` and ``toto2`` still build the Timestral / Toto2 forecasters of the
earlier hybrid loops. This file is one of the files ``results_hybrid_ridge.tsv``'s
``forecaster_sha`` column hashes (``strategy/wiring.py:forecaster_sha``).
"""
from pathlib import Path
from typing import Any, List, Optional, Sequence, Union

import numpy as np
import pandas as pd

from ....environment import (DAY_CLOSE, DAY_OPEN, NIGHT_CLOSE, NIGHT_OPEN,
                             classify_session)
from ....events import Forecast
from .ridge import LOOKBACK_BARS, RidgeForecaster, load_coefficients

SESSION = "NIGHT"
DEFAULT_COEF = "ridge_h1140_front.json"


def _minute(t: Any) -> int:
    return t.hour * 60 + t.minute


def session_mask(timestamps: Sequence[Any]) -> np.ndarray:
    # Tech: True where a timestamp's clock time is in SESSION, from the same
    #       edges `environment.classify_session` compares against, vectorised.
    # Why:  the batch path filters a 2.4M-bar tape once per run; calling
    #       classify_session per bar would be the slow part of a CPU run. A test
    #       pins this mask to classify_session bar for bar.
    idx = pd.DatetimeIndex(timestamps)
    tod = idx.hour * 60 + idx.minute
    if SESSION == "DAY":
        mask = (tod >= _minute(DAY_OPEN)) & (tod < _minute(DAY_CLOSE))
    else:
        mask = (tod >= _minute(NIGHT_OPEN)) | (tod < _minute(NIGHT_CLOSE))
    return np.asarray(mask, dtype=bool)


class SessionRidgeForecaster(RidgeForecaster):
    # Tech: the copied ridge over this session's bars only: drop the other
    #       session's rows from the history, then forecast as the ridge does.
    # Why:  live night never sees a day bar: its 60/300/1140/3420-bar
    #       returns and 1140-bar horizon count night bars. Fed the continuous
    #       tape, the same weights would read a different series. The router (plan decision 3) also feeds this half's emitter
    #       only its own session's forecasts.
    def __init__(self, *, warmup_bars: int, forecast_stride_bars: int,
                 coefficients: dict, coef_file: str, context_length: int):
        super().__init__(warmup_bars=warmup_bars, forecast_stride_bars=forecast_stride_bars,
                         coefficients=coefficients)
        # Tech: the attributes the router compares and exposes for the cache key.
        # Why:  `checkpoint` names the weights file, so two halves on different
        #       weights never count as one configuration.
        self.checkpoint = coef_file
        self.context_length = context_length
        self.bar_freq, self.signal_step, self.device = None, "last", "cpu"

    def forecast(self, history_df: pd.DataFrame) -> Forecast:
        # Tech: keep the last context_length rows, then this session's rows;
        #       refuse a boundary bar outside SESSION.
        # Why:  live holds exactly context_length bars (live/runtime.py); the
        #       batch path below sees the same bars because context_length
        #       covers the lookback in every session (Step 0c: 14 308 at most).
        #       The router only sends this half its own session's boundaries.
        h = history_df.tail(self.context_length)
        if classify_session(pd.Timestamp(h["timestamp"].iloc[-1])) != SESSION:
            raise ValueError(f"{SESSION} ridge asked to forecast at a non-{SESSION} bar")
        return super().forecast(h[session_mask(h["timestamp"])])

    def forecast_series_batch(self, timestamps: Sequence[Any], prices: Sequence[float],
                              boundaries: Sequence[int], *, batch_size: Union[int, str] = "auto",
                              progress: bool = False) -> List[Forecast]:
        # Tech: filter the series to this session once, map each boundary to its
        #       position in the filtered series, and evaluate the ridge there.
        # Why:  the same values as forecast() (tested), without rebuilding a
        #       history frame per boundary; position p reads filtered rows <= p,
        #       i.e. only bars at or before the boundary.
        sel = np.flatnonzero(session_mask(timestamps))
        want = np.asarray(boundaries, dtype=int)
        pos = np.searchsorted(sel, want)
        if len(want) and not np.array_equal(sel[np.minimum(pos, len(sel) - 1)], want):
            raise ValueError(f"{SESSION} ridge given a boundary outside {SESSION}")
        p = np.asarray(prices, dtype=float)[sel]
        ts = [timestamps[i] for i in sel]
        return super().forecast_series_batch(ts, p, pos.tolist())


def make_forecaster(
    *,
    warmup_bars: int,
    stride_bars: int,
    horizon_bars: Optional[int],
    context_length: int,
    checkpoint: Optional[str],
    device: str = "auto",
    bar_freq: Optional[str] = None,
    signal_step: str = "last",
    forecaster: str = "ridge",
) -> Any:
    # Tech: build this half's forecaster. For `ridge`, `checkpoint` names the
    #       weights file in this folder; refuse a shared horizon other than the
    #       weights' target and a context too short for the lookback.
    # Why:  params.json records the knobs, so a mismatch would describe another
    #       forecast than the one traded; a short context would forecast 0 at
    #       every bar and never trade. The Toto2/Timestral imports stay lazy so
    #       the package imports without torch.
    if forecaster == "ridge":
        coef_file = checkpoint or DEFAULT_COEF
        coef = load_coefficients(str(Path(__file__).with_name(coef_file)))
        if horizon_bars is not None and horizon_bars != coef["target_bars"]:
            raise ValueError(f"horizon_bars {horizon_bars} != the ridge's "
                             f"target_bars {coef['target_bars']}")
        if context_length < LOOKBACK_BARS + 1:
            raise ValueError(f"context_length {context_length} < {LOOKBACK_BARS + 1}, "
                             "the ridge's lookback + 1")
        return SessionRidgeForecaster(warmup_bars=warmup_bars, forecast_stride_bars=stride_bars,
                                      coefficients=coef, coef_file=coef_file,
                                      context_length=context_length)
    if forecaster == "timestral":
        if bar_freq is not None:
            raise ValueError("the timestral forecaster takes no bar_freq")
        from ..timestral import TimestralForecaster

        return TimestralForecaster(
            warmup_bars=warmup_bars,
            forecast_stride_bars=stride_bars,
            forecast_horizon_bars=horizon_bars,
            context_length=context_length,
            checkpoint=checkpoint,
            device=device,
            signal_step=signal_step,
        )
    if forecaster == "toto2":
        from ....forecaster.toto2 import Toto2Forecaster

        return Toto2Forecaster(
            warmup_bars=warmup_bars,
            forecast_stride_bars=stride_bars,
            forecast_horizon_bars=horizon_bars,
            context_length=context_length,
            checkpoint=checkpoint,
            device=device,
            bar_freq=bar_freq,
            signal_step=signal_step,
        )
    raise ValueError(
        f"unknown forecaster {forecaster!r}; this half declares "
        f"'ridge', 'timestral' and 'toto2'"
    )
