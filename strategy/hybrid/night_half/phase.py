"""Copied from night iter22's package (``autoresearch_night_fastdrop_1202:strategy/night/phase.py``)
on 2026-12-02; since 2026-12-03 the daily closes extend themselves (``DailyCloses``), so
live does not trade on the committed file's last day. Both halves' gates read it.

Chuck Dukas's six market phases from two moving averages of daily closes.

The phase of a daily close compares it with a fast and a slow moving average:
Bullish (close > fast > slow ordering: close > fast, close > slow, fast > slow),
Warning (close < fast, close > slow, fast > slow), Distribution (close < fast,
close < slow, fast > slow), Bearish (close < fast, close < slow, fast < slow),
Recovery (close > fast, close < slow, fast < slow), Accumulation (close > fast,
close > slow, fast < slow). Any tie, or too little history, has no phase.

``PhaseClock`` answers "what phase was the market in at time t" from a committed
daily-close file (``daily_close_day.csv`` / ``daily_close_night.csv``, each row
stamped with the bar that closed the day), using only closes stamped at or
before t. Branch ``autoresearch_night_phase_1130``.

``DailyTrend`` gives the same daily closes as continuous ridge inputs
(``day_c_sma200`` = log(close / SMA200), ``day_sma75_sma200`` = log(SMA75 /
SMA200)), read the same way. Branch ``autoresearch_night_phasefeat_1201``.

``PhaseExit`` closes a held position while the phase blocks its side (the
wiring's ``phase_close=on``). Branch ``autoresearch_night_phaseflat_1201``.
"""
import bisect
import re
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np
import pandas as pd

from ....environment import DAY_CLOSE, DAY_OPEN
from ....events import MarketEvent
from ....exits.base import ExitRule, PositionState

PHASES = ("bullish", "warning", "distribution", "bearish", "recovery", "accumulation")
SOURCES = {"day": "daily_close_day.csv", "night": "daily_close_night.csv"}


class DailyCloses:
    """A source's daily closes: the committed file, extended by the day closes of the bars a run sees."""

    def __init__(self, source: str = "day", directory: Optional[Path] = None):
        # Tech: load the file sorted; `version` counts the extensions.
        # Why:  the averages need up to 200 days of closes, far more than the ~13
        #       days of bars live holds, so the file carries the past and the bars
        #       carry the days after it. Readers recompute when `version` moves.
        if source not in SOURCES:
            raise ValueError(f"phase source {source!r} must be one of {sorted(SOURCES)}")
        d = pd.read_csv((directory or Path(__file__).parent) / SOURCES[source], parse_dates=["timestamp"])
        d = d.sort_values("timestamp")
        self.source, self.version = source, 0
        self.ts = d["timestamp"].to_numpy(dtype="datetime64[ns]")
        self.close = d["close"].to_numpy(dtype=float)

    def extend(self, timestamps: Sequence[Any], prices: Sequence[float]) -> int:
        """Append the close of every DAY session finished after the last one known; returns how many."""
        # Tech: take the bars after the last known close, keep the DAY session's,
        #       and use each date's last one, stamped with its own minute. A date
        #       counts as finished at its 13:44 bar or once any later bar exists.
        # Why:  this is how the file was built (checked 2026-12-03: equal on all
        #       2 166 days of the front-only fullday tape). A forecast at 10:00
        #       must not take that minute for the day's close.
        if self.source != "day" or len(timestamps) == 0:
            return 0
        ts = timestamps.to_numpy() if isinstance(timestamps, pd.Series) else timestamps
        i = bisect.bisect_right(ts, self.ts[-1] if isinstance(ts, np.ndarray) else pd.Timestamp(self.ts[-1]))
        if i == len(ts):
            return 0
        # Tech: refuse bars that start more than a day after the last close.
        # Why:  the days between would be missing from every average, and the
        #       gates would read a wrong trend without any sign of it.
        if i == 0 and np.datetime64(pd.Timestamp(ts[0]), "ns") - self.ts[-1] > np.timedelta64(1, "D"):
            raise RuntimeError(
                f"daily closes end {pd.Timestamp(self.ts[-1])} but the bars start {pd.Timestamp(ts[0])}: the days "
                f"between are missing. Refresh the file: python -m forecast_eval.strategy.hybrid.night_half.phase "
                f"<RPT fullday or day tape, or bars_cache_hybrid.csv>")
        new = pd.DatetimeIndex(ts[i:])
        px = np.asarray(prices[i:] if not isinstance(prices, pd.Series) else prices.to_numpy()[i:], dtype=float)
        tod = new.hour * 60 + new.minute
        day = np.flatnonzero((tod >= DAY_OPEN.hour * 60 + DAY_OPEN.minute) & (tod < DAY_CLOSE.hour * 60 + DAY_CLOSE.minute))
        if len(day) == 0:
            return 0
        dates = new.normalize().to_numpy()[day]
        last = day[np.append(dates[1:] != dates[:-1], True)]
        if last[-1] == len(new) - 1 and tod[last[-1]] != DAY_CLOSE.hour * 60 + DAY_CLOSE.minute - 1:
            last = last[:-1]
        if len(last) == 0:
            return 0
        self.ts = np.append(self.ts, new.to_numpy(dtype="datetime64[ns]")[last])
        self.close = np.append(self.close, px[last])
        self.version += 1
        return len(last)


def phases_of(close: np.ndarray, fast: np.ndarray, slow: np.ndarray) -> np.ndarray:
    """The phase name of each row ('' where a tie or a NaN average leaves it undefined)."""
    # Tech: the six sign patterns of (close-fast, close-slow, fast-slow); a NaN
    #       compares False everywhere, so warm-up rows fall to the '' default.
    # Why:  the standard Dukas table; the two patterns that are logically
    #       impossible (close > fast > slow with close < slow, and its mirror) need
    #       no case.
    c, f, s = close, fast, slow
    return np.select(
        [(c > f) & (c > s) & (f > s), (c < f) & (c > s) & (f > s), (c < f) & (c < s) & (f > s),
         (c < f) & (c < s) & (f < s), (c > f) & (c < s) & (f < s), (c > f) & (c > s) & (f < s)],
        list(PHASES), default="")


def moving_average(close: pd.Series, n: int, kind: str) -> pd.Series:
    # Tech: simple (rolling mean) or exponential (span n, adjust=False) average,
    #       NaN until n closes exist for both kinds.
    # Why:  the loop compares SMA with EMA at the same lengths; hiding the EMA's
    #       first n-1 values keeps both kinds' warm-up identical.
    if kind == "sma":
        return close.rolling(n).mean()
    if kind == "ema":
        e = close.ewm(span=n, adjust=False).mean()
        e[: n - 1] = np.nan
        return e
    raise ValueError(f"moving average kind {kind!r} must be 'sma' or 'ema'")


class PhaseClock:
    def __init__(self, source: str, fast: int, slow: int, kind: str = "sma",
                 directory: Optional[Path] = None, closes: Optional[DailyCloses] = None):
        # Tech: take the daily closes (a shared DailyCloses, or this clock's own),
        #       compute both averages and every close's phase, and recompute only
        #       after the closes were extended.
        # Why:  the gate asks once per forecast (every 15 bars); a binary search
        #       over precomputed phases keeps that O(log n) and look-ahead free.
        if closes is None:
            closes = DailyCloses(source, directory)
        if closes.source != source:
            raise ValueError(f"phase source {source!r} given {closes.source!r} closes")
        if not 1 < int(fast) < int(slow):
            raise ValueError(f"phase MAs need 1 < fast ({fast}) < slow ({slow})")
        self.source, self.fast, self.slow, self.kind, self.closes = source, int(fast), int(slow), kind, closes
        self._refresh()

    def _refresh(self) -> None:
        close = pd.Series(self.closes.close)
        self._ts, self._version = self.closes.ts, self.closes.version
        self._phase = phases_of(self.closes.close, moving_average(close, self.fast, self.kind).to_numpy(),
                                moving_average(close, self.slow, self.kind).to_numpy())

    def at(self, timestamp: Any) -> str:
        """The phase of the last daily close stamped at or before ``timestamp`` ('' if none)."""
        if self._version != self.closes.version:
            self._refresh()
        i = int(np.searchsorted(self._ts, np.datetime64(pd.Timestamp(timestamp), "ns"), side="right")) - 1
        return str(self._phase[i]) if i >= 0 else ""


# Tech: the two continuous trend-feature names the ridge may add: the log
#       distance of the day close from its N-day SMA, and of a fast SMA from a
#       slow one.
# Why:  autoresearch_night_phasefeat_1201 Test B gives the ridge the phase as a
#       continuous input instead of six on/off rules; the lengths live in the
#       name so a coefficient file says exactly what it was fitted on.
TREND_NAME = re.compile(r"^day_c_sma(\d+)$|^day_sma(\d+)_sma(\d+)$")


class DailyTrend:
    """Trend features from day-session closes, read at the last close stamped <= t."""

    def __init__(self, names: Sequence[str], directory: Optional[Path] = None,
                 closes: Optional[DailyCloses] = None):
        # Tech: parse each name, compute its value at every daily close of
        #       daily_close_day.csv once (SMA, NaN until N closes), and keep the
        #       close stamps as a sorted datetime64 array.
        # Why:  the same binary-search lookup as PhaseClock, so a feature at t
        #       reads only closes stamped at or before t (no look-ahead), and a
        #       name the parser does not know fails here, not as a silent NaN.
        #       Recomputed after the closes were extended, as PhaseClock.
        self.names = list(names)
        self.closes = closes if closes is not None else DailyCloses("day", directory)
        self._refresh()

    def _refresh(self) -> None:
        close = pd.Series(self.closes.close)
        cols = []
        for name in self.names:
            m = TREND_NAME.match(name)
            if m is None:
                raise ValueError(f"trend feature {name!r} must be day_c_sma<N> or day_sma<F>_sma<S>")
            if m.group(1):
                cols.append(np.log(close / moving_average(close, int(m.group(1)), "sma")).to_numpy())
            else:
                f, s = int(m.group(2)), int(m.group(3))
                cols.append(np.log(moving_average(close, f, "sma") / moving_average(close, s, "sma")).to_numpy())
        self._ts, self._version = self.closes.ts, self.closes.version
        self._vals = np.column_stack(cols) if cols else np.empty((len(close), 0))

    def at(self, timestamp: Any) -> np.ndarray:
        """The features of the last daily close stamped at or before ``timestamp`` (NaN if none)."""
        if self._version != self.closes.version:
            self._refresh()
        i = int(np.searchsorted(self._ts, np.datetime64(pd.Timestamp(timestamp), "ns"), side="right")) - 1
        return self._vals[i].copy() if i >= 0 else np.full(len(self.names), np.nan)


class PhaseExit(ExitRule):
    """Close a held position while the phase blocks its side (``phase_close=on``)."""

    # Tech: declare the rule safe against an adopted position.
    # Why:  should_exit reads only the position's side and the market's
    #       timestamp, both known after a live --resume.
    adoptable = True

    def __init__(self, clock: Any, close_short: Sequence[str] = (), close_long: Sequence[str] = ()):
        # Tech: keep the clock and the phases in which a SHORT / LONG is closed.
        # Why:  autoresearch_night_phaseflat_1201: "stay flat" in a phase means
        #       not only no new position (the emitter's open gate) but also no
        #       held one, so a position opened in an allowed phase is closed
        #       once the market moves into a phase that blocks its side.
        bad = (set(close_short) | set(close_long)) - set(PHASES)
        if bad:
            raise ValueError(f"unknown phase(s) {sorted(bad)}; phases are {list(PHASES)}")
        self.clock = clock
        self.close_short = frozenset(close_short)
        self.close_long = frozenset(close_long)

    def should_exit(self, position: PositionState, market: MarketEvent, *, bar_idx: int) -> bool:
        # Tech: the phase at this tick's timestamp; True when it is in the
        #       close set of the position's side ('' never closes).
        # Why:  the clock reads only daily closes stamped <= the tick, so the
        #       exit is as look-ahead free as the open gate (SPEC §4.1 step 2).
        ph = self.clock.at(market.timestamp)
        return ph in (self.close_short if position.side == "SHORT" else self.close_long)


class FastLongExit(ExitRule):
    """Close a held LONG while the day close is below its fast SMA (``fast_close_long=on``)."""

    # Tech: declare the rule safe against an adopted position.
    # Why:  it reads only the position's side and the tick's timestamp.
    adoptable = True

    def __init__(self, trend: Any):
        # Tech: keep a DailyTrend over one feature, log(day close / SMA_N).
        # Why:  autoresearch_night_fastdrop_1202: the fast block stops new longs
        #       in a correction; this also exits the long already held.
        self.trend = trend

    def should_exit(self, position: PositionState, market: MarketEvent, *, bar_idx: int) -> bool:
        # Tech: True for a LONG when the last close stamped <= the tick is below
        #       the fast SMA; never for a SHORT; NaN never fires.
        # Why:  same look-ahead rule as the open gate (DailyTrend).
        return position.side == "LONG" and bool(self.trend.at(market.timestamp)[0] < 0)


def refresh_file(data: str, directory: Optional[Path] = None) -> int:
    """Append the day closes in ``data`` (an RPT tape or a live bar cache) to ``daily_close_day.csv``."""
    # Tech: read either schema (datetime/close or timestamp/price), extend, and
    #       append only the new rows; existing rows are never rewritten.
    # Why:  needed when live was stopped for more than about 13 trading days, so
    #       the bars it starts from no longer reach back to the file's last day.
    d = pd.read_csv(data)
    t, p = ("datetime" if "datetime" in d else "timestamp"), ("close" if "close" in d else "price")
    d = d.dropna(subset=[p]).assign(**{t: pd.to_datetime(d[t])}).sort_values(t)
    closes = DailyCloses("day", directory)
    n = closes.extend(d[t].reset_index(drop=True), d[p].reset_index(drop=True))
    if n:
        path = (directory or Path(__file__).parent) / SOURCES["day"]
        raw = path.read_bytes()
        nl = b"\r\n" if b"\r\n" in raw else b"\n"
        rows = [f"{pd.Timestamp(a)},{b}".encode() for a, b in zip(closes.ts[-n:], closes.close[-n:])]
        path.write_bytes(raw.rstrip(b"\r\n") + nl + nl.join(rows) + nl)
    return n


if __name__ == "__main__":
    print(f"{refresh_file(sys.argv[1])} day close(s) appended")
