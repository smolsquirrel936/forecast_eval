"""HYBRID's NIGHT-half forecaster construction site.

Copied from ``main:strategy/night/forecaster.py`` (the DAYNIGHT_TOTO2_RESET_PLAN
reset, ``20767bb``) with only the relative-import depth changed. It is this
half's to edit in its own iterations of ``autoresearch_trading_plan_hybrid_split07.md``; the
other half and the router never import it except through ``hybrid/wiring.py``.

It is a thin construction over a forecaster class it does not own: the
package's Timestral-209M adapter ``hybrid/timestral.py`` (the default since the
2026-11-25 Timestral rebuild) or the shared ``forecaster/toto2.py``, picked by
the ``night_forecaster`` knob. Both are frozen during the loop: to change the
internals, copy the class body in here first.

This file is one of the four that ``results_hybrid.tsv``'s ``forecaster_sha``
column hashes (``strategy/wiring.py:forecaster_sha``), so a change here is
visible in the research log as a forecast-stream change.
"""
from typing import Any, Optional


def make_forecaster(
    *,
    warmup_bars: int,
    stride_bars: int,
    horizon_bars: int,
    context_length: int,
    checkpoint: str,
    device: str = "auto",
    bar_freq: Optional[str] = None,
    signal_step: str = "last",
    forecaster: str = "timestral",
) -> Any:
    # Tech: build this half's forecaster from the resolved knobs — the package's
    #       Timestral adapter or the shared Toto2 wrapper — importing it inside
    #       the function rather than at module scope.
    # Why:  the lazy import keeps this package importable without torch or
    #       timestral installed, which is what lets `strategy/wiring.py` be
    #       imported by the isolation test and by `--help` on a machine with no
    #       GPU. `checkpoint` must name a checkpoint of the chosen model.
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
        f"'timestral' and 'toto2'"
    )
