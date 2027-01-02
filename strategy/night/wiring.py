"""NIGHT's strategy wiring — the ``PINNED`` configuration.

**Timestral iter28 + hold28_cool28 + trail 7 %/3 % + stop 5 % since 2027-01-02
(user decision).** It replaced the price ridge (2026-11-09 .. 2027-01-02),
dropped without a backup by the user. Sources:

- forecaster, emitter and band: ``night_split_iter28`` (``39bf39c``, branch
  ``autoresearch_split_0.7_night_timestral_1230``): Timestral-209M, context
  4096, horizon 120, stride 30, band ±0.00018. ``forecaster.py`` and
  ``emitter.py`` are that commit's files unchanged.
- trader gates, trail and stop: the iter28 drawdown study (branch
  ``autoresearch_night_iter28_dd_1231``, ``outputs/night_iter28_dd_1231/
  SUMMARY.md`` rounds 1, 10 and 11), 15 stride schedules, front-only night
  tape, Train to 2024-02-28 01:30. ``min_hold_signals`` 28 and
  ``loss_cooldown_signals`` 28 (hold28_cool28), a trail arming at +7 % with
  a 3 % trail (Train-neutral, Test DD % better on 13/15), and a 5 % stop
  (Train-neutral, best of 1-10 % on Test). The Test period was seen while
  choosing the trail and the stop, so it does not confirm them.

The knobs live here and nowhere else: since LIVE_STRATEGY_ROUTING_PLAN D2 a
live run builds from ``make_strategy`` below, so an edit to this package is a
live change.
"""
from typing import Any, Dict

from ...exits.any_of import any_of
from ...exits.pct_stop import EntryPercentStop
from ...exits.profit_trail import profit_trail_from_knobs
from .emitter import ThresholdEmitter
from .forecaster import make_forecaster
from .trader import Trader

# Tech: this session's default knobs — the values `real_data.py`'s `--strategy`
#       resolves against, keyed by the CLI destination name.
# Why:  STRATEGY_SPLIT_PLAN §1/D4: `--strategy night` must reproduce the
#       recorded run exactly, so any deviation is a bug rather than a strategy
#       change. An explicit CLI flag still beats these; the run banner prints
#       which knob came from where.
PARAMS: Dict[str, Any] = {
    # forecaster: Timestral-209M (forecaster.py), night_split_iter28
    "checkpoint": "mistralai/Timestral-209M",
    "context_length": 4096,
    "horizon_bars": 120,
    "stride_bars": 30,
    # emitter
    "buy_threshold": 0.00018,
    "sell_threshold": -0.00018,
    "min_prob": 0.5,
    "full_confidence_prob": 0.9,
    # emitter filters (class defaults 3.0 / 3 / True / True), package-declared,
    # reachable through ``--param``.
    "min_trend_ticks": 3.0,
    "short_window": 3,
    "trend_filter": True,
    "path_momentum": True,
    # trader
    "aggression_ticks": 0,
    "max_aggression_ticks": None,
    "max_position": 1,
    "forced_close": False,
    # trader gates (trader.py), in forecasts: a signal cannot close a position
    # before 28 forecasts since its entry fill, and no signal opens for 28
    # forecasts after a losing close. 0 turns a gate off.
    "min_hold_signals": 28,
    "loss_cooldown_signals": 28,
    # percent stop off the entry price (exits/pct_stop.py); None is off.
    "stop_pct": 0.05,
    # take-profit trail knobs (exits/profit_trail.py). tp_arm_pct: the trail
    # does nothing until the best price since entry is this fraction of the
    # entry in the position's favour; then EITHER tp_trail_pct (exit y off the
    # best price) OR tp_giveback_frac (exit when the open gain falls to 1-f of
    # its maximum). All None is off: no rule is built.
    "tp_arm_pct": 0.07,
    "tp_giveback_frac": None,
    "tp_trail_pct": 0.03,
}

# Tech: the exit values — stop 0.05, trail arm 0.07 / trail 0.03, no taper —
#       composed through any_of; ADOPTED on simtrade_0929 2027-01-02.
# Why:  the drawdown study's rounds 10 and 11 (SUMMARY.md): of 14 trail cells
#       only arm 0.07 / trail 0.03 kept Train level (Calmar +0.0, 9/15) and it
#       cut Test MTM DD % on 13/15; stops of 1-3 % lose Train, 4-6 % are
#       Train-neutral and 0.05 was best on Test (DD % +3.2, 9/15). A held lot
#       at restart needs the trail's best_price (--exit-state or
#       exit_state_night.json). ``--param stop_pct=none`` / ``--param
#       tp_arm_pct=none --param tp_trail_pct=none`` turn them off.


def make_strategy(
    *,
    warmup_bars: int,
    tick_size: float = 1.0,
    **overrides: Any,
) -> Dict[str, Any]:
    """Build this session's Forecaster / SignalEmitter / Trader.

    ``warmup_bars`` and ``tick_size`` come from the *run*, not the strategy —
    the first is the train/eval split the entry point chose, the second is the
    contract's tick grid. Everything else defaults from ``PARAMS`` and may be
    overridden by an explicit CLI flag.

    Returns a dict with keys ``forecaster``, ``emitter``, ``make_trader``,
    ``exit_rule``, ``forced_close``, ``params``.
    """
    # Tech: resolve the knobs — package defaults first, explicit overrides last —
    #       and reject any override that is not a knob this package declares.
    # Why:  a silently-ignored typo would run the *pinned* value while the command
    #       line said otherwise, which is the class of mismatch `live/config.py`
    #       was written to end. Failing loudly is the point.
    unknown = set(overrides) - set(PARAMS)
    if unknown:
        raise ValueError(
            f"unknown strategy override(s) {sorted(unknown)}; "
            f"this package declares {sorted(PARAMS)}"
        )
    p = {**PARAMS, **overrides}

    # Tech: build the forecaster and emitter now, but return the Trader as a
    #       *factory* over Execution rather than as an instance.
    # Why:  `run_backtest` owns `Execution` (fee_rate is a run parameter), so a
    #       Trader cannot be constructed before the run exists. A factory also
    #       matches `run.fee_sensitivity_sweep`'s `make_emitter`/`make_forecaster`
    #       convention, which exists because these objects are stateful and
    #       reusing one across runs silently produces wrong numbers.
    forecaster = make_forecaster(
        warmup_bars=warmup_bars,
        stride_bars=p["stride_bars"],
        horizon_bars=p["horizon_bars"],
        context_length=p["context_length"],
        checkpoint=p["checkpoint"],
    )
    emitter = ThresholdEmitter(
        buy_threshold=p["buy_threshold"],
        sell_threshold=p["sell_threshold"],
        min_prob=p["min_prob"],
        full_confidence_prob=p["full_confidence_prob"],
        min_trend_ticks=p["min_trend_ticks"],
        short_window=p["short_window"],
        trend_filter=p["trend_filter"],
        path_momentum=p["path_momentum"],
    )

    def make_trader(execution: Any) -> Trader:
        return Trader(
            execution=execution,
            tick_size=tick_size,
            aggression_ticks=p["aggression_ticks"],
            max_position=p["max_position"],
            max_aggression_ticks=p["max_aggression_ticks"],
            min_hold_signals=p["min_hold_signals"],
            loss_cooldown_signals=p["loss_cooldown_signals"],
        )

    # Tech: build the percent stop and the take-profit trail from their knobs
    #       and compose whichever are set (`any_of`): None when neither is, the
    #       bare stop when only it is, AnyOf when both are.
    # Why:  run_backtest queries the rule every tick a position is open
    #       (run.py Step 2) and submits a closing limit on fire — the
    #       flatten-and-continue semantics the live deployment wants, so the
    #       backtest measures precisely what live would do. Collapsing to the
    #       bare stop keeps every run recorded before the trail knobs exact.
    exit_rule = any_of([
        EntryPercentStop(stop_pct=p["stop_pct"])
        if p["stop_pct"] is not None else None,
        profit_trail_from_knobs(p["tp_arm_pct"], p["tp_trail_pct"],
                                p["tp_giveback_frac"]),
    ])

    return {
        "forecaster": forecaster,
        "emitter": emitter,
        "make_trader": make_trader,
        "exit_rule": exit_rule,
        "forced_close": p["forced_close"],
        "params": p,
    }
