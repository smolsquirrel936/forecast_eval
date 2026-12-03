# [strategy/hybrid/opener.py](../../../strategy/hybrid/opener.py)

**Role:** route each half's SL/TP to the positions that half opened, on every bar.
**Pipeline:** a trader wrapper and an [ExitRule](../../exits/base.md) built by [wiring.py](wiring.md) when `exit_route="opener"`.
**Depends on:** [events.py](../../events.md), [exits/base.py](../../exits/base.md), [router.py](router.md)   **Used by:** [strategy/hybrid/wiring.py](wiring.md)

## Responsibility
The hybrid grid search (`autoresearch_trading_plan_hybrid_grid.md`) gives the day
and night halves their own SL/TP. A half's SL/TP guards the lots that half opened,
on day and night bars alike. `RoutedExitRule` routes by the bar's session instead.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `OpenerBook()` | state | the half that opened the held lot (`opener`), the half of the last OPEN order (`pending`) |
| `OpenerRoutedTrader(day, night, *, book)` | trader | `RoutedTrader` that records the opener when a fill opens a lot |
| `OpenerRoutedExit(day, night, book)` | ExitRule | asks the opener's rule on every print; no opener -> the bar's session |

## Key points / gotchas
- The opener is the half whose OPEN order filled, not the entry timestamp's
  session: an order placed on a session's last bar fills in the next session.
- A live roll's re-open on the same side keeps the original opener.
- A lot adopted by a live restart has no opener; the bar's session decides.
- Only the opener's rule is asked, so its trail sees every print of the lot.

## Related
[strategy/hybrid/router.md](router.md) · [strategy/hybrid/wiring.md](wiring.md) · [strategy/hybrid/target.md](target.md)
