# [strategy/night/wiring.py](../../../strategy/night/wiring.py)

**Role:** NIGHT's strategy wiring — `PARAMS` plus `make_strategy()`.
**Pipeline:** the NIGHT entry in the [strategy seam](../wiring.md).
**Depends on:** [forecaster.py](forecaster.md), [emitter.py](emitter.md), [trader.py](trader.md), [exits/pct_stop.py](../../exits/pct_stop.md), [exits/profit_trail.py](../../exits/profit_trail.md)   **Used by:** [strategy/wiring.py](../wiring.md), [real_data.py](../../real_data.md)

## Responsibility
The entry point for NIGHT's strategy set: `PARAMS` declares the session's default
knobs, and `make_strategy()` builds its Forecaster, SignalEmitter and Trader
factory. This is the file a search for this session edits first.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `PARAMS` | dict | the default knobs `--strategy night` resolves against |
| `make_strategy(*, warmup_bars, tick_size=1.0, **overrides)` | function | the session's strategy stack |

## Return contract
| key | type | meaning |
|---|---|---|
| `forecaster` | `Forecaster` | Timestral-209M ([forecaster.py](forecaster.md)); the price ridge 2026-11-09 .. 2027-01-02, Toto2 before |
| `emitter` | `SignalEmitter` | a fresh [emitter.py](emitter.md) instance |
| `make_trader` | `callable(Execution) -> Trader` | factory, not an instance — see [trader.py](trader.md) |
| `exit_rule` | `Optional[ExitRule]` | the 5 % entry stop and the 7 %/3 % profit trail through `any_of`; `None` when both knobs are off |
| `forced_close` | `bool` | force close at session boundaries |
| `params` | dict | the resolved knobs, for the run banner and `params.json` |

## Provenance
**Since 2027-01-02 (user decision): Timestral `night_split_iter28` +
hold28_cool28 + trail 7 %/3 % + stop 5 %.** It replaced the price ridge
(2026-11-09), which the user dropped without a backup.

- Forecaster, emitter and band: `night_split_iter28` (`39bf39c`, branch
  `autoresearch_split_0.7_night_timestral_1230`) — Timestral-209M, context
  4096, horizon 120, stride 30, band ±0.00018, `min_prob` 0.5, the four emitter
  filters at their class defaults. `forecaster.py` and `emitter.py` are that
  commit's files unchanged, so the forecast-cache key (`forecaster_sha`
  `b66b2f40084d`) is the loop's.
- Trader gates and exits: the iter28 drawdown study (branch
  `autoresearch_night_iter28_dd_1231`, `outputs/night_iter28_dd_1231/SUMMARY.md`),
  15 stride schedules, `TXF_RPT_minute_night_front.csv`, Train to 2024-02-28
  01:30. `min_hold_signals` 28 / `loss_cooldown_signals` 28 (rounds 1-2);
  trail arm 0.07 / trail 0.03, the one Train-neutral cell of 14 (round 10);
  stop 0.05, Train-neutral and best of 1-10 % on Test (round 11). The Test
  period was seen while choosing the trail and the stop, so it does not
  confirm them. 15-schedule medians: Train Calmar 5.1, Test MTM DD about −28 %.
- Check at the port: `--strategy night` at warmup 5813 with no `--param`
  reproduced the study's p00 run (trades, fills and signals byte-identical).

## Key points / gotchas
- An unknown `**overrides` key **raises** rather than being ignored. A silently
  dropped override would run the pinned value while the command line said
  otherwise — the class of mismatch `live/config.py` was written to end.
- `warmup_bars` and `tick_size` come from the run, not the strategy; everything
  else defaults from `PARAMS` and is beaten by an explicit CLI flag.
- The four emitter filter knobs (`short_window`, `min_trend_ticks`,
  `path_momentum`, `trend_filter`) are in `PARAMS` at the class defaults, so
  `--param` reaches them and `params.json` records them.
- A held lot at restart needs the trail's `best_price` (`--exit-state` or
  `exit_state_night.json`); the Trader's hold and cooldown counters are not
  restored (see [trader.py](trader.md)).

## Related
[strategy/night/wiring.md](wiring.md) · [strategy/wiring.py](../wiring.md) · [strategy/base.py](../base.md) · [STRATEGY_SPLIT_PLAN.md](../../../STRATEGY_SPLIT_PLAN.md)
