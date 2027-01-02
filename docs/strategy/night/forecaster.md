# [strategy/night/forecaster.py](../../../strategy/night/forecaster.py)

**Role:** NIGHT's Forecaster: its own Timestral-209M adapter plus the construction site.
**Pipeline:** builds the `TimestralForecaster` the NIGHT pipeline runs.
**Depends on:** [forecaster/base.py](../../forecaster/base.md), [events.py](../../events.md)   **Used by:** [strategy/night/wiring.py](wiring.md)

## Responsibility
NIGHT's forecaster. Since `night_split_iter00` (the Timestral rebuild of
2026-12-30, `autoresearch_trading_plan_night_split07.md` Step 0) the file holds
the `TimestralForecaster` class itself, and `make_forecaster(...)` builds it from
the knobs `wiring.PARAMS` declares (`mistralai/Timestral-209M`, context 2048,
horizon 30, stride 30).

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `TimestralForecaster` | class | Timestral-209M behind the `Forecaster` contract: `forecast()` per tick, `forecast_series_batch()` for `--precompute` |
| `make_forecaster(*, warmup_bars, stride_bars, horizon_bars, context_length, checkpoint, device="auto", bar_freq=None, signal_step="last")` | function | the session's `Forecaster`; refuses a `bar_freq` |

## Key points / gotchas
- **A copy, not an import.** The class is `main:strategy/hybrid/timestral.py`
  (itself live fullday's adapter) minus hybrid's `_patch_size`, which only the
  hybrid router's model lend needed. No package may import a sibling
  (`tests/test_strategy_isolation.py`), so the class lives in this file.
- **Same payload contract as the Toto2 wrapper**: `predicted_price`,
  `predicted_return`, `last_price`, `median_path`, the nine-decile quantile fan,
  `prob_up`, `band_return_80`. The emitter and Trader are unchanged by the swap.
- Timestral's 21-level ladder is reduced to deciles at indices 2, 4, ..., 18;
  `prob_up` reads the decile CDF at the last price (clamped to [0.1, 0.9]).
- `torch` and `timestral` are imported **lazily** on the first forecast, so the
  package imports and `make_strategy("night")` builds on a machine with neither.
  `timestral` is not on PyPI: install it at the pinned commit (UV_SETUP Step 3b).
- TF32 is disabled at load, so the batched precompute path is bit-identical to
  per-tick `forecast()` (a cached run reproduces a fresh one).
- This file is what `results_night.tsv`'s `forecaster_sha` column hashes. With
  the class inside it, the sha covers the wrapper; the knobs in `PARAMS` do not
  move it. A change here is a **forecast-stream** change: runs either side of it
  are no longer comparable on a fixed stream, and `--forecast-cache` entries no
  longer hit (STRATEGY_SPLIT_PLAN §2.4). Line endings count: CRLF and LF give
  different shas.
- `warmup_bars` is a property of the *run* (the train/eval split), not of the
  strategy, which is why it is a parameter rather than a `PARAMS` entry.

## Related
[strategy/night/wiring.md](wiring.md) · [strategy/wiring.py](../wiring.md) · [strategy/base.py](../base.md) · [STRATEGY_SPLIT_PLAN.md](../../../STRATEGY_SPLIT_PLAN.md)
