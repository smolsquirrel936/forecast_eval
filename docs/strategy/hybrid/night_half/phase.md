# [strategy/hybrid/night_half/phase.py](../../../../strategy/hybrid/night_half/phase.py)

**Role:** Dukas's six market phases and daily trend features from day closes, for both halves' open gates.
**Pipeline:** feeds the open gate of the night half's [emitter](emitter.md).
**Depends on:** numpy, pandas, the copied `daily_close_day.csv` / `daily_close_night.csv`   **Used by:** [strategy/hybrid/wiring.py](../wiring.md), [night_half/emitter.py](emitter.md)

## Responsibility
Copied verbatim from `autoresearch_night_fastdrop_1202:strategy/night/phase.py` (relative
imports one level deeper) for the hybrid SL/TP search (`autoresearch_trading_plan_hybrid_sltp.md`),
so the night half can run night iter22's phase gate. Since 2026-12-03 the closes extend
themselves, so live can trade on them. The night package's page,
`docs/strategy/night/phase.md` on that branch, describes the module in full.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `PHASES` | tuple | the six phase names, lower case |
| `DailyCloses(source="day", directory=None)` | class | the committed closes; `.extend(timestamps, prices)` adds each DAY session finished after the last one, and refuses bars that start more than a day after it |
| `PhaseClock(source, fast, slow, kind="sma", directory=None, closes=None)` | class | phases of the daily closes; `.at(t)` = phase of the last close stamped <= t; follows `closes` as it grows |
| `DailyTrend(names, directory=None, closes=None)` | class | log distance of the day close from its SMA; used by `gates.HalfGate`'s fast SMA |
| `refresh_file(data, directory=None)` / `python -m …night_half.phase <csv>` | function / command | append the day closes of an RPT tape or a live bar cache to `daily_close_day.csv` |
| `PhaseExit`, `FastLongExit` | classes | copied with the file; the hybrid wiring does not use them |

## Key points / gotchas
- **No look-ahead:** each daily close is stamped with its session's last bar (day about 13:44), and `at(t)` reads only closes stamped <= t.
- **The committed files end 2026-11-30 (day) / 2026-11-28 (night).** The forecaster router feeds every history it
  forecasts from into `DailyCloses`, so a run adds later day closes itself. The night source is not extended; the package does not use it.
- **A date counts as finished** at its 13:44 bar, or once a later bar exists when that minute never traded.
- **Refresh the file before a live restart:** a running process keeps its added closes in memory only.
- '' (no phase yet) never blocks.

## Related
[night_half/emitter.md](emitter.md) · [strategy/hybrid/wiring.md](../wiring.md)
