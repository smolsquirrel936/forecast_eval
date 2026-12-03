# [strategy/hybrid/target.py](../../../strategy/hybrid/target.py)

**Role:** HYBRID's fixed take-profit target, one of the SL/TP search's take-profit forms.
**Pipeline:** an [ExitRule](../../exits/base.md) composed by [wiring.py](wiring.md) into the position-wide exit.
**Depends on:** [events.py](../../events.md), [exits/base.py](../../exits/base.md)   **Used by:** [strategy/hybrid/wiring.py](wiring.md)

## Responsibility
Closes the position as soon as it is `target_pct` in its favour from the entry
price, on any print, day or night (`tp_target_pct` in the wiring).

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `EntryPercentTarget(target_pct)` | ExitRule | fire when the gain from entry >= `target_pct` x entry (long or short) |

## Key points / gotchas
- `target_pct` is a fraction in (0, 1), like `stop_pct`; 5 for 5 % is refused.
- Adoptable: it reads only the side and the entry price.
- The wiring refuses it beside any trail, so a row has one take-profit form.
- Branch `autoresearch_hybrid_sltp_1202`, plan `autoresearch_trading_plan_hybrid_sltp.md`.

## Related
[strategy/hybrid/wiring.md](wiring.md) · [exits/pct_stop.md](../../exits/pct_stop.md) · [exits/profit_trail.md](../../exits/profit_trail.md)
