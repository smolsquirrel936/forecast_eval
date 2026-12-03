# [strategy/hybrid/forecaster.py](../../../strategy/hybrid/forecaster.py)

**Role:** HYBRID's forecaster router — the one Forecaster the engine and the forecast cache see.
**Pipeline:** wraps the two halves' forecasters; routes each boundary to the half of its session.
**Depends on:** [forecaster/base.py](../../forecaster/base.md), [router.py](router.md) (`session_of`)   **Used by:** [strategy/hybrid/wiring.py](wiring.md)

## Responsibility
Each half builds its own forecaster ([day_half](day_half/forecaster.md),
[night_half](night_half/forecaster.md)). `RoutedForecaster` sends `forecast()` by
the session of the last history row, and splits `forecast_series_batch`'s
boundaries by session, batching each half once and returning the forecasts in
the original order.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `RoutedForecaster(day, night, *, warmup_bars, stride_bars, horizon_bars, daily_closes=None)` | class | the router; `shared` is True when the halves are configured identically; extends `daily_closes` ([night_half/phase.md](night_half/phase.md)) with every history it is given |
| `make_forecaster(*, day, night, warmup_bars, stride_bars, horizon_bars)` | function | this file's construction site |

## Key points / gotchas
- **Identical halves share one instance**: both sessions go to the day half's
  forecaster, which is one model in VRAM and **one** batched call over every
  boundary — the same call a plain Toto2 run makes, so the batches (and last
  bits) match a single-strategy run. The comparison covers the class, `checkpoint`,
  `context_length`, `bar_freq`, `signal_step` and `device`.
- **Halves on one checkpoint share the loaded model** even when they differ
  otherwise (e.g. context length): the second half borrows the lazily loaded
  `_model` / `_torch` / `_patch_size`. The lend checks only `checkpoint` and
  `device`, **not the class**, and reads all three names, so a forecaster class
  must define every one of them (the comment in `_ready` says a class without them
  "is simply not shared"; in fact the lend raises `AttributeError`).
  `forecaster/toto2.py` has them; [timestral.py](timestral.md) holds
  `_patch_size = None` for this reason.
- **Stride is shared** (one engine stride). **Horizon is shared unless
  `horizon_bars` is None** (since 2026-11-26, `autoresearch_trading_plan_hybrid_ridge.md`
  Step 0c): with an int, a half with its own horizon is refused at construction;
  with None, each half keeps its own, every Forecast carries its half's
  `horizon_bars`, and the router's `forecast_horizon_bars` is None. The forecast
  cache decodes with one horizon, so it refuses that router: run without
  `--forecast-cache`.
- **Cache key.** `checkpoint`, `context_length`, `bar_freq` and `signal_step` are
  exposed as `"day=…;night=…"` strings — the attributes `forecast_cache.cache_key`
  reads — so a change to **either** half moves the key.
- One of the four files `forecaster_sha("hybrid")` hashes
  ([strategy/wiring.py](../wiring.md) `FORECASTER_FILES`).

## Related
[wiring.py](wiring.md) · [router.py](router.md) · [timestral.py](timestral.md) · [forecaster/toto2.py](../../forecaster/toto2.md) · [run.py](../../run.md) (`precompute_forecasts`)
