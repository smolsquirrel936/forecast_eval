# [live/status_report.py](../../live/status_report.py)

**Role:** render one self-contained HTML status page for the live simtrades. It is read-only and runs on demand.
**Pipeline:** `find_processes` + `find_deployments` → `collect_run` per deployment → `parse_shioaji_log` + `read_hardware` → `findings` → `render` into `status_report_template.html`.
**Depends on:** [live/artifacts.py](artifacts.md) (`strategy_sha`), [live/sessions.py](sessions.md) (`MINUTES_PER_SESSION`), [environment.py](../environment.md) (session hours, `classify_session`).   **Used by:** the operator

```powershell
# from the repo root (night/); writes simtrade_status_report_<YYYYMMDD_HHMMSS>.html there,
# stamped with the report time, so each run keeps its own page
uv run --no-sync python -m forecast_eval.live.status_report
# also dump the collected data; pin the report time for a reproducible build
uv run --no-sync python -m forecast_eval.live.status_report --json status.json --now 2026-10-01T18:30:00
```

## Responsibility
It answers "how are the running soaks doing?" without anyone reading logs by
hand. It covers basic info, data received, decisions, position, trading
performance, transactions, stability (logins) and hardware (VRAM and commit
charge). The same inputs and `--now`
always give the same page, except the hardware section, which is a live
snapshot by nature.

## Where each number comes from
| Section | Source |
|---|---|
| Which deployments exist | each `soak_epoch_<slug>.json` in `--outputs`, matched to **every** `live_*` folder with the same `soak_id`, oldest first |
| A deployment with no run folder (since 2027-01-02) | listed **ledger only** when `fills_<slug>.csv` exists: position, fills and P&L from the ledger, knobs from the package's current `PARAMS` (with its live config's sessions), no bars, forecasts or orders. Night's folder was deleted on 2026-12-28 while its ledger was kept; without this the page dropped night. A soak with neither folder nor ledger is still left out |
| Running or stopped, PID | `python.exe` processes running `-m forecast_eval.live.cli --strategy X`. Only the leaf of the `uv` → venv shim → interpreter chain counts |
| Sessions, bars, decisions, re-logins, alerts | every folder's `session.jsonl`, in order |
| Ticks | every folder's `ticks.csv` |
| Orders | every folder's `orders.csv`, summed |
| `params.json`, warm-up | the **newest** folder only |
| Fills, round trips, P&L, open lot (§5 metrics, equity curve and price-chart markers; §6) | **every row of the fill ledger `fills_<slug>.csv`**, paired FIFO from its first row (`collect_transactions(..., book=)`, `collect_performance(..., ledger_only=True)`), since 2026-11-21. Without a ledger: the newest folder's `fills.csv` and `trades.csv` plus `catchup_<slug>.csv` (`with_catchup`), as before |
| §5 price line and buy-and-hold | the soak's `ticks.csv` at one row a minute; minutes it lacks, over its span and the markers', from `bars_cache_<slug>.csv`, then the other `live_*` captures, then the other bar caches (`_fill_price_gaps`) |
| Orders and whether each filled (§6) | every folder's `orders.csv`, summed, matched against every folder's `fills.csv` (each fill once) |
| Heartbeat, failures | `live_restart_<slug>.json` |
| Owner's position view | `events_<slug>.jsonl` |
| Position "now" | the fill ledger `fills_<slug>.csv`, net of every row (what the owner seeds from); the last bar's position when there is no ledger |
| Successful logins, SDK errors | `shioaji.log` (“Stored new token” per PID, UTC converted to local time) |
| VRAM / RAM per process | Windows `GPU Process Memory` counters + `Get-Process` (nvidia-smi shows N/A per process on WDDM) |
| Knobs missing from `params.json` (`long_only`, a routed package's `day_`/`night_` band and gate) | the package's `PARAMS` literal, parsed with `ast` |

## A soak is every run folder, not the newest

Each `--resume` restart opens a new run folder under the same `soak_id`. Until
2026-10-03 the page read only the newest, so every count went back to zero at a
restart. MEASURED that day after a weekend restart: 0 forecasts on the page,
453 on disk. It now reads all of them, oldest first. Two details make the join
correct:

- **`bar_idx` restarts at 0 in every folder**, so a bar is keyed by
  (folder, bar_idx). A forecast's realized return is the price `horizon` bars
  later along the soak's whole bar series (the forecast event's own
  `horizon_bars` when it logs one, since 2026-11-26: a hybrid with per-half
  horizons has no single one; the page then labels the horizon `per-half`), so a horizon that crosses a restart
  is still scored, against the next bars the model actually saw.
- **Fills and trades are the ledger's, not a folder's** (since 2026-11-21).
  `live/cli.py` seeds the replayed ledger into each resumed run
  (`fills_replayed`), which is why the newest `fills.csv`/`trades.csv` were read
  until then. But a refused replay leaves only a synthetic fill there (below),
  and a ledger replayed afterwards matches no folder. Orders are not replayed
  and are summed.

## The transaction record (§6, since 2026-10-18)
Per deployment: the position still held, every order with its outcome, and
every closed round trip with its net P&L in points and TWD. Added because the
other sections count orders and fills but never list them, and a held lot
appears in no file as such.

- **Order outcome is matched, not recorded.** `orders.csv` and `fills.csv`
  share no order id (the venue's `ordno` is only in `owner_session.jsonl`), so
  an order takes the first unclaimed fill on its side between its bar and the
  next order's. A deployment holds at most `max_position` and the owner cancels
  an unfilled limit after 15 min, so that window holds at most its own fill.
  One with none is **no fill**: on 2026-10-17 night's two closes were cancelled
  this way and its long stayed open.
  The outcome is read from every folder's `fills.csv`, each fill once: a
  refused resume replay leaves only a synthetic fill in the newest folder, and
  on 2026-11-21 all 11 of night's orders read *no fill* against it.
- **With a ledger, no fill is "unmatched"** (since 2026-11-21, the user's
  decision). "Fill records" counts the ledger's rows, marked *(ledger)*. A
  ledger row with no order behind it (a replay, an expiry settle, a catch-up,
  a hand-added row) is not a fault, so `unmatched_fills` is 0 and neither the
  callout nor the WARN finding appears.
- **Without a ledger, fill records ≥ filled orders, always.** "Fill records"
  counts `fills.csv` rows. Each fill is claimed by one order at most, so the
  records can only exceed the filled orders, and they are equal when every
  fill is explained by an order. The difference is `unmatched_fills`, flagged
  in the row, in a callout above the deployment's tables, and as a WARN
  finding. Causes: an order filled in parts, a fill added to the ledger by hand
  (2026-10-06), or a fill that arrived after the next order's bar.
- **The open position is the fills' FIFO remainder.** `trades.csv` holds only
  closed round trips.
- **"Now" is the fill ledger, and a disagreement with the last bar is a WARN**
  (since 2026-11-11). A flatten run with the deployments stopped (§6.2 of the
  runbook) or a row added by hand (§6.9) reaches `fills_<slug>.csv` and no bar,
  so the last bar would still show the lot. The finding names both numbers.
  First seen after the 2026-11-11 flatten.
- **Sections 5 and 6 are the whole fill ledger** (since 2026-11-21, the user's
  decision: "the graph should reflect what venue recorded, even they are
  generated by replay"). Every row of `fills_<slug>.csv`, from its first, goes
  to `collect_transactions(..., book=)`, which pairs them FIFO into the round
  trips, the open lot and the fees; section 5's metrics, equity curve and
  price-chart markers (`collect_performance(..., ledger_only=True)`) take the
  same rows and round trips, so both sections count the same trades. The run
  folders' `fills.csv`/`trades.csv` are no longer read for them, for two
  reasons. A `--resume` whose ledger replay disagrees with the venue seeds one
  synthetic opening fill at the venue's average price, stamped at the restart
  (`fills_synthesised`), and none of the earlier fills: on 2026-11-21 night's
  chart drew a SELL @ 35765 at 03:30 against a market near 34000. And the
  ledgers replayed on 2026-11-19 and 11-21 match no run folder: fullday showed
  the folder's −6,703 from trades the ledger no longer has, and hybrid a SELL @
  39056 the paper venue booked against a 38542 limit. The window is the
  ledger's, not the soak's, so a deployment whose ledger has no row in the
  current soak (fullday, flat since 10-31) still shows its round trips.
  Without a ledger, section 6 is the newest folder's `fills.csv`/`trades.csv`
  with the soak's later ledger-only fills (`ledger_fills=`, marked *from the
  ledger*), as before.
- **Section 5 draws "Price with fills" above "Cumulative net PnL", on one time
  axis** (since 2026-11-21). The PnL chart (`plot_equity_drawdown_plotly`)
  spans the first round trip's entry to the last one's exit, with buy-and-hold
  cut to that window; the price chart spans its line and markers. Read one
  above the other they showed different dates (day: PnL to 11-17, prices to
  11-21), so `collect_performance` pins every x axis of both figures to the
  earliest and latest time either draws. The strategy curve is held flat from
  its last exit to that end and buy & hold runs from the first entry to it
  (`until=`, the user's choice): fullday's dotted line had stopped at its one
  round trip's exit, 10-31.
- **Each closed round trip is drawn on the price chart** (since 2026-11-21,
  the user's request). `_round_trip_traces` adds one trace per result
  ("winning round trip" green for net > 0, section 6's wins; "losing round
  trip" red): a plain line from the entry fill to the exit fill, under the
  BUY/SELL markers and with no end markers of its own, which overlapped them.
  The hover reads `#n SIDE entry → exit`, points, net and
  holding time; `#n` is the round trip's number in exit order, the "#" column
  of section 6's table. The open lot and roll legs get no line of their own (a
  ledger roll pair closes one round trip and opens the next).
- **Section 5's price line has no downtime holes** (since 2026-11-21). The
  capture only exists while the
  deployment runs, so the line stopped at every downtime and plotly bridged it
  with a straight segment, under fills booked while stopped (a flatten, a
  catch-up, an expiry settle). The missing minutes now come from the bar cache,
  which a start backfills with the venue's kbars, and from the other
  deployments' records of the same market. The deployment's own capture always
  wins a minute, so a soak that ran throughout charts as before. The bar
  caches carry what the backfill fetched: after the 2026-11-19 start, the
  minutes before the 11-17 roll are the December contract, so November fills
  there sit one month spread (about 40 to 150 points) off the line.
- **A catch-up record replaces the venue's round trips it covers — only
  without a ledger** (2026-11-12 to 11-21, the user's decision; since
  2026-11-21 a deployment with a ledger shows the ledger alone and
  `catchup_<slug>.csv` is not read). Where `catchup_<slug>.csv` exists
  ([catchup](catchup.md)), section 6's round trips are the record's paper round
  trips, paired FIFO from flat and marked *catch-up, paper*, plus the venue's
  round trips **entered after the record's last row**. "Realised net P&L" and
  "Closed round trips (wins)" count that list, and the row names where the
  record ends. The venue trades of the same stretch drop out: on 2026-11-12
  day's realised read +8,580.9 (the paper take-profit close of the 10-28 short)
  instead of +2,705.7 (the flatten that closed it at the venue). The open lot,
  the orders, the fill counts and the fees stay the venue's, and **section 5
  stays the venue's record**, so the two sections differ wherever a record
  exists. A record must start with the entry of any lot its first row closes;
  catch-ups write it since 2026-11-12, and the first three records had it added
  by hand.
- **Unrealised P&L is the open lot at the newest bar's price, before fees**
  (since 2026-11-05). The entry fee is already in "Fees on all fills" and the
  exit fee is not paid until the lot closes. The row names the price and bar
  time it used; for a stopped deployment that bar is its last one, not now.
- **Times are cut to the second as ISO text.** `fills.csv` writes nanoseconds
  after a space, which JavaScript's `Date` is not guaranteed to parse.

## What it deliberately does not do
- **Never imports a strategy or the broker.** `PARAMS` is parsed, not
  imported, because importing `wiring.py` pulls in the forecaster and torch.
  Nothing in it is imported by `cli.py` or `owner_cli.py`, so adding or editing
  it cannot change a running soak.
- **Writes nothing except `--output` (and `--json`).** All other files are
  only read. A line being written mid-read is skipped, not fatal.
- **No free-form commentary.** Every key finding is a fixed rule with a
  threshold: VRAM ≥ 85 %, commit ≥ 80 %, heartbeat older than 5 min, any lost
  minute, failed or unconfirmed re-logins, SDK errors, any fill no order
  explains. An unattended page can't
  rely on someone's judgement of the numbers.
- **No history.** Hardware is one reading. Nothing records it over time.

## Two definitions worth knowing
- **Lost minute:** a minute with a trade in `ticks.csv` but no bar. A session
  short of 300/840 bars is normally a quiet market, because a bar is only built
  for a minute with a print. Minutes at or after the newest bar are excluded,
  since that bar may not be flushed yet.
- **Decision funnel:** the band and `min_prob` stages are rebuilt from each
  forecast's `predicted_return` / `prob_up`. "Vetoed by trend/path" is what is
  left once emitted signals are counted. A forecast with **no** `prob_up` (night's
  price ridge) passes `min_prob`, as the emitter does: before `f60f7d8`
  (2026-11-12) the page counted every such forecast as a `min_prob` failure, so
  night read "56 failed min_prob, 0 vetoed" when the truth was 0 and 41.
- **A routed deployment (hybrid) is banded per session** (since 2026-10-27): each
  forecast is judged by its own session's half (`day_`/`night_` knobs from the
  package's `PARAMS`), and the page shows both bands and gates. Like
  `long_only`, a `--param` on a half knob is not reflected.

## Public surface
| Symbol | Kind | One-liner |
|---|---|---|
| `main(argv)` | function | CLI: collect, render, print the findings |
| `default_output(now, root)` | function | the default page path, `simtrade_status_report_<YYYYMMDD_HHMMSS>.html`, stamped with the report time (so `--now` fixes the name too) |
| `collect(outputs, log, now, *, processes, hardware, tz)` | function | every input as one JSON-able dict. `processes`/`hardware` are injectable |
| `render(data, template)` | function | the HTML page, with the data embedded and `</` escaped |
| `find_processes(procs)` | function | owner + one leaf process per `--strategy` |
| `find_deployments(outputs)` | function | `Deployment`s, keyed by soak id |
| `collect_run(dep, outputs, now)` | function | one deployment's sessions, ticks, decisions, positions, transactions, stability |
| `collect_transactions(orders, fills, trades, mark)` | function | orders with their matched outcome, closed trades, the open lot valued at `mark` (the newest bar), totals |
| `parse_shioaji_log(path, pids, tz)` | function | logins, attempts and errors per PID |
| `read_hardware(pids)` | function | VRAM/RAM per PID, GPU totals, commit charge. Each probe degrades to `None` on its own |
| `findings(data)` | function | the rule-based key findings |
| `session_of(ts)` | function | the session a timestamp belongs to, labelled by the date it opened |
| `package_params(package)` | function | the package's `PARAMS` literal, without importing it |
