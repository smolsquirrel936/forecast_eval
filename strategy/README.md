# strategy/ — what `simtrade_0929` trades

The four packages (`day/`, `night/`, `fullday/`, `hybrid/`) as they stand on the
local branch `simtrade_0929`, forked from `main` @ `f830f7d` on 2026-09-29 for
the three-session simulation trade. The branch is **not** meant to merge into
`main`. The plan and every decision behind it: `../SIMTRADE_0929_PLAN.md`.

Live builds each deployment from its package's `wiring.py:make_strategy`
(LIVE_STRATEGY_ROUTING_PLAN D2), so **the `PARAMS` below are what the simtrade
places orders on.** `live/config.py` holds only the provenance record.

## Shared by all four

| | |
|---|---|
| Forecaster | Toto2-1B (`Datadog/Toto-2.0-1B`), context 3008 bars, horizon 30 bars — except night (Timestral-209M, since 2027-01-02), fullday (Timestral-209M, since 11-19) and hybrid (two price ridges, since 12-03) |
| Emitter | `ThresholdEmitter`, trend filter + path momentum on, `full_confidence_prob` 0.9 (hybrid: one per half, behind a router) |
| Trader | limit orders at `aggression_ticks` 0, `max_position` 1, no-flip, no pyramiding |
| Exit rule | `EntryPercentStop` (`exits/pct_stop.py`) at each package's `stop_pct` — closes when the price moves `entry_price × stop_pct` against the position, checked every tick, filled at the next print. Otherwise positions close only on an opposite signal. Hybrid routes one per half (`RoutedExitRule`) |
| `forced_close` | `False` — positions carry across sessions, nights and weekends |

## Day — `day_split_iter02`

| Knob | Value |
|---|---|
| band | buy +0.001 / sell −0.001 |
| `min_prob` | 0.65 |
| `stride_bars` | 30 |
| sides | long and short |
| `stop_pct` | **0.10** (since 2026-10-12, `aace5c7`) |

- **Source:** `autoresearch_split_0.7_day` @ `58e81b0`, the split loop's
  **baseline**. Its code is identical to `main` — iter01 and iter02 only added
  ledger rows. The only day change on this branch is the stop.
- **Score:** Calmar **5.1186**, 79 trades, on the **train 70 %** of the day eval
  window (split at 2021-12-02 13:23).
- **Rationale:** the band and gate are the W5b day search's cell
  (DAY_SESSION_PLAN), restored exactly by the 2026-09-14 reset
  (DAYNIGHT_TOTO2_RESET_PLAN). The loop's later keeps — `min_prob` 0.60
  (iter06, 5.3356) and a same-day loss cooldown (iter08, 5.6063) — are **not**
  taken.
- **Stop:** `stop_pct` 0.10 is `day_pctstop_iter05`
  (`autoresearch_day_pctstop_1012` @ `6aaa7bb`), the sweep's one cell above the
  incumbent: train Calmar **5.3659**, 80 trades, net +8 012, max drawdown
  −1 493. It fired twice, both in 2011, and never on the held-out tail. Every
  narrower width is much worse (stopcmp_20261018_145644, train Calmar: 0.03
  3.80, 0.05 2.06, 0.07 1.99); 0.20 and wider never fire (max MAE 17.44 %).
- **Live source record:** `PINNED_DAY` still reads `3c3ae38`, Calmar
  **1.6937**, and the banner prints that. It is accurate — the same settings —
  but measured on the **whole** eval window of a different research run. 1.6937
  and 5.1186 are the same strategy scored on different windows; neither is a
  forecast of the other.

## Night — Timestral `night_split_iter28` + hold28_cool28 + trail + stop (since 2027-01-02)

| Knob | Value |
|---|---|
| forecaster | **Timestral-209M** (`forecaster.py`), context **4096**, horizon **120** |
| `stride_bars` | **30** |
| band | buy **+0.00018** / sell **−0.00018** |
| `min_prob` | **0.5** |
| emitter filters | `min_trend_ticks` 3, `short_window` 3, trend filter and path momentum on (class defaults, declared in `PARAMS`) |
| sides | long and short |
| `min_hold_signals` / `loss_cooldown_signals` | **28** / **28** forecasts (14 h of night bars each) |
| `stop_pct` | **0.05** |
| take-profit trail | arm **0.07** / trail **0.03**, no taper |

- **Adopted 2027-01-02 (user decision), replacing the price ridge of
  2026-11-09**, which the user dropped without a backup (its files, tests and
  docs are deleted; git history keeps them).
- **Sources.** Forecaster, emitter and band: `night_split_iter28` (`39bf39c`,
  branch `autoresearch_split_0.7_night_timestral_1230`); `forecaster.py` and
  `emitter.py` are that commit's files unchanged. Trader gates, trail and stop:
  the iter28 drawdown study (branch `autoresearch_night_iter28_dd_1231`,
  `outputs/night_iter28_dd_1231/SUMMARY.md`). Only the two trader gates used
  were ported; the study's failed gates were not.
- **Evidence** (15 stride schedules, front-only night tape, Train to
  2024-02-28 01:30, medians; changes are medians of per-schedule changes):
  - hold28_cool28 vs iter28 alone: Train Calmar 3.5 → 4.8, Test MTM DD −13 151
    → −10 703 points.
  - trail 7 %/3 % vs none: the one Train-neutral cell of 14 (Calmar +0.0, 9/15);
    Test MTM DD % +7.7 (13/15), Test return +23.9 % (12/15).
  - stop 5 % vs none (on the trail): Train-neutral (fires ~3 times per Train
    schedule); Test DD % +3.2 (9/15), return +10.2 % (10/15); 1-3 % lose Train.
  - Levels with all three: Train Calmar 5.2, Train return 79 %, Test MTM DD
    −28 % / −9 078 points, Test return 76 %.
- **Caveats.** The Test period was seen while choosing the trail and the stop,
  and iter28's own search had already spent it, so nothing here is out of
  sample. Most of the trail's Test gain is the 2026 rally. Live starts its
  30-bar forecast schedule at its first live bar, so expect the 15-schedule
  median, not any one schedule.
- **Port check:** `--strategy night --warmup-bars 5813 --train-bars 1332082`
  with no `--param` on this branch reproduces the study's p00 run byte for byte
  (trades, fills, signals).
- **Live notes.** Night loads Timestral on the GPU again (VRAM not measured
  for this context; the VRAM check is skipped, as for fullday, because it is
  not Toto2). The warm-up default is 32
  calendar days (4096 + 30 × 500 bars). A held lot at restart needs the
  trail's `best_price` (`exit_state_night.json` or `--exit-state`); the hold and
  cooldown counters are in memory only, so a restart restarts a held lot's
  28-forecast hold and clears a cooldown.

## Fullday — `fullday_split_iter14` (since 2026-11-19)

| Knob | Value |
|---|---|
| forecaster | **Timestral-209M** (`mistralai/Timestral-209M`, `strategy/fullday/timestral.py`), context **2048**, horizon **5**, stride **5** |
| band | buy +0.001 / sell −0.001 |
| `min_prob` | **0.65**; `entry_min_prob` 0.65 (= `min_prob`, inert) |
| filters | `trend_filter` **off** (the stream is a fade; the momentum filter vetoes it), `path_momentum` on |
| entries | **passive**: a limit 1 tick beyond the price (SELL above, BUY below), resting through up to **3** HOLD forecasts (`entry_passive_ticks` 1, `entry_rest_forecasts` 3) |
| sessions | opens in the **NIGHT** session only (`night_only_open`); closes and exits at any time |
| exits | **5-bar horizon exit** (`time_exit_bars` 5, `strategy/fullday/time_exit.py`), marketable. No stop, no lock, no cooldowns (all at their controls) |

- **Source:** tag `fullday_split_iter14` (`f3efaa4`) on
  `autoresearch_split_0.7_fullday_b`, forked from `main` @ `72e801e`; plan
  `../../research_plan_fullday_split07.md` (loop restart
  2026-11-17), ledger `results_fullday.tsv` on that branch. The loop ran the
  config as command-line flags on main's untuned package; here it is `PARAMS`.
  Ported, not merged (user decision 2026-11-19).
- **Port check:** a bare `--strategy fullday` (warmup 5000, `--train-bars
  1690953`, the loop's forecast cache, 483 130 hit / 0 computed) reproduces
  `outputs/fullday_split_iter14_20261117_060713` byte for byte: trades, fills,
  orders, signals and forecasts.
- **Score (train 70 %, to 2024-03-18):** Calmar **286.3**, 355 trades, net
  +17 826.6, max drawdown −62.3, hit 0.744.
- **Held-out 30 %** (read after the loop, from the same run's trades, by exit
  time): 116 trades, net **+8 544.9**, max drawdown −158.0, hit 0.647. Since
  2026-08-21: 21 trades, +810.1. The holdout took no part in the search.
- **Robustness the loop measured (iters 15–17, not kept):** 2-tick passive
  entries keep 79 % of the Calmar; fees ×2 keep 81 %; every year 2018–2023 is
  net positive.
- **Restart:** the horizon exit is *adoptable as expired*. A lot adopted on
  `--resume` closes on the first bar, so fullday no longer needs
  `exit_state_day_night.json` or `--exit-state` (caution 16 no longer applies
  to it).
- **Live roll:** a roll's re-open bypasses the night-only gate and the passive
  offset (fullday rolls at 12:45, in the DAY session).
- **Replaced:** `fullday_rev_iter34` (Toto2-1B), below. Cautions 20–22.

## Fullday 2026-10-27 → 2026-11-19 — `fullday_rev_iter34`

| Knob | Value |
|---|---|
| band | buy +0.001 / sell −0.001 |
| `min_prob` | 0.50 (the emitter's gate; it gates exits too) |
| `entry_min_prob` | **0.60**: an OPEN from flat needs this directional probability; closes are never gated |
| `stride_bars` | **10** |
| sides | long and short |
| exits | `stop_pct` **0.05** + `lock_after_pct` **0.03**: once a trade is 3 % in profit, a return to its entry closes it (`strategy/fullday/exits.py`) |
| `reentry_cooldown_signals` | **16**: after a close, an open on the same side is skipped for 16 signals (~2.7 h); the other side opens freely |
| `stop_cooldown_minutes` | **4320** (since 2026-11-08): after a stop-sized loss (≥ 98 % of `stop_pct`), an open on the same side waits 3 days of clock time; the other side opens freely |

- **Source:** `autoresearch_fullday_reversal_1026` →
  `candidate_fullday_iter34` (merged 2026-10-26 as `4104409`). It is the loop's `iter34`;
  the loop's last kept run (`iter35`, cooldown 48) was not taken. Plan and
  results: `../../research_plan_fullday_reversal.md`, phase 2. Both
  branches were deleted 2026-11-15; their commits are on this branch (loop tip
  `a17466a`, merge `4104409`).
- **Score:** train-70 % Calmar **4.4463**, 181 trades, net +10 789, max
  drawdown −2 427 (the replaced config: 3.2466). Its reversal ride is 0.3614
  against 0.4065, so it gets off the wrong side of a reversal sooner.
- **Held-out 30 %: optimistic.** Approximate Calmar **4.06** (net +19 513,
  drawdown −4 804) against the replaced config's 3.53, with a quicker ride
  (Δ −0.048 [−0.090, −0.007]). But it was read *after* iter35 failed there and
  six configs were compared on it, so the held-out window took part in the
  choice. This simtrade is its first clean out-of-sample test.
- **Live-only fixes it carries** (the backtest has no rolls):
  - the runtime's `rolling()` hook (`main` `825f069`), so the cooldown lets a
    roll's re-open through;
  - the roll's re-open keeps the original entry, so the stop and the lock keep
    measuring from it, as in the backtest.
- **Stop cooldown, added 2026-11-08 (user decision):** built and measured on
  branch `strategy_test_1108` (`9e31443`, deleted 2026-11-15); only the fullday Trader/wiring part
  is on this branch. Every forecast schedule was run over the whole tape
  (`outputs/strategy_test_1108_stopcd/`, deleted 2026-11-15). Median of 10:
  - net +14 798 → **+18 623**, Calmar 1.24 → **2.17**;
  - the new holdout from 2026-08-21: −6 316 → −3 182.

  **Weak evidence.** The gain is mostly that holdout, which is what prompted
  the rule. Train is mixed (median +8 595 → +8 440), and 6 of 10 schedules
  lose a little on 2024-01 → 2026-08. It is a crash-risk control, not a
  strategy improvement.

  **Live gap:** the cooldown is held in memory only. A restart within 3 days
  of a stop forgets it, and the restarted deployment may re-enter on the
  stopped side.
- **Replaced:** `fullday_split_iter07` + `stop_pct` 0.05, below. Its soak ran
  from 2026-09-29 to 2026-10-23.

## Fullday until 2026-10-26 — `fullday_split_iter07`

| Knob | Value |
|---|---|
| band | buy +0.001 / sell −0.001 |
| `min_prob` | **0.50** |
| `stride_bars` | **15** |
| sides | long and short |
| `stop_pct` | **0.05** (since 2026-10-18, `bb7a602`) |

- **Source:** `autoresearch_split_0.7_fullday` @ `394ce85` (the later `620b338`
  only repaired a ledger row).
- **Score:** Calmar **2.8213**, 134 trades, on the **train 70 %** of the fullday
  eval window (split at 2024-01-18 03:35).
- **Rationale (the keeps, in order):**

  | iter | change | Calmar |
  |---|---|---|
  | 02 | baseline — DAY's band and gate, inherited at the split | −0.2061 (67 trades) |
  | 03 | stride 30 → 15 | 1.4452 |
  | 05 | `min_prob` 0.65 → 0.60 | 1.6797 |
  | 06 | `min_prob` → 0.55 | 2.8112 |
  | 07 | `min_prob` → 0.50 — "gate vacuous, walk ends" | 2.8213 |

  Not taken: the later keeps — buy band 0.0009 (iter08), a 500-tick stop-loss
  (iter09), buy band 0.0008 and sell band −0.0009 (iter12–13, 5.7392).
- **Stop:** `stop_pct` 0.05, from the width comparison in
  `output_backup/outputs_20261027/stopcmp_20261018_145644` (warmup 5000, `--train-bars 1651591`):
  train Calmar **3.2466**, 142 trades, net +9 674, max drawdown −2 980, 12
  train firings. The other widths (train): none 2.8213, 0.03 2.0734, 0.07
  2.6855, 0.10 2.7895; 0.20 and wider never fire (max MAE 11.98 %). Whole data,
  including the never-scored held-out 30 %: 0.05 7.6706, none 6.1216, 0.10
  7.3612, 0.07 4.5121. Replaced 0.10 (`c7e2178`, 2026-10-12).
- **Live source record:** `PINNED_FULLDAY` stays `None`/`None`; its note and
  `wiring.py` docstring now name this commit instead of "UNTUNED, DAY's band".

## Hybrid — `hybrid_ddsltp_d2_none__n4_tr7` (since 2026-12-03; not yet started)

The DAY half trades the DAY session and the NIGHT half the NIGHT session, one
position between them; a lot carries across the session change and the incoming
half manages it (`strategy/hybrid/router.py`). It replaced the Toto2 hybrid
(`hybrid_split_iter22` with its later stops, trail and night opens).

| Knob | Day half | Night half |
|---|---|---|
| forecaster | price ridge on day bars, target 300 (`ridge_day_h300.json`, fitted to 2024-03-22) | price ridge on night bars, target 1140 (`ridge_h1140_front.json`, fitted to 2024-01-18) |
| band | ±0.0002 | ±0.0006 |
| no new short in | Bullish, Warning | Bullish, Warning |
| no new long in | Bearish, Distribution | Warning, Bearish, Distribution, or while the day close is below its 10-day SMA |
| phase averages (day close) | SMA 75 / 200 | SMA 75 / 150 |
| stop (on that session's bars) | **2 %** | **4 %** |
| take-profit trail | none | arm 7 %, give back 4 % tapering to 3.2 % over the next 10 % |
| shared | stride 15, context 15 000 full-day bars, CPU only; no opens for 40 days after the closed trades lose 15 % from their peak | |

- **Source:** `autoresearch_hybrid_ddsltp_1203` @ `bc9301f` (local branch), placed without merging it. Plans and
  results: `../../research_plan_hybrid_{ridge,sltp,dd,ddsltp}.md`.
- **Score** (medians of 15 forecast schedules, percent of entry price, 1 lot, open
  losses included): Train 2018-01 .. 2025-08 net 110.6 %, drawdown −19.0 % (worst
  −23.0 %), Calmar 5.90, 273 trades; 2025-09 .. 2026-11 net 64.0 %, drawdown −18.1 %
  (worst −20.6 %), Calmar 3.46. The second window was read several times, so it is not a
  clean test; the bars after 2026-11-30 are.
- **User decision against the rule:** the loop's rule asked for a smaller Train drawdown on 10 of 15 schedules;
  this row has 9. The row that passed is day stop 3 %.
- **Parity (2026-12-03):** a bare `--strategy hybrid` run gives byte-identical fills to the research row on
  15/15 schedules, and the live runtime fed tape bars gives the backtest's fills through
  eight restarts into held lots (`outputs/hybrid_ddsltp_1203/live_parity.py`).
- **Daily closes.** The gates need up to 200 days of day closes. `night_half/daily_close_day.csv`
  holds the past (through 2026-11-30) and the running process adds each day's close from its own bars. **Refresh the file before a
  restart** (from `night/`; a live bar cache reaches back about 26 trading days, an RPT
  tape further):

  ```powershell
  uv run --no-sync python -m forecast_eval.strategy.hybrid.night_half.phase outputs/bars_cache_hybrid.csv
  ```

  A start whose bars no longer reach back to the file's last day refuses and prints this command.
- **Restart into a held lot** needs the night trail's `best_price`: `exit_state_hybrid.json`, written
  while live, or `--exit-state best_price=<value>`.
- **Live gap:** the loss pause is held in memory only (user decision). A restart forgets the running loss and any pause. In the
  backtest it fired 0–2 times per schedule, in 2020 and 2022.
- **Live:** slug `hybrid` (its own ledger, bar cache and wire; never fullday's `day_night`). `PINNED_HYBRID` stays
  `None`/`None`; its note names this row.

## Cautions

1. **The Calmars are not comparable.** Day, fullday, hybrid and night are
   train-70 % figures, but on different tapes and cuts (night: 15-schedule
   medians on the front-only tape, Train to 2024-02-28).
2. **Day's and fullday's held-out 30 % has never been scored**
   (TRAIN_TEST_SPLIT_PLAN §4.4). This simtrade is their first out-of-sample
   exposure. Hybrid's later window (2025-09 on) was read several times.
3. **Night's held-out 30 % is spent.** iter28's loop read it (its best Train
   cell reversed there), and the drawdown study chose the trail and the stop
   with it visible. Nothing in night's numbers is out of sample.
4. **Night trades both sides**, as it has since `night_iter30`.
5. **Fullday's probability gate is nearly idle at 0.50.** It still rejects a
   signal whose own direction has probability under one half (`emitter.py:180`),
   but moving 0.55 → 0.50 left the trade count at 134 — the loop's "gate
   vacuous". The loop's 500-tick stop-loss (iter09) is not taken; fullday's
   only stop is the 5 % `stop_pct` (caution 15).
6. **Positions are long-lived.** `forced_close=False` everywhere; W5b measured a
   median hold of **20 days** for day's settings. Positions ride through the
   other sessions and weekends, managed only by the percent stop.
7. **The account can hold up to 4 lots in one direction** — fullday and hybrid
   each overlap both day and night, and the owner nets them into one account
   book. No
   `--max-daily-loss-points` and no `--kill-file` are set (decided 2026-09-29).
8. **Four deployments under the owner is untested.** STRATEGY_SPLIT_PLAN §23
   lifted the one-instance rule for two deployments, one lot each, ten minutes.
   Three have run full sessions since 2026-09-29; hybrid's first start makes
   four.
9. **Data allowance.** Five logins subscribe the same tick stream; what that
   costs against the 500 MiB/day allowance is unmeasured (§18.13). The owner
   warns below 50 MB but does not stop.
10. **Night's banner is accurate.** `LiveConfig.describe()` prints the run's
    resolved knobs; since 2027-01-02 it reads `ckpt=mistralai/Timestral-209M
    ctx=4096 stride=30 horizon=120 band=±0.00018 min_prob=0.5 trend=3.0`, and
    the four emitter filters are in `PARAMS` and `params.json`. It does not
    print the hold/cooldown gates, the stop or the trail.
11. **Warm-up lengths.** The defaults are 13 calendar days for fullday, 32 for
    night (context 4096 + stride 30 × 500, since 2027-01-02) and 84 for day. Priming needs 3 non-HOLD signals in the window; if
    either stops with `emitter priming incomplete`, re-run it with
    `--warmup-days 30`. It refuses before trading, so a retry is safe.
12. **Re-logins and the 5-connection cap.** Shioaji allows 5 connections per
    `person_id`; the owner plus four deployments hold 5. Each process re-logs in
    before every open with `force_refresh=True`, which opens a new connection
    ~30 s before the old one drops. The owner goes first (08:37, 14:52); since
    2026-10-18 the deployments follow 40 s apart (day 08:40:00, night 08:40:40,
    fullday 08:41:20, hybrid 08:42:00; 14:55 likewise), so each spike makes 6.
    **6 was MEASURED on 2026-10-26** (`multi_deploy_probe --sessions 6`): all
    coexist and the first session stays usable. 7 or more is unmeasured. Watch
    the consoles at 08:40–08:45 and 14:55–15:00 for `VERIFY_FAILED` or
    `relogin` failures. Logins per day (~40) are far under the 1 000/day cap.
13. **Day and night warm up on tape bars spliced to broker bars.** The broker
    serves minute bars only for listed contracts (the front month and the one
    before), so a first run into an empty `outputs/` cannot reach the history
    priming needs. On 2026-09-29 day stopped with `emitter priming incomplete:
    2/3 samples from 5142 bars`: `202609` had expired on 09-16, and `202610`
    before the roll was the thinly traded back month. Both caches were therefore
    seeded from the RPT tapes (`live/seed_cache.py`, DAY_SESSION_PLAN C7; the
    mix was accepted in D4, 2026-08-24). Consequences, measured that morning:
    - day's context is RPT bars to **08-21**, then only `202610` back-month bars
      (~160 a session instead of ~300) until the 09-16 roll. Its 3 008-bar
      context (~10 day sessions) still reached into that thin stretch on 09-29
      and clears after about four more sessions;
    - night's and fullday's contexts (~3.6 and ~2.6 sessions) lie entirely
      after the roll;
    - all three primed with **4** samples, just over the floor of 3.
14. **Old run folders moved.** `outputs/` was renamed to
    `output_backup_260929/` on 2026-09-29; every `outputs/...` path in the plans
    and in AGENTS.md (the autoresearch run folders, `archive_*`) now lives there.
    On 2026-10-27 that folder became `output_backup/pre_simtrade_260929/`, and
    `outputs/` was cut down to live state only: finished loops and reference
    runs (e.g. `stopcmp_20261018_145644`) went to
    `output_backup/outputs_20261027/`. `output_backup/README.md` maps them.
15. **The stops.** Every stop width was chosen on bars it was scored on.
    Night's has no held-out tail at all. Fullday's 0.05 is an **isolated
    peak**: 0.07 falls below no stop on both windows, so a small shift in the
    market could put it on the wrong side. Day's 0.10 is flanked by worse
    cells on both sides (0.08 4.79, 0.12 5.09). Other points:
    - **Gaps:** a stop fills at the next print past its level, so a gap fills
      far beyond the width. Night's 2024-08-05 firing filled at −15 % against
      a 10 % stop.
    - **Re-entry:** a stopped position can be re-entered on the next signal.
      This is where narrow stops lose: day at 0.05 re-entered lower and lost
      about 4 000 points.
    - **Resume:** a position carried into a `--resume` start is judged against
      the current width at once. One already beyond it closes on the first
      tick.
16. **Fullday resumes a held lot only with its lock's best price** (since
    2026-10-29; from 10-27 to 10-29 it could not resume at all). The break-even
    lock tracks the best price since entry, which the venue cannot supply, so
    the lock is not `adoptable`. It is `restorable`: live writes the best price
    to `outputs/exit_state_day_night.json` on every change, and `--resume`
    restores it from there.
    - **No file for this lot** (opened before 2026-10-29, or the file is from
      another lot): `adopt_position` refuses with exit 5 and names the fix:
      `--exit-state best_price=<price>`, the best bar price since the entry
      fill (highest for a long, lowest for a short; the `bar` events in
      `session.jsonl` while `position` is non-zero).
    - **Flattening is no way out on the shared account:** `flatten` closes the
      account's net, which can be 0 while fullday holds (10-29: day −1, fullday
      +1).
    - **Day and night are unaffected:** their percent stops resume as before.
      Night's take-profit trail (since 2026-11-16) is the exception: like the
      lock, it resumes a held lot only with its best price, from
      `outputs/exit_state_night.json` or `--exit-state best_price=<price>`.
17. **A weekday market holiday can halt a running deployment.**
    `SessionPolicy.holidays` is empty, so a holiday's session reads as open.
    Once a deployment has seen ticks, 900 s of holiday silence halts it with
    `no market data`.
    - **Flat:** stop it before the holiday and restart after.
    - **Fullday holding:** see caution 16.
18. **Fullday's warm-up at stride 10.** The default fetch is 10 calendar days
    (500 boundaries); priming replays up to 900. `outputs/` already holds
    fullday's bar cache back to 09-15, which covers it. If fullday ever stops
    with `emitter priming incomplete`, re-run it with `--warmup-days 15`.
19. **Hybrid's new strategy has never run live.** Everything it depends on is tested offline, not on a session.
    - **Credential:** `config/secrets.toml` has its `[hybrid]` section.
    - **Warm-up:** 15 000 full-day bars (about 13 trading days) before the first forecast. If the fetch
      cannot reach that far, copy `outputs/bars_cache_day_night.csv` to `bars_cache_hybrid.csv`
      or pass a larger `--warmup-days`. Each half's trend filter must also prime (3 samples).
    - **Daily closes:** refresh the file before a restart (its section above).
    - **Overlap with night:** both trade night bars with a similar ridge, so they can hold the same side at once.
20. **Fullday needs the `timestral` package**, which is not on PyPI. It is
    installed in the host's `.venv` since 2026-11-19 from GitHub at the VM's
    commit: `uv pip install "timestral @
    git+https://github.com/mistralai/timestral.git@a534bdbd244d64f3d9d743f46c7bf6fc330ed4ff"`
    (`../../UV_SETUP.md` Step 3b). A rebuilt venv loses it; without it fullday
    fails at its first forecast. The forecast-cache key does not include its
    version, so keep the host and the VM on that one commit. `live/cli.py`'s
    VRAM check looks for Toto2 only, so fullday starts without it; the 209M
    model is small.
21. **Fullday's fills are the optimistic end.** A passive entry fills in the
    backtest when a later print strictly crosses the limit. On the venue it
    waits in the queue and may not fill on a 1-tick cross. The loop's 2-tick
    run (iter15) kept 79 % of the Calmar. The edge is also a first-minute
    effect: a forecast that arrives late in live loses part of it.
22. **Fullday trades short holds.** Every position lasts 5 bars; caution 6
    (positions are long-lived) no longer applies to fullday. Opens are night
    only, so day-session fullday is flat except for the 5-bar tail of a night
    trade.

## How to run

Run everything from the repo root (`night/`), in **five separate terminals**.
Each process runs until Ctrl-C or a safety halt, and idles outside its own
session, so all of them can start together before the 08:45 open — night simply
waits for 15:00.

**0. The account must be flat.** `--fresh-start` and the owner both refuse
otherwise.

```powershell
uv run --no-sync python -m forecast_eval.live.flatten --dry-run   # read-only
uv run --no-sync python -m forecast_eval.live.flatten             # only if not flat, in session hours
```

**0b. Into a fresh `outputs/`, seed the day and night bar caches first.** Skip
this when `outputs/` already holds `bars_cache_day.csv` / `bars_cache_night.csv`
from an earlier run — every start-up merges the cache with the broker's bars and
rewrites it. There is no seeder for fullday (`day_night`); its 13-day window
fits in what the broker serves. Hybrid trades the same sessions, so a first
hybrid start can take fullday's history by copying
`outputs/bars_cache_day_night.csv` to `outputs/bars_cache_hybrid.csv`.

```powershell
uv run --no-sync python -m forecast_eval.live.seed_cache --data "\\DESKTOP-SQUIRRE\dataset\RPT\TXF_RPT_minute_day.csv"   --out outputs/bars_cache_day.csv   --session day
uv run --no-sync python -m forecast_eval.live.seed_cache --data "\\DESKTOP-SQUIRRE\dataset\RPT\TXF_RPT_minute_night.csv" --out outputs/bars_cache_night.csv --session night
```

**1. The owner — start it FIRST.** It is the only process that places orders; a
client whose owner has never spoken halts.

```powershell
uv run --no-sync python -m forecast_eval.live.owner_cli --out outputs --i-understand-this-places-orders
```

**2–5. The four deployments**, each sending its orders through the owner:

```powershell
uv run --no-sync python -m forecast_eval.live.cli --strategy day     --broker client --fresh-start --i-understand-this-places-orders
uv run --no-sync python -m forecast_eval.live.cli --strategy night   --broker client --fresh-start --i-understand-this-places-orders
uv run --no-sync python -m forecast_eval.live.cli --strategy fullday --broker client --fresh-start --i-understand-this-places-orders
uv run --no-sync python -m forecast_eval.live.cli --strategy hybrid  --broker client --fresh-start --i-understand-this-places-orders
```

Each writes to `outputs/live_<slug>_<timestamp>/` (slugs `day`, `night`,
`day_night`, `hybrid`), and its fill ledger `fills_<slug>.csv` to `outputs/` — the folder
the owner's `--out` names. Every console prints the account's `person_id` (a
national ID); read before pasting output anywhere.

## How to stop

Ctrl-C each deployment, then the owner last. Then one of:

- **Flatten** — run `live/flatten.py` (in session hours). The next run starts
  again with `--fresh-start`.
- **Keep the positions** — leave them open and restart later with `--resume` in
  place of `--fresh-start`. This needs `outputs/` intact: the fill ledgers, soak
  epochs and per-deployment state files live there, and the owner reconciles the
  account against the ledgers' sum at start-up.

**Across a contract expiry** (October settles 10-21; the deployments roll on
10-20): the bar cache is written only at start-up, and an expired month can no
longer be fetched. Restart each deployment (`--resume` if it holds a position)
shortly before the expiry, so the cache takes the old month's bars while the
broker still serves them.
