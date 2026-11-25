"""HYBRID's strategy wiring — UNTUNED; Timestral-209M, both halves at the reset bands.

**The DAY half trades the DAY session and the NIGHT half the NIGHT session**, and
a lot may carry across a session change (``forced_close`` False), as in
``fullday``. Each half's knobs are prefixed ``day_`` / ``night_``.

**These values were not chosen for the hybrid.** The emitters and traders are
``main``'s reset day and night packages (DAYNIGHT_TOTO2_RESET_PLAN, ``20767bb``):
day ±0.001 / ``min_prob`` 0.65, night ±0.00045 / 0.5, two-sided, no exit rule.

**Timestral rebuild (2026-11-25, user decision).** Both halves forecast with
Timestral-209M (``hybrid/timestral.py``, copied from live fullday's adapter on
``simtrade_0929``) at context 2048, horizon 5 and stride 5 — live fullday
iter14's frame. Until then both were Toto2-1B at context 3008 with horizon and
stride 30; ``day_forecaster`` / ``night_forecaster`` = ``toto2`` with the old
checkpoint and context still builds that. There is no ``results_hybrid.tsv``
row yet; ``iter01`` of ``autoresearch_trading_plan_hybrid_split07.md`` — this
package unedited, on branch ``autoresearch_split_0.7_hybrid`` — sets the first
best.

**The twelve CLI knobs.** ``real_data.py`` resolves twelve unprefixed knobs for
every package. Four mean the same here as anywhere: ``stride_bars`` and
``horizon_bars`` (shared by both halves — see ``forecaster.py``; since
2026-11-26 ``horizon_bars`` None lets each half keep its own),
``max_position`` (one position, both traders) and ``forced_close``.
``context_length`` is the history window the run loop materialises, so it must
equal the larger half's context. The other seven have no single meaning in a
two-half package and must stay None; ``make_strategy`` refuses a value, so a
typed ``--buy-threshold`` fails instead of being ignored.

Registered for live as ``PINNED_HYBRID`` (``live/config.py``, 2026-10-27), with
its own file slug ``hybrid``; live builds from this same ``make_strategy``.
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
from .night_half.trader import Trader as NightTrader
from .router import RoutedEmitter, RoutedExitRule, RoutedTrader, SessionTrail

# Tech: this package's default knobs — the twelve `real_data.py` resolves, then
#       each half's own, prefixed.
# Why:  the CLI requires the twelve (LIVE_STRATEGY_ROUTING_PLAN D6) and resolves
#       the prefixed ones from here the same way, so every knob that ran reaches
#       the banner and `params.json`. Knob changes are edits here, not `--param`,
#       so the committed package is what a results row scored.
PARAMS: Dict[str, Any] = {
    # shared
    "context_length": 2048,         # history window: max of the halves' contexts
    "horizon_bars": 5,              # None: each half keeps its own (no --forecast-cache)
    "stride_bars": 5,
    "max_position": 1,
    "forced_close": False,
    # take-profit trail (exits/profit_trail.py) — one rule for the POSITION,
    # not one per half: the lot carries across sessions, so the trail must see
    # every print of it (a per-half trail would track only its own session's
    # best price). Same meaning as in the single-session packages; all None
    # is off: no rule is built.
    "tp_arm_pct": None,
    "tp_giveback_frac": None,
    "tp_trail_pct": None,
    # per-session take-profit trail (router.SessionTrail, autoresearch_hybrid_tptrail_1111):
    # the same three knobs per session, over the same one best price since entry —
    # only the arm and give-back that a print is tested against follow its session.
    # A session left all None never fires the trail. Exclusive with the tp_* trail
    # above; all None is off.
    "day_tp_arm_pct": None,
    "day_tp_giveback_frac": None,
    "day_tp_trail_pct": None,
    "night_tp_arm_pct": None,
    "night_tp_giveback_frac": None,
    "night_tp_trail_pct": None,
    # which forecasts each half's emitter sees (router.RoutedEmitter, 2026-11-26):
    # 'all' = every forecast, so its trend filter follows the continuous stream;
    # 'own' = only its own session's, for halves that forecast from different
    # series (autoresearch_trading_plan_hybrid_ridge.md decision 3).
    "day_emitter_feed": "all",
    "night_emitter_feed": "all",
    # unprefixed CLI knobs with no meaning here — must stay None
    "checkpoint": None,
    "buy_threshold": None,
    "sell_threshold": None,
    "min_prob": None,
    "full_confidence_prob": None,
    "aggression_ticks": None,
    "max_aggression_ticks": None,
    # DAY half (main:strategy/day at the reset; Timestral since 2026-11-25)
    "day_forecaster": "timestral",  # 'timestral' (hybrid/timestral.py) or 'toto2'
    "day_checkpoint": "mistralai/Timestral-209M",
    "day_context_length": 2048,
    "day_buy_threshold": 0.001,
    "day_sell_threshold": -0.001,
    "day_min_prob": 0.65,
    "day_full_confidence_prob": 0.9,
    "day_aggression_ticks": 0,
    "day_max_aggression_ticks": None,
    "day_stop_pct": None,
    # NIGHT half (main:strategy/night at the reset; Timestral since 2026-11-25)
    "night_forecaster": "timestral",  # 'timestral' (hybrid/timestral.py) or 'toto2'
    "night_checkpoint": "mistralai/Timestral-209M",
    "night_context_length": 2048,
    "night_buy_threshold": 0.00045,
    "night_sell_threshold": -0.00045,
    "night_min_prob": 0.5,
    "night_full_confidence_prob": 0.9,
    "night_aggression_ticks": 0,
    "night_max_aggression_ticks": None,
    "night_stop_pct": None,
}

# Tech: the unprefixed knobs that must be None.
# Why:  see the module docstring — each half has its own, so a value here could
#       only be a mistake (a typed CLI flag, a copied PARAMS line).
INERT = ("checkpoint", "buy_threshold", "sell_threshold", "min_prob",
         "full_confidence_prob", "aggression_ticks", "max_aggression_ticks")


def _stop(stop_pct: Optional[float]) -> Optional[ExitRule]:
    return EntryPercentStop(stop_pct=stop_pct) if stop_pct is not None else None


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
    forecaster = make_forecaster(
        day=halves_fc["day"], night=halves_fc["night"], warmup_bars=warmup_bars,
        stride_bars=p["stride_bars"], horizon_bars=p["horizon_bars"],
    )
    emitter = RoutedEmitter(
        day=DayThresholdEmitter(
            buy_threshold=p["day_buy_threshold"],
            sell_threshold=p["day_sell_threshold"],
            min_prob=p["day_min_prob"],
            full_confidence_prob=p["day_full_confidence_prob"],
        ),
        night=NightThresholdEmitter(
            buy_threshold=p["night_buy_threshold"],
            sell_threshold=p["night_sell_threshold"],
            min_prob=p["night_min_prob"],
            full_confidence_prob=p["night_full_confidence_prob"],
        ),
        day_feed=p["day_emitter_feed"],
        night_feed=p["night_emitter_feed"],
    )

    # Tech: a factory over Execution that builds both traders on that one
    #       Execution and routes between them.
    # Why:  `run_backtest` owns Execution; one Execution means one resting order,
    #       which is what a single account has.
    def make_trader(execution: Any) -> RoutedTrader:
        return RoutedTrader(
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
            ),
        )

    # Tech: route per-half stops when either half has one; then compose the
    #       position-level take-profit trail beside them when its knobs are set.
    # Why:  None keeps `run_backtest` skipping the exit step entirely, as every
    #       reset package does, so the unedited hybrid matches them tick for tick.
    #       The trail sits outside the router so it sees both sessions' prints;
    #       composed through AnyOf, a live resume restores its best price (the
    #       router itself has no restorable state).
    day_stop, night_stop = _stop(p["day_stop_pct"]), _stop(p["night_stop_pct"])
    routed = (RoutedExitRule(day_stop, night_stop)
              if day_stop is not None or night_stop is not None else None)
    trail = profit_trail_from_knobs(p["tp_arm_pct"], p["tp_trail_pct"],
                                    p["tp_giveback_frac"])

    # Tech: the per-session trail — one ProfitTrail per session from its
    #       prefixed knobs, fed every print by SessionTrail; refused beside the
    #       position-level trail.
    # Why:  two trails over one position would race on the same best price
    #       under two widths, and a cell's label would not say which fired.
    per_session = {
        half: profit_trail_from_knobs(p[f"{half}_tp_arm_pct"],
                                      p[f"{half}_tp_trail_pct"],
                                      p[f"{half}_tp_giveback_frac"])
        for half in ("day", "night")
    }
    if any(r is not None for r in per_session.values()):
        if trail is not None:
            raise ValueError("set the tp_* trail or the day_tp_*/night_tp_* "
                             "trails, not both")
        trail = SessionTrail(per_session["day"], per_session["night"])
    exit_rule = any_of([routed, trail])

    return {
        "forecaster": forecaster,
        "emitter": emitter,
        "make_trader": make_trader,
        "exit_rule": exit_rule,
        "forced_close": p["forced_close"],
        "params": p,
    }
