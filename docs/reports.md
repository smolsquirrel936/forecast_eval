# [reports.py](../reports.py)

**Role:** Performance-report charts — PNG + interactive HTML (SPEC §4.9).
**Pipeline:** artifact bundle on disk → **reports** → `report/*.png` + `report.html`.
**Depends on:** [metrics.py](metrics.md), `matplotlib` (required), `plotly` (optional)
**Used by:** [logging_io.write_all](logging_io.md) (auto), and as a standalone CLI

## Responsibility
Reads the parquet/CSV bundle from a run directory and renders three chart groups.
Runs automatically after every backtest, and is also a standalone CLI for
re-rendering from existing logs.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `generate_report(run_dir, data_path=None, …)` | function | render PNGs + HTML; returns paths written |
| `plot_equity_drawdown_*` | functions | equity curve + underwater drawdown (mpl + plotly) |
| `plot_price_fills_*` | functions | price series with BUY/SELL markers |
| `plot_signal_vs_realized_*` | functions | frictionless signal PnL vs realized (the drag) |
| `main(argv)` | function | CLI entry: `python -m forecast_eval.reports <run_dir>` |

## The three charts
- **equity_drawdown** — cumulative net PnL with an underwater drawdown panel.

### Drawdown as a percent of the account (since 2026-12-31)

When the run has a positive `capital` in `params.json` (real_data's `--capital`,
default 1 000 000), the equity chart gets a third panel under the points
drawdown, in the HTML and the PNG: the drawdown as a percent of the account.
Account = `capital` + cumulative net points × `point_value`; drawdown % =
(account − its running peak) / peak × 100, with the peak never below `capital`
(`_drawdown_pct`). One lot, not compounded, so the number depends on the capital
the run was given. User request 2026-12-31.

A bundle without `capital` (older runs, live run directories) gets no panel
rather than a percent of an invented base. `plot_equity_drawdown_*` take it as
the `capital=` keyword; without it they draw the old two panels, so the live
status page, which passes none, is unchanged.

### One hover line across the panels, raw figures (since 2026-12-31)

In the HTML equity chart (per-run report and live status page), hovering draws
one vertical line through every panel, and each panel labels its own value
there: strategy and buy & hold, drawdown in points, drawdown %. The date shows
under the panel the mouse is in. plotly links hover (`hoversubplots="axis"`) and
spans the spike (`spikemode="across"`) only over subplots on one x axis, so
`_share_one_x_axis` moves every row of the `make_subplots` figure onto `xaxis`.
`hoverdistance` is a large pixel count, not `-1`: plotly.js 3 drops the date
label at `-1`.

PnL values print as raw figures, not SI: hover `32,231.60` (`_POINTS_HOVER`),
ticks `30,000` (`_POINTS_TICKS`), on the equity chart and on signal_vs_realized.
The currency axes use `tickmode="auto"` without a grid: plotly's default for an
overlaying axis, `"sync"`, put its ticks at float values (7,999,910.92521) that
the SI format used to hide. User request 2026-12-31.
- **price_fills** — price (real ticks if `--data` given, else reconstructed from
  fills) with green ▲ BUY / red ▼ SELL markers.
- **signal_vs_realized** — the frictionless signal curve overlaid on realized PnL;
  the shaded gap is the execution + cost drag.

### Every cumulative curve opens at zero

MEASURED 2026-09-02. All three cumulative series — equity, drawdown, realized PnL
and the frictionless signal curve — emitted **one row per close**, so a run with a
single closed round trip produced a one-point line, and a `mode="lines"` trace
through one point draws *nothing*. The Cumulative PnL panel rendered empty on a
run that had made +359.59 points.

`_with_origin` prepends a zero row at the moment the curve was last flat: the
first trade's `entry_ts` for the equity and realized curves, the first non-HOLD
signal for the frictionless one. This is the missing datum rather than a display
trick — a curve that opens at +359.59 hides the step it exists to show, and the
two lines in the attribution panel have to start at the same height or the gap
between them, which *is* the panel, sits at the wrong height for the first trade.
It also gives `_buy_and_hold_curve` a window with width; a single-trade run
previously collapsed it to one print, so the reference line vanished.

A bundle whose `trades` frame predates `entry_ts` simply gets no origin.

`plot_equity_drawdown_plotly(..., until=)` (since 2026-11-21) holds the curve
and its drawdown flat from the last exit to `until`, so buy & hold runs from
the first entry to `until` too. The live status page passes its chart's end:
fullday's one round trip ended 10-31, and its buy-and-hold line stopped there
under a price chart that ran to 11-21. Realised P&L does not move while flat.
The per-run report passes nothing and draws as before.

## Key points / gotchas
- **PNGs always work** (matplotlib is a hard dep); the combined `report.html` is
  produced only when `plotly` is installed (`_HAS_PLOTLY`).
- An optional `--data` ticks CSV provides the price-chart background; large files
  are clipped to the fills' time window so the chart stays light.
- `generate_report` raises a precise `FileNotFoundError` listing any missing
  artifact — it expects a bundle written by [logging_io.write_all](logging_io.md).

## The train/test boundary
When the run held a tail back, all three figures — both panels of
equity/drawdown, price-with-fills, and signal-vs-realized — carry a dashed
orange rule at `train_split_ts` captioned `train ends`. All three share a
timestamp x-axis, so the boundary is the same instant on each.

- It is read from the run's own `params.json` (`_active_split_ts`), so a
  standalone `python -m forecast_eval.reports <dir>` re-render marks it too, and
  a bundle written before the feature simply has no key and renders as it always
  did.
- **It is drawn only when a tail was actually held back.** A default run records
  a `train_split_ts` as well — the boundary is then just the last bar — and
  drawing that would pin a meaningless rule to the right edge of every chart.
  `train_split_bars >= eval_bars` suppresses it.
- It never joins a legend: the equity panel already carries strategy plus
  buy-and-hold, and the price panel price plus BUY plus SELL. The caption says
  what it is without competing for that space.

`train_frac` renders in Settings as an **unsigned** percentage with trailing
zeros trimmed (`80%`, `75.5%`) — it is a share of a window, so the leading `+`
every other float carries reads as noise. On a `--train-bars` run the stored
value is `None` (the file records which flag was used, and that one was not), and
the table derives the share from `train_split_bars / eval_bars` instead.

## Related
[logging_io.py](logging_io.md) · [metrics.py](metrics.md) · [usage.md §7](../usage.md) · [SPEC §4.9](../SPEC.md)
