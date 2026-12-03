# [strategy/hybrid/gates.py](../../../strategy/hybrid/gates.py)

**Role:** decide which positions the hybrid may OPEN: per-half market filters and a pause after losses.
**Pipeline:** a trader wrapper built by [wiring.py](wiring.md) when any of its knobs is set.
**Depends on:** [events.py](../../events.md), [night_half/phase.py](night_half/phase.md), [opener.py](opener.md), [router.py](router.md)   **Used by:** [strategy/hybrid/wiring.py](wiring.md)

## Responsibility
The drawdown search (`autoresearch_trading_plan_hybrid_dd.md`) changes entries only. A refused
open becomes HOLD, which cancels the resting order and places nothing.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `HalfGate(clock, block_short, block_long, fast_sma)` | gate | no new SHORT / LONG in the listed phases; no new LONG while the last day close is below its `fast_sma`-day SMA |
| `LossPause(dd_pct, days)` | state | after the closed trades' percent equity falls `dd_pct` from its peak, no opens for `days` calendar days; the peak then restarts |
| `GatedRoutedTrader(day, night, *, book, gates, pause)` | trader | `OpenerRoutedTrader` that asks the gates before an open |

## Knobs (on in the adopted package, see [wiring.md](wiring.md))
`day_phase_source` / `_fast` / `_slow` / `_ma` / `_block_short` / `_block_long` (the day half's phase gate, same form as
`night_phase_*`), `day_fast_sma`, `night_fast_sma`, `pause_dd_pct` with `pause_days`.

## Key points / gotchas
- Closes, stops and a live roll's re-open are never gated, and a roll's close is not a result for the pause.
- The night half's phase gate is still in its emitter (`night_phase_*`), so recorded rows keep their path.
- **Live:** the daily closes come from [night_half/phase.md](night_half/phase.md)'s `DailyCloses`. The pause's equity is lost at a restart (user decision 2026-12-03).

## Related
[strategy/hybrid/opener.md](opener.md) · [strategy/hybrid/wiring.md](wiring.md) · [night_half/phase.md](night_half/phase.md)
