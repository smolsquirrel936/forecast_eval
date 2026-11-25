# [strategy/hybrid/timestral.py](../../../strategy/hybrid/timestral.py)

**Role:** HYBRID's Timestral-209M forecaster class, shared by both halves.
**Pipeline:** built by [day_half/forecaster.py](day_half/forecaster.md) and [night_half/forecaster.py](night_half/forecaster.md) when `day_forecaster` / `night_forecaster` is `timestral` (the default since 2026-11-25); routed by [forecaster.py](forecaster.md).
**Depends on:** `timestral` (GitHub, pinned commit), `torch`, [events.py](../../events.md), [forecaster/base.py](../../forecaster/base.md)   **Used by:** both halves' construction sites

## Responsibility
Adapts Mistral's **Timestral-209M** to the harness's `Forecaster` contract,
with the same `Forecast` payload keys as [forecaster/toto2.py](../../forecaster/toto2.md)
(`predicted_return`, `prob_up`, `median_path`, `last_price`, the decile fan),
so the halves' copied `ThresholdEmitter` and `Trader` run unchanged.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `TimestralForecaster(*, warmup_bars, forecast_stride_bars, forecast_horizon_bars, context_length=2048, checkpoint="mistralai/Timestral-209M", device="auto", signal_step="last")` | class | lazy-loading Timestral `Forecaster` |
| `.forecast(history_df)` | method | the per-tick path (live, no `--precompute`) |
| `.forecast_series_batch(timestamps, prices, boundaries, *, batch_size="auto", progress=False)` | method | the batched path `--precompute` / `--forecast-cache` use; fixed chunks of 512 |
| `DECILE_LEVELS`, `DECILE_IDX_21`, `MEDIAN_IDX` | constants | the nine deciles picked out of Timestral's 21-level ladder |

## Key points / gotchas
- **Copied verbatim from `simtrade_0929:strategy/fullday/timestral.py`** (live
  fullday's adapter since the iter14 port, with its per-tick fix). The only code
  change is `_patch_size = None`: the frozen router's model lend
  ([forecaster.py](forecaster.md) `_ready`) reads that Toto2 attribute from
  whichever class it lends between, and would raise `AttributeError` without it.
- **One class at the package level, not one per half.** The router shares one
  instance only between halves of the same class, so identically configured
  halves run **one** batched call, the same call a single-strategy Timestral run
  makes. A half that copies this class in ends that sharing.
- **Frozen during the loop**, like `forecaster/toto2.py`: to change the wrapper,
  copy it into the half that needs it. It is one of the four files
  `forecaster_sha("hybrid")` hashes ([strategy/wiring.py](../wiring.md)
  `FORECASTER_FILES`).
- **TF32 off** on load, so the batched path is bit-identical to sequential
  forecasts and a cached run reproduces a fresh one.
- `prob_up` comes from the decile CDF, so it lies in [0.1, 0.9], the same as
  Toto2's.
- **Install:** `timestral` is not on PyPI; `UV_SETUP.md` Step 3b pins the commit.
  The forecast cache's runtime key does not record its version.

## Related
[forecaster.py](forecaster.md) · [wiring.py](wiring.md) · [strategy/fullday/ (the source of the copy, on simtrade_0929)](../fullday/wiring.md) · [forecaster/toto2.py](../../forecaster/toto2.md)
