# [strategy/hybrid/wiring.py](../../../strategy/hybrid/wiring.py)

**Role:** HYBRID's strategy wiring — builds both halves and the routers that put them behind one strategy.
**Pipeline:** what `--strategy hybrid` resolves through [strategy/wiring.py](../wiring.md).
**Depends on:** [day_half/](day_half/emitter.md), [night_half/](night_half/emitter.md), [router.py](router.md), [forecaster.py](forecaster.md), [exits/pct_stop.py](../../exits/pct_stop.md)   **Used by:** [strategy/wiring.py](../wiring.md)

**Adopted 2026-12-03: `hybrid_ddsltp_d2_none__n4_tr7`** (branch `autoresearch_hybrid_ddsltp_1203`, `bc9301f`). One price ridge per half on its
own session's bars, stride 15, `horizon_bars` None, `context_length` 15000, both emitter feeds `own`. Band: day
±0.0002, night ±0.0006. Open gates ([gates.py](gates.md)): phase gates on both halves, no night long below the 10-day
SMA, a 15 % / 40-day loss pause. Exits by the bar's session: day stop 2 %; night stop 4 % and a 7 % / 4 % trail tapering to 3.2 %.
Settings, scores and live notes: [strategy/README.md](../../../strategy/README.md), "Hybrid".

## Responsibility
HYBRID trades **both sessions** and may carry a lot across a session change
(`forced_close` False), like `fullday` — but the **DAY half trades the DAY
session and the NIGHT half the NIGHT session**. `make_strategy` builds each
half's Forecaster, SignalEmitter, Trader and optional percent stop from its
`day_*` / `night_*` knobs, and returns the routers as the one strategy stack
`run_backtest` takes.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `PARAMS` | dict | the twelve CLI knobs + each half's prefixed knobs |
| `INERT` | tuple | the seven unprefixed CLI knobs that must stay None |
| `make_strategy(*, warmup_bars, tick_size=1.0, **overrides)` | function | `{forecaster, emitter, make_trader, exit_rule, forced_close, params}` |

## The knobs
| knob | meaning here |
|---|---|
| `stride_bars`, `horizon_bars` | **shared** by both halves (the engine has one stride; the forecast cache decodes one horizon). `horizon_bars` None (since 2026-11-26): each half keeps its own, and the run must not pass `--forecast-cache` |
| `context_length` | the history window the run loop materialises — **must equal** `max(day_context_length, night_context_length)` |
| `max_position`, `forced_close` | one position, both traders; no close at a session change |
| `checkpoint`, `buy_threshold`, `sell_threshold`, `min_prob`, `full_confidence_prob`, `aggression_ticks`, `max_aggression_ticks` | **inert**: None, and `make_strategy` refuses a value, so a typed `--buy-threshold` fails rather than being ignored |
| `day_*` / `night_*` | `forecaster` (`timestral` or `toto2`), `checkpoint`, `context_length`, the band, `min_prob`, `full_confidence_prob`, `aggression_ticks`, `max_aggression_ticks`, `stop_pct` for that half |
| `tp_arm_pct`, `tp_trail_pct`, `tp_giveback_frac` | one position-level take-profit trail (`exits/profit_trail.py`) beside the routed stops; all None is off |
| `day_emitter_feed` / `night_emitter_feed` | `all` (default): the half's emitter sees every forecast; `own`: only its own session's (`router.RoutedEmitter`, 2026-11-26) |
| `day_tp_*` / `night_tp_*` | the same three knobs per session, built into a `router.SessionTrail` over the same one best price; a session left None never fires the trail. **Exclusive** with the `tp_*` trail (`make_strategy` refuses both) |

## Key points / gotchas
- **Registered for live** (2026-10-27) as `PINNED_HYBRID` in `live/config.py`:
  named package `hybrid`, file slug `hybrid` (never fullday's `day_night`). Live
  builds from this same `make_strategy`.
- `exit_rule` is a `RoutedExitRule` when either half sets an exit, composed
  through `any_of` with the take-profit trail (`ProfitTrail` or `SessionTrail`)
  when one is set; None when nothing is — then `run_backtest` skips the exit
  step, as the reset packages do.
- Stateful objects (emitters' deques, traders' mirrors, forecasters' model
  cache) are built fresh on every `make_strategy` call.
- **SL/TP search knobs (branch `autoresearch_hybrid_sltp_1202`, `autoresearch_trading_plan_hybrid_sltp.md`).** Night iter22 as the night half: `night_checkpoint=ridge_h1140_front.json` plus `night_phase_source` / `_fast` / `_slow` / `_ma` / `_block_short` / `_block_long` ([night_half/phase.py](night_half/phase.md); the night trader gets the night emitter's open gate). One SL/TP over the whole position on every print: `stop_pct` (percent stop from entry), the `tp_*` trail with `tp_trail_min_pct` / `tp_trail_span` (taper), and `tp_target_pct` ([target.py](target.md)). Refused: `stop_pct` beside a `day_`/`night_stop_pct`, `tp_target_pct` beside any trail, the `tp_*` trail beside a half's trail. All default off.
- **Open gates (branch `autoresearch_hybrid_dd_1203`, `autoresearch_trading_plan_hybrid_dd.md`).** `day_phase_*`, `<half>_fast_sma` and `pause_dd_pct` / `pause_days` build a [GatedRoutedTrader](gates.md). On in the adopted package. The search's refitted weights (2025-08) stay on its branch.

## Related
[router.py](router.md) · [forecaster.py](forecaster.md) · [strategy/wiring.py](../wiring.md) · [strategy/fullday/wiring.py](../fullday/wiring.md) · [STRATEGY_SPLIT_PLAN.md](../../../STRATEGY_SPLIT_PLAN.md)
