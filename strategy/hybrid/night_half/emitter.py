"""HYBRID-SLTP COPY (2026-12-02, autoresearch_trading_plan_hybrid_sltp.md Setup):
autoresearch_night_fastdrop_1202:strategy/night/emitter.py (night iter22's package) verbatim,
with only the relative-import depth changed. It is the NIGHT half's own; the other half
has its own copy and never imports this one.

Threshold signal emitter (SPEC §5 config example).

Reads ``payload['predicted_return']`` from the Forecast and emits BUY/SELL/HOLD
based on configured thresholds. When the forecast also carries a directional
probability (``payload['prob_up']``, e.g. from Toto2's quantile fan) the emitter
additionally:

  * optionally **gates** trades on a minimum directional probability
    (``min_prob``) — the probability filter from ORDER_PLACEMENT_IDEAS #2; and
  * derives a conviction **strength** in [0, 1] that the Trader uses to scale
    order aggression (#1) and position size (#7).

With ``min_prob=None`` and a payload that has no ``prob_up`` (any non-Toto2
forecaster), behavior is identical to the original return-threshold emitter and
strength is 1.0.


PER-SESSION COPY (STRATEGY_SPLIT_PLAN S1). Verbatim copy of
``strategy/threshold.py`` at sha256:2b91f9839a57 (newline-normalised, as
``tests/test_strategy_isolation.py`` pins it), with only the relative-import depth
changed. It is this package's to edit; the shared original is frozen and
hash-guarded by ``tests/test_strategy_isolation.py``. Diverge freely here.
"""
from collections import deque
from typing import Any, Literal, Optional, Tuple

from ....events import Forecast, Signal
from ...base import SignalEmitter
from .phase import PHASES

Direction = Literal["BUY", "SELL", "HOLD"]


class ThresholdEmitter(SignalEmitter):
    def __init__(
        self,
        *,
        buy_threshold: float = 0.001,
        sell_threshold: float = -0.001,
        min_prob: Optional[float] = None,
        full_confidence_prob: float = 0.9,
        short_window: int = 3,
        min_trend_ticks: float = 10.0,
        path_momentum: bool = True,
        trend_filter: bool = True,
        gate_vol_max: Optional[float] = None,
        gate_trend_bars: Optional[int] = None,
        gate_trend_max: Optional[float] = None,
        phase_clock: Optional[Any] = None,
        phase_block_short: Tuple[str, ...] = (),
        phase_block_long: Tuple[str, ...] = (),
        fast_trend: Optional[Any] = None,
        fast_unblock_short: bool = False,
        fast_block_long: bool = False,
    ):
        # Tech: reject configs where sell_threshold isn't strictly below
        #       buy_threshold, then store both plus the probability knobs.
        # Why:  overlapping/crossed thresholds would create an ambiguous band where a
        #       return could qualify as both BUY and SELL; enforcing sell < buy
        #       guarantees the three zones (sell / hold / buy) are well-ordered.
        if sell_threshold >= buy_threshold:
            raise ValueError(
                f"sell_threshold ({sell_threshold}) must be < "
                f"buy_threshold ({buy_threshold})"
            )
        # Tech: validate the optional probability gate and the strength-saturation
        #       point — both are probabilities, and full_confidence_prob must sit
        #       strictly above 0.5 to define a usable [0.5, full] conviction ramp.
        # Why:  a min_prob outside (0.5, 1) would either never gate or reject every
        #       directional call; full_confidence_prob <= 0.5 would make the strength
        #       ramp divide by zero / go negative. Failing here beats silent garbage.
        if min_prob is not None and not 0.5 <= min_prob < 1.0:
            raise ValueError(
                f"min_prob ({min_prob}) must be in [0.5, 1.0) or None"
            )
        if not 0.5 < full_confidence_prob <= 1.0:
            raise ValueError(
                f"full_confidence_prob ({full_confidence_prob}) must be in (0.5, 1.0]"
            )
        self.buy_threshold = buy_threshold
        self.sell_threshold = sell_threshold
        self.min_prob = min_prob
        self.full_confidence_prob = full_confidence_prob
        # Tech: short-window trend-filter state — a rolling deque of recent last_price
        #       samples (+1 slot so an early/late half split is defined at full window).
        # Why:  the trend filter (autoresearch exp227-style) only enters when recent tape
        #       does not oppose the signal direction, neutralizing counter-trend entries
        #       that bleed drawdown. On by default (trend_filter=True) with
        #       min_trend_ticks=0.0 — a "non-opposing" veto that still confirms a flat
        #       tape (trend_change==0), so unit tests with a constant last_price are
        #       unaffected; tightening min_trend_ticks makes it demand real momentum.
        self.short_window = short_window
        self.min_trend_ticks = min_trend_ticks
        self.trend_filter = trend_filter
        self.path_momentum = path_momentum
        self._short_prices: deque = deque(maxlen=short_window + 1)
        # Tech: the regime gates on OPENS (autoresearch_night_wf_1130 phase 2):
        #       vol -- no open while the forecast's vol1140 > gate_vol_max; trend --
        #       no open against a strong move: a BUY open while ret<N> < -max, a
        #       SELL open while ret<N> > +max (N = gate_trend_bars, 1140 or 3420).
        #       The decision itself is unchanged; open_allowed() reports the gate
        #       for the latest decision and the Trader asks it only when flat.
        # Why:  the 2024-08 / 2025-04 crashes are where the night fade lost; a
        #       close must never be blocked (it reduces risk), and the emitter does
        #       not know the position, so the gate is a flag the Trader reads.
        #       All None (the default) leaves every decision and every run exact.
        if (gate_trend_bars is None) != (gate_trend_max is None):
            raise ValueError("gate_trend_bars and gate_trend_max are set together or not at all")
        if gate_trend_bars is not None and int(gate_trend_bars) not in (1140, 3420):
            raise ValueError(f"gate_trend_bars {gate_trend_bars} must be 1140 or 3420 (a ridge feature)")
        self.gate_vol_max = gate_vol_max
        self.gate_trend_key = None if gate_trend_bars is None else f"ret{int(gate_trend_bars)}"
        self.gate_trend_max = gate_trend_max
        # Tech: the market-phase gate (autoresearch_night_phase_1130): no SELL
        #       open while the phase at the forecast's timestamp is in
        #       phase_block_short, no BUY open while it is in phase_block_long.
        # Why:  same open-only contract as the gates above; the phase comes from
        #       a PhaseClock over daily closes stamped at or before the forecast.
        bad = (set(phase_block_short) | set(phase_block_long)) - set(PHASES)
        if bad:
            raise ValueError(f"unknown phase(s) {sorted(bad)}; phases are {list(PHASES)}")
        if (phase_block_short or phase_block_long) and phase_clock is None:
            raise ValueError("phase_block_* needs a phase_clock")
        self.phase_clock = phase_clock
        self.phase_block_short = frozenset(phase_block_short)
        self.phase_block_long = frozenset(phase_block_long)
        # Tech: the fast-drop gate (autoresearch_night_fastdrop_1202): fast_trend
        #       is a phase.DailyTrend over one feature, log(day close / SMA_N).
        #       Below the fast SMA, fast_unblock_short lifts the phase's SHORT
        #       block and fast_block_long blocks a LONG open.
        # Why:  iter22's drawdowns are longs held into fast corrections that the
        #       200-day phase sees weeks late; a short average reacts in days.
        if (fast_unblock_short or fast_block_long) and fast_trend is None:
            raise ValueError("fast_unblock_short / fast_block_long need a fast_trend")
        self.fast_trend = fast_trend
        self.fast_unblock_short = bool(fast_unblock_short)
        self.fast_block_long = bool(fast_block_long)
        self._open_ok = True

    def _below_fast(self, timestamp: Any) -> bool:
        # Tech: True when the last day close stamped <= timestamp is below its
        #       fast SMA (NaN, i.e. too little history, counts as not below).
        # Why:  one reading shared by both fast knobs, look-ahead free (DailyTrend).
        return bool(self.fast_trend.at(timestamp)[0] < 0)

    def _gate_allows_open(self, direction: Direction, payload: dict, timestamp: Any = None) -> bool:
        # Tech: True unless a configured gate fires on this payload; a payload
        #       without the feature (short history) never blocks; a bar with no
        #       phase yet ('') never blocks.
        # Why:  see __init__; missing features mean the ridge predicted 0 anyway.
        if self.phase_clock is not None and timestamp is not None:
            ph = self.phase_clock.at(timestamp)
            if direction == "SELL" and ph in self.phase_block_short:
                if not (self.fast_unblock_short and self._below_fast(timestamp)):
                    return False
            if direction == "BUY" and ph in self.phase_block_long:
                return False
        if self.fast_block_long and direction == "BUY" and timestamp is not None and self._below_fast(timestamp):
            return False
        if self.gate_vol_max is not None:
            v = payload.get("vol1140")
            if v is not None and v > self.gate_vol_max:
                return False
        if self.gate_trend_key is not None:
            t = payload.get(self.gate_trend_key)
            if t is not None:
                if direction == "BUY" and t < -self.gate_trend_max:
                    return False
                if direction == "SELL" and t > self.gate_trend_max:
                    return False
        return True

    def open_allowed(self) -> bool:
        """Whether the latest decision may OPEN a position (closes are never gated)."""
        return self._open_ok

    def _trend_confirms(self, direction: Direction, payload: dict) -> bool:
        # Tech: append this bar's last_price to the rolling window, then require the
        #       late-half mean minus early-half mean to move >= min_trend_ticks in the
        #       signal's direction (>= +min_trend_ticks for BUY, <= -min_trend_ticks for
        #       SELL). Need >=3 samples for the early/late split.
        # Why:  this is the short-window momentum confirmation from the exp227 winner —
        #       only act when the very recent tape agrees with the forecast direction.
        #       Returns True (no veto) when there isn't enough history yet, so the first
        #       few forecasts after warmup still trade rather than starving the book.
        last_price = payload.get("last_price")
        if last_price is None:
            return True
        self._short_prices.append(last_price)
        if len(self._short_prices) < 3:
            return True
        prices = list(self._short_prices)
        half = len(prices) // 2
        early_avg = sum(prices[:half]) / half
        late_avg = sum(prices[half:]) / (len(prices) - half)
        trend_change = late_avg - early_avg
        if direction == "BUY":
            return trend_change >= self.min_trend_ticks
        return trend_change <= -self.min_trend_ticks

    def _path_confirms(self, direction: Direction, payload: dict) -> bool:
        # Tech: read the median forecast path (a list of horizon-step prices Toto2
        #       surfaces) and require its midpoint to sit on the same side of last_price
        #       as the endpoint — i.e. the move is sustained through mid-horizon, not a
        #       reverse-then-recover or spike-then-revert shape.
        # Why:  predicted_return is computed from the endpoint alone, so a forecast that
        #       dips hard then recovers clears the threshold yet is a poor entry; this
        #       gate uses the path shape (a field the forecaster already provides) to
        #       veto those. Returns True when median_path/last_price are absent so it is
        #       inert on non-Toto2 forecasters and during the first forecast.
        path = payload.get("median_path")
        last_price = payload.get("last_price")
        if not path or last_price is None or len(path) < 2:
            return True
        mid = path[len(path) // 2]
        if direction == "BUY":
            return mid >= last_price
        return mid <= last_price

    def _decide(self, forecast: Optional[Forecast]) -> Tuple[Direction, float]:
        # Tech: the shared decision core returning (direction, strength); emit() and
        #       emit_signal() both route through it so they can never disagree.
        # Why:  one place owns "what do we do and how strongly", keeping the BUY/SELL/
        #       HOLD direction (used by attribution) bit-for-bit consistent with the
        #       conviction the Trader sizes on.
        if forecast is None:
            return "HOLD", 0.0
        payload = forecast.payload if isinstance(forecast.payload, dict) else {}
        r = payload.get("predicted_return")
        if r is None:
            return "HOLD", 0.0

        # Tech: the original return-threshold direction — BUY above the upper band,
        #       SELL below the lower band, else HOLD.
        # Why:  the dead zone between thresholds filters weak/noisy point forecasts;
        #       this is unchanged so default backtests reproduce exactly.
        if r >= self.buy_threshold:
            direction: Direction = "BUY"
        elif r <= self.sell_threshold:
            direction = "SELL"
        else:
            return "HOLD", 0.0

        # Tech: if the forecast has no directional probability, trade at full strength
        #       with no probability gate (legacy / non-distributional path).
        # Why:  prob_up is a Toto2-style extra; absent it there's no basis to scale or
        #       gate, so we preserve the pre-distribution behavior exactly.
        prob_up = payload.get("prob_up")
        if prob_up is None:
            # Tech: no distributional field — but still run the trend filter if enabled,
            #       because it only needs last_price (a non-distributional payload field).
            # Why:  the trend confirmation is independent of prob_up; gating it behind
            #       prob_up would silently disable a useful risk filter on non-Toto2
            #       forecasters, and the baseline (trend_filter=False) is untouched.
            if self.trend_filter and not self._trend_confirms(direction, payload):
                return "HOLD", 0.0
            if self.path_momentum and not self._path_confirms(direction, payload):
                return "HOLD", 0.0
            return direction, 1.0

        # Tech: directional probability = P(move in the signal's direction); optionally
        #       gate on min_prob, then map [0.5, full_confidence_prob] -> [0, 1] for the
        #       conviction strength (clamped).
        # Why:  prob_up is P(up); for a SELL the relevant conviction is P(down). A
        #       directional prob below min_prob means the point forecast cleared the
        #       threshold but the distribution is too uncertain to act (#2). The strength
        #       ramp gives weak-but-passing signals a small size/passive offset and
        #       saturates at full_confidence_prob so the model's max decile read == 1.0.
        dir_prob = prob_up if direction == "BUY" else 1.0 - prob_up
        if self.min_prob is not None and dir_prob < self.min_prob:
            return "HOLD", 0.0

        # Tech: short-window trend confirmation — require the recent early->late mean
        #       move to support the signal by at least min_trend_ticks (autoresearch
        #       exp227-style); only active when trend_filter=True.
        # Why:  a threshold+prob-confirmed signal that recent tape already contradicts is
        #       the dominant drawdown source (the model is confident but the move has
        #       reversed); this veto cuts those counter-trend entries without touching
        #       the threshold/prob logic, so it composes cleanly on top of --min-prob.
        if self.trend_filter and not self._trend_confirms(direction, payload):
            return "HOLD", 0.0
        if self.path_momentum and not self._path_confirms(direction, payload):
            return "HOLD", 0.0

        span = self.full_confidence_prob - 0.5
        strength = (dir_prob - 0.5) / span
        strength = max(0.0, min(1.0, strength))
        return direction, strength

    def emit(self, forecast: Optional[Forecast]) -> Direction:
        # Tech: direction-only view of the decision, for callers (attribution, the
        #       dummy-path default) that don't need conviction.
        # Why:  keeps the minimal SignalEmitter.emit contract intact.
        return self._decide(forecast)[0]

    def emit_signal(self, forecast: Optional[Forecast]) -> Signal:
        # Tech: full decision as a Signal(direction, strength).
        # Why:  this is what the run loop calls so conviction reaches the Trader for
        #       aggression (#1) and sizing (#7).
        direction, strength = self._decide(forecast)
        # Tech: record the open gate for this decision (HOLD or no gate: allowed).
        # Why:  the run loop and live call trader.on_signal right after this, so
        #       the flag always belongs to the signal the Trader is acting on.
        payload = forecast.payload if forecast is not None and isinstance(forecast.payload, dict) else {}
        self._open_ok = direction == "HOLD" or self._gate_allows_open(
            direction, payload, forecast.timestamp if forecast is not None else None)
        return Signal(direction=direction, strength=strength)
