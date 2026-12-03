"""HYBRID's strategy wiring — the drawdown search's old-weights pick with a day stop (2026-12-03).

**The DAY half trades the DAY session and the NIGHT half the NIGHT session**, and
a lot may carry across a session change (``forced_close`` False), as in
``fullday``. Each half's knobs are prefixed ``day_`` / ``night_``.

**Forecasts: one price ridge per half, on its own session's bars** (CPU, no model).
Day: target 300 day bars, ``ridge_day_h300.json``, fitted to 2024-03-22. Night:
target 1140 night bars, ``ridge_h1140_front.json``, fitted to 2024-01-18. Stride 15
is shared; horizons are per half (``horizon_bars`` None), so a run passes no
``--forecast-cache``. Each half's emitter sees only its own forecasts.

**Opens are gated, closes never are.** Both halves: no new short in Bullish/Warning
and no new long in Bearish/Distribution (Dukas phases of the day close; SMA 75/200 for
day, 75/150 for night, and night opens no long in Warning either). Night: no new
long while the last day close is below its 10-day SMA. Both: no opens for 40 days
after the closed trades' percent equity falls 15 % from its peak (``gates.py``).

**Exits go by the bar's session** (``RoutedExitRule``): day bars check a 2 % stop;
night bars a 4 % stop and a trail that arms at +7 % and gives back 4 %, tapering to
3.2 % over the next 10 % of gain, over the best NIGHT price.

**Where it comes from.** Plans ``autoresearch_trading_plan_hybrid_{ridge,sltp,dd,ddsltp}.md``;
row ``hybrid_ddsltp_d2_none__n4_tr7`` on branch ``autoresearch_hybrid_ddsltp_1203``
(``bc9301f``). Placed here by user decision, although its Train drawdown beat the
baseline's on 9 of 15 schedules and the rule asked for 10. It replaced the Toto2
hybrid (``hybrid_split_iter22`` and its later stops, trail and night opens).

**Live notes.** The gates' daily closes extend themselves from the run's bars
(``phase.DailyCloses``); a start after more than about 13 trading days of downtime
refuses until the file is refreshed. A restart into a held lot needs the night
trail's ``best_price`` (``exit_state_hybrid.json`` or ``--exit-state``). **The loss
pause is in memory only**: a restart forgets the running loss and any pause (user
decision 2026-12-03).

**The twelve CLI knobs.** ``real_data.py`` resolves twelve unprefixed knobs for
every package. Four mean the same here as anywhere: ``stride_bars``,
``horizon_bars`` (None: each half keeps its own), ``max_position`` (one position,
both traders) and ``forced_close``. ``context_length`` is the history window the
run loop materialises, so it must equal the larger half's context. The other seven
have no single meaning in a two-half package and must stay None; ``make_strategy``
refuses a value, so a typed ``--buy-threshold`` fails instead of being ignored.

Registered for live as ``PINNED_HYBRID`` (``live/config.py``), file slug ``hybrid``;
live builds from this same ``make_strategy``.
"""
from typing import Any, Dict, Optional

from ...exits.any_of import any_of
from ...exits.base import ExitRule
from ...exits.pct_stop import EntryPercentStop
from ...exits.profit_trail import profit_trail_from_knobs
from .day_half.emitter import ThresholdEmitter as DayThresholdEmitter
from .day_half.forecaster import make_forecaster as make_day_forecaster
from .day_half.trader import Trader as DayTrader
from .forecaster import make_forecaster
from .night_half.emitter import ThresholdEmitter as NightThresholdEmitter
from .night_half.forecaster import make_forecaster as make_night_forecaster
from .gates import GatedRoutedTrader, HalfGate, LossPause
from .night_half.phase import DailyCloses, PhaseClock
from .night_half.trader import Trader as NightTrader
from .opener import OpenerBook, OpenerRoutedExit, OpenerRoutedTrader
from .router import RoutedEmitter, RoutedExitRule, RoutedTrader
from .target import EntryPercentTarget

# Tech: this package's default knobs — the twelve `real_data.py` resolves, then
#       each half's own, prefixed.
# Why:  the CLI requires the twelve (LIVE_STRATEGY_ROUTING_PLAN D6) and resolves
#       the prefixed ones from here the same way, so every knob that ran reaches
#       the banner and `params.json`. Knob changes are edits here, not `--param`,
#       so the committed package is what a results row scored.
PARAMS: Dict[str, Any] = {
    # shared
    "context_length": 15000,        # = day_context_length, the wider half
    "horizon_bars": None,           # per half: night 1140 (night bars), day 300 (day bars)
    "stride_bars": 15,              # live night's
    "max_position": 1,
    "forced_close": False,
    # take-profit trail over the whole POSITION (every print, both sessions);
    # off here. The halves' trails below are per session.
    "tp_arm_pct": None,
    "tp_giveback_frac": None,
    "tp_trail_pct": None,
    # position-wide SL/TP (autoresearch_trading_plan_hybrid_sltp.md, user decision
    # 3: one SL/TP on every bar, day and night, whichever half opened the lot):
    # the trail's taper (as exits/profit_trail.py), a percent stop from entry and
    # a fixed profit target (target.EntryPercentTarget). All off here; each is
    # refused together with a per-half rule of the same kind.
    "tp_trail_min_pct": None,
    "tp_trail_span": None,
    "stop_pct": None,
    "tp_target_pct": None,
    # which half's SL/TP guards a lot (autoresearch_trading_plan_hybrid_grid.md,
    # user decision 1): "session" = the bar's session's half (router.RoutedExitRule,
    # as before); "opener" = the half that opened the lot, on every bar
    # (opener.OpenerRoutedExit).
    "exit_route": "session",
    # which forecasts each half's emitter sees (router.RoutedEmitter): 'own' =
    # only its own session's, because each half forecasts from its own session's
    # bars (plan decision 3).
    "day_emitter_feed": "own",
    "night_emitter_feed": "own",
    # unprefixed CLI knobs with no meaning here — must stay None
    "checkpoint": None,
    "buy_threshold": None,
    "sell_threshold": None,
    "min_prob": None,
    "full_confidence_prob": None,
    "aggression_ticks": None,
    "max_aggression_ticks": None,
    # DAY half: a day-bar ridge (plan decisions 6 and 7)
    "day_forecaster": "ridge",
    "day_checkpoint": "ridge_day_h300.json",   # the weights file in day_half/
    # Tech: 15 000 full-day bars of history.
    # Why:  the most any DAY bar of the front-only full-day tape needs to hold
    #       the ridge's 3 421 DAY bars is 14 308 (2025-04-09 08:45, after a long
    #       holiday); 15 000 leaves a margin. It is also the loop's warmup floor.
    "day_context_length": 15000,
    # hybrid_dd (2026-12-03): 0.0001 -> 0.0002, stage 0 of the old-weights track.
    "day_buy_threshold": 0.0002,
    "day_sell_threshold": -0.0002,
    "day_min_prob": 0.6,            # inert: the ridge's payload has no prob_up
    "day_full_confidence_prob": 0.9,
    "day_aggression_ticks": 0,
    "day_max_aggression_ticks": None,
    # Tech: 2 % from entry, checked on day bars whichever half opened the lot.
    # Why:  the day half had no exit of its own. Train drawdown is about level
    #       (-19.0 vs -19.3 %, open losses included); after Train it is -18.1 vs
    #       -26.0 % (autoresearch_trading_plan_hybrid_ddsltp.md).
    "day_stop_pct": 0.02,
    "day_tp_arm_pct": None,
    "day_tp_giveback_frac": None,
    "day_tp_trail_pct": None,
    "day_tp_trail_min_pct": None,
    "day_tp_trail_span": None,
    "day_tp_target_pct": None,      # a fixed take-profit target for this half (target.py)
    # NIGHT half: the night-bar ridge, live night's fit redone on the front tape
    "night_forecaster": "ridge",
    "night_checkpoint": "ridge_h1140_front.json",    # the weights file in night_half/
    # Tech: 6 000 full-day bars. Why: the most any NIGHT bar needs to hold the
    #       ridge's 3 421 NIGHT bars is 5 221 (2018-07-11 15:00).
    "night_context_length": 6000,
    "night_buy_threshold": 0.0006,
    "night_sell_threshold": -0.0006,
    "night_min_prob": 0.6,          # inert, as in live night
    "night_full_confidence_prob": 0.9,
    "night_aggression_ticks": 0,
    "night_max_aggression_ticks": None,
    "night_stop_pct": 0.04,         # checked on night bars (hybrid_ddsltp)
    "night_tp_arm_pct": 0.07,
    "night_tp_giveback_frac": None,
    "night_tp_trail_pct": 0.04,
    "night_tp_trail_min_pct": 0.032,
    "night_tp_trail_span": 0.10,
    "night_tp_target_pct": None,    # a fixed take-profit target for this half (target.py)
    # market-phase gates on each half's OPENS (Dukas's six phases from a fast/slow
    # moving average of the day close; hybrid_dd stages A and B): no new SHORT in a
    # block_short phase, no new LONG in a block_long one.
    "night_phase_source": "day",
    "night_phase_fast": 75,
    "night_phase_slow": 150,
    "night_phase_ma": "sma",
    "night_phase_block_short": "bullish,warning",
    "night_phase_block_long": "warning,bearish,distribution",
    "day_phase_source": "day",
    "day_phase_fast": 75,
    "day_phase_slow": 200,
    "day_phase_ma": "sma",
    "day_phase_block_short": "bullish,warning",
    "day_phase_block_long": "bearish,distribution",
    # a half's new LONGs are blocked while the last day close is below its N-day SMA
    "day_fast_sma": None,
    "night_fast_sma": 10,
    # no opens for pause_days after the closed trades' percent equity falls
    # pause_dd_pct from its peak; in memory only (module docstring)
    "pause_dd_pct": 0.15,
    "pause_days": 40,
}

# Tech: the unprefixed knobs that must be None.
# Why:  see the module docstring — each half has its own, so a value here could
#       only be a mistake (a typed CLI flag, a copied PARAMS line).
INERT = ("checkpoint", "buy_threshold", "sell_threshold", "min_prob",
         "full_confidence_prob", "aggression_ticks", "max_aggression_ticks")


def _half_exit(p: Dict[str, Any], half: str) -> Optional[ExitRule]:
    # Tech: one half's exit rule — its percent stop and its take-profit trail or
    #       fixed target, composed through any_of; None when none is set.
    # Why:  the same construction live night's make_strategy uses, so the night
    #       half's rule is live night's rule. Routed by session, it sees only its
    #       own session's prints, as live night does.
    # Tech: refuse a half's target beside the same half's trail.
    # Why:  one take-profit form per half, so a grid row says which one fired.
    if p[f"{half}_tp_target_pct"] is not None and p[f"{half}_tp_arm_pct"] is not None:
        raise ValueError(f"set {half}_tp_target_pct or the {half}_tp_* trail, not both")
    return any_of([
        EntryPercentStop(stop_pct=p[f"{half}_stop_pct"])
        if p[f"{half}_stop_pct"] is not None else None,
        profit_trail_from_knobs(p[f"{half}_tp_arm_pct"], p[f"{half}_tp_trail_pct"],
                                p[f"{half}_tp_giveback_frac"],
                                trail_min_pct=p[f"{half}_tp_trail_min_pct"],
                                trail_span_pct=p[f"{half}_tp_trail_span"]),
        EntryPercentTarget(p[f"{half}_tp_target_pct"])
        if p[f"{half}_tp_target_pct"] is not None else None,
    ])


def make_strategy(
    *,
    warmup_bars: int,
    tick_size: float = 1.0,
    **overrides: Any,
) -> Dict[str, Any]:
    """Build both halves and the routers that put them behind one strategy.

    ``warmup_bars`` and ``tick_size`` come from the *run*. Everything else
    defaults from ``PARAMS`` and may be overridden by an explicit CLI flag.

    Returns a dict with keys ``forecaster``, ``emitter``, ``make_trader``,
    ``exit_rule``, ``forced_close``, ``params``.
    """
    # Tech: resolve the knobs and refuse unknown ones, set inert ones, and a
    #       history window that does not cover both halves' contexts.
    # Why:  each would run something other than what the command line or PARAMS
    #       says. A window shorter than a half's context would silently feed that
    #       half a truncated history in the sequential path.
    unknown = set(overrides) - set(PARAMS)
    if unknown:
        raise ValueError(
            f"unknown strategy override(s) {sorted(unknown)}; "
            f"this package declares {sorted(PARAMS)}"
        )
    p = {**PARAMS, **overrides}
    set_inert = [k for k in INERT if p[k] is not None]
    if set_inert:
        raise ValueError(
            f"hybrid has no single {set_inert}; set the day_/night_ knobs instead"
        )
    widest = max(p["day_context_length"], p["night_context_length"])
    if p["context_length"] != widest:
        raise ValueError(
            f"context_length {p['context_length']} must equal the larger half's "
            f"context ({widest})"
        )

    # Tech: build each half's forecaster from its own construction site, then
    #       the router over the two.
    # Why:  the halves' files are what each iteration edits; the router decides
    #       whether the two can share one instance (forecaster.py).
    halves_fc = {
        half: build(
            warmup_bars=warmup_bars,
            stride_bars=p["stride_bars"],
            horizon_bars=p["horizon_bars"],
            context_length=p[f"{half}_context_length"],
            checkpoint=p[f"{half}_checkpoint"],
            forecaster=p[f"{half}_forecaster"],
        )
        for half, build in (("day", make_day_forecaster), ("night", make_night_forecaster))
    }
    # Tech: one DailyCloses shared by every gate and fed by the forecaster router,
    #       built only when a gate reads the day close.
    # Why:  live has to learn each day's close after the committed file ends, and
    #       the gates must all see the same closes.
    uses_day = ("day" in (p["day_phase_source"], p["night_phase_source"])
                or p["day_fast_sma"] is not None or p["night_fast_sma"] is not None)
    closes = DailyCloses("day") if uses_day else None

    def clock(half: str) -> Optional[PhaseClock]:
        source = p[f"{half}_phase_source"]
        if source == "off":
            return None
        return PhaseClock(source, p[f"{half}_phase_fast"], p[f"{half}_phase_slow"],
                          p[f"{half}_phase_ma"], closes=closes if source == "day" else None)

    forecaster = make_forecaster(
        day=halves_fc["day"], night=halves_fc["night"], warmup_bars=warmup_bars,
        stride_bars=p["stride_bars"], horizon_bars=p["horizon_bars"], daily_closes=closes,
    )
    # Tech: build the night half's PhaseClock when night_phase_source is
    #       "day"/"night", and split the comma lists of blocked phases; "off" with
    #       a non-empty list fails. Same construction as night iter22's wiring.
    # Why:  a blocked-phase list with no clock would silently do nothing.
    split = lambda s: tuple(x.strip() for x in str(s).split(",") if x.strip())
    block_short = split(p["night_phase_block_short"])
    block_long = split(p["night_phase_block_long"])
    if p["night_phase_source"] == "off" and (block_short or block_long):
        raise ValueError("night_phase_block_short/long are set but night_phase_source is 'off'")
    phase_clock = clock("night")
    # Tech: the drawdown search's gates: the DAY half's own phase lists and
    #       clock, checked as the night half's are, and each half's fast SMA; a
    #       half with nothing set has no gate.
    # Why:  the night phase gate stays in its emitter, so recorded rows keep
    #       their path; these sit in the router (gates.GatedRoutedTrader).
    day_short, day_long = split(p["day_phase_block_short"]), split(p["day_phase_block_long"])
    if p["day_phase_source"] == "off" and (day_short or day_long):
        raise ValueError("day_phase_block_short/long are set but day_phase_source is 'off'")
    day_clock = clock("day")
    gates = {
        "DAY": (HalfGate(day_clock, day_short, day_long, p["day_fast_sma"], closes)
                if day_clock is not None or p["day_fast_sma"] is not None else None),
        "NIGHT": (HalfGate(fast_sma=p["night_fast_sma"], closes=closes)
                  if p["night_fast_sma"] is not None else None),
    }
    if (p["pause_dd_pct"] is None) != (p["pause_days"] is None):
        raise ValueError("pause_dd_pct and pause_days are set together or not at all")
    gated = any(g is not None for g in gates.values()) or p["pause_dd_pct"] is not None
    night_emitter = NightThresholdEmitter(
        buy_threshold=p["night_buy_threshold"],
        sell_threshold=p["night_sell_threshold"],
        min_prob=p["night_min_prob"],
        full_confidence_prob=p["night_full_confidence_prob"],
        phase_clock=phase_clock,
        phase_block_short=block_short,
        phase_block_long=block_long,
    )
    emitter = RoutedEmitter(
        day=DayThresholdEmitter(
            buy_threshold=p["day_buy_threshold"],
            sell_threshold=p["day_sell_threshold"],
            min_prob=p["day_min_prob"],
            full_confidence_prob=p["day_full_confidence_prob"],
        ),
        night=night_emitter,
        day_feed=p["day_emitter_feed"],
        night_feed=p["night_emitter_feed"],
    )

    # Tech: with exit_route "opener", one OpenerBook shared by the trader (which
    #       writes the opener) and the exit rule (which reads it); the book is
    #       reset whenever a trader is built.
    # Why:  the engine gives an exit rule only a PositionState; a fresh trader
    #       means a fresh run, so a stale opener must not leak into it.
    if p["exit_route"] not in ("session", "opener"):
        raise ValueError(f"exit_route {p['exit_route']!r} is not 'session' or 'opener'")
    book = OpenerBook() if p["exit_route"] == "opener" else None
    # Tech: the gated trader always needs a book; with exit_route "session" it
    #       gets one nobody reads.
    # Why:  one gated class instead of one per exit route.
    trader_book = book if book is not None else (OpenerBook() if gated else None)

    # Tech: a factory over Execution that builds both traders on that one
    #       Execution and routes between them.
    # Why:  `run_backtest` owns Execution; one Execution means one resting order,
    #       which is what a single account has.
    def make_trader(execution: Any) -> RoutedTrader:
        if trader_book is not None:
            trader_book.reset()
        # Tech: a fresh LossPause per trader.
        # Why:  it is stateful; a second run must not start inside the first's pause.
        if gated:
            cls = lambda day, night: GatedRoutedTrader(
                day, night, book=trader_book, gates=gates,
                pause=(LossPause(p["pause_dd_pct"], p["pause_days"])
                       if p["pause_dd_pct"] is not None else None))
        elif book is not None:
            cls = lambda day, night: OpenerRoutedTrader(day, night, book=book)
        else:
            cls = RoutedTrader
        return cls(
            day=DayTrader(
                execution=execution,
                tick_size=tick_size,
                aggression_ticks=p["day_aggression_ticks"],
                max_position=p["max_position"],
                max_aggression_ticks=p["day_max_aggression_ticks"],
            ),
            night=NightTrader(
                execution=execution,
                tick_size=tick_size,
                aggression_ticks=p["night_aggression_ticks"],
                max_position=p["max_position"],
                max_aggression_ticks=p["night_max_aggression_ticks"],
                # Tech: the night emitter's open gate, only when a phase clock is set.
                # Why:  night iter22 hands its trader the same gate; with no clock
                #       the trader is built exactly as before.
                open_gate=night_emitter.open_allowed if phase_clock is not None else None,
            ),
        )

    # Tech: route the halves' own exit rules by session, then compose the
    #       position-level trail beside them when its knobs are set.
    # Why:  None keeps `run_backtest` skipping the exit step when nothing is set.
    day_rule, night_rule = _half_exit(p, "day"), _half_exit(p, "night")
    routed = None
    if day_rule is not None or night_rule is not None:
        routed = (RoutedExitRule(day_rule, night_rule) if book is None
                  else OpenerRoutedExit(day_rule, night_rule, book))
    trail = profit_trail_from_knobs(p["tp_arm_pct"], p["tp_trail_pct"],
                                    p["tp_giveback_frac"],
                                    trail_min_pct=p["tp_trail_min_pct"],
                                    trail_span_pct=p["tp_trail_span"])
    # Tech: refuse the position-level trail beside either half's trail.
    # Why:  two trails over one position would race under two widths, and a
    #       row would not say which fired (as with SessionTrail before).
    if trail is not None and any(p[f"{h}_tp_arm_pct"] is not None for h in ("day", "night")):
        raise ValueError("set the tp_* trail or the day_tp_*/night_tp_* trails, not both")
    # Tech: the position-wide stop and fixed target, on every print; each is
    #       refused beside a per-half stop, and the target beside any trail.
    # Why:  the SL/TP plan's decision 3 is ONE SL/TP over the whole position; a
    #       per-half rule of the same kind left on would be a second, session-bound
    #       one, and the row would not say which fired.
    stop = EntryPercentStop(stop_pct=p["stop_pct"]) if p["stop_pct"] is not None else None
    if stop is not None and any(p[f"{h}_stop_pct"] is not None for h in ("day", "night")):
        raise ValueError("set stop_pct or day_/night_stop_pct, not both")
    target = EntryPercentTarget(p["tp_target_pct"]) if p["tp_target_pct"] is not None else None
    if target is not None and (trail is not None or any(p[f"{h}_tp_arm_pct"] is not None for h in ("day", "night"))):
        raise ValueError("set tp_target_pct or a trail (tp_* / day_tp_* / night_tp_*), not both")
    if target is not None and any(p[f"{h}_tp_target_pct"] is not None for h in ("day", "night")):
        raise ValueError("set tp_target_pct or day_/night_tp_target_pct, not both")
    exit_rule = any_of([routed, stop, trail, target])

    return {
        "forecaster": forecaster,
        "emitter": emitter,
        "make_trader": make_trader,
        "exit_rule": exit_rule,
        "forced_close": p["forced_close"],
        "params": p,
    }
