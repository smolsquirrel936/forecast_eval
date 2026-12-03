# [strategy/hybrid/day_half/forecaster.py](../../../../strategy/hybrid/day_half/forecaster.py)

**Role:** HYBRID's DAY-half Forecaster construction site.
**Pipeline:** builds the `TimestralForecaster` (or `Toto2Forecaster`) that [RoutedForecaster](../forecaster.md) uses for DAY-session boundaries.
**Depends on:** [strategy/hybrid/timestral.py](../timestral.md), [forecaster/toto2.py](../../../forecaster/toto2.md)   **Used by:** [strategy/hybrid/wiring.py](../wiring.md)

**Ridge hybrid (2026-11-26, branch `autoresearch_hybrid_ridge_1126`).** The default is
`ridge`: `SessionRidgeForecaster`, this half's copy of live night's [ridge](ridge.md)
over **DAY bars only**, with the frozen weights `ridge_day_h300.json` (fitted on DAY bars of the day front tape to 2024-03-22 09:59, target 300 bars). `checkpoint`
names the weights file; `session_mask` filters the series and is pinned to
`environment.classify_session` by `tests/test_hybrid_ridge_halves.py`. The batch path
equals `forecast()`. `timestral` and `toto2` still build.

## Responsibility
`make_forecaster(...)` builds the DAY half's forecaster from the
`day_forecaster` / `day_checkpoint` / `day_context_length` knobs and the shared
stride and horizon. `day_forecaster` is `timestral` (the package's adapter, the
default since 2026-11-25) or `toto2`; anything else raises `ValueError`, and
`timestral` refuses a `bar_freq`.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `make_forecaster(*, warmup_bars, stride_bars, horizon_bars, context_length, checkpoint, device="auto", bar_freq=None, signal_step="last", forecaster="timestral")` | function | the half's `Forecaster` |

## Key points / gotchas
- **Copied from `main:strategy/day/forecaster.py`**, import depth changed. Thin by
  design: to change model internals, copy the class body from
  [forecaster/toto2.py](../../../forecaster/toto2.md) or
  [strategy/hybrid/timestral.py](../timestral.md) in here first. A copied class
  ends the router's instance sharing (it compares classes).
- **One of the four files `forecaster_sha("hybrid")` hashes**
  ([strategy/wiring.py](../../wiring.md) `FORECASTER_FILES`), so an edit here is a
  forecast-stream change in `results_hybrid.tsv`.
- It reads the **continuous DAY+NIGHT history**, not DAY bars only. Filtering to
  its own session is a forecaster change made here.
- When both halves' forecasters are configured identically, the router uses the
  **day** half's instance for both sessions — an edit that changes this file's
  configuration (or class) is what ends that sharing.

## Related
[strategy/hybrid/wiring.py](../wiring.md) · [strategy/hybrid/router.py](../router.md) · [strategy/day/ (the session package)](../../day/wiring.md) · [strategy/hybrid/forecaster.py](../forecaster.md)
