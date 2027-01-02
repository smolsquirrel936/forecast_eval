"""Status report for the live simtrades — one self-contained HTML page.

Reads only what the deployments already write — run folders, the shared state
files beside them, ``shioaji.log`` — plus a snapshot of OS counters, and renders
``status_report_template.html`` with the result embedded as JSON. It never
imports a strategy, never talks to the broker, and never writes anywhere but
``--output``, so it is safe to run beside a live soak.

    uv run --no-sync python -m forecast_eval.live.status_report
    uv run --no-sync python -m forecast_eval.live.status_report --json status.json

Run from the repo root (``night/``), like every other module.
"""
from __future__ import annotations

import argparse
import ast
import csv
import html
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from ..environment import DAY_CLOSE, DAY_OPEN, NIGHT_CLOSE, NIGHT_OPEN, classify_session
from .artifacts import strategy_sha
from .sessions import MINUTES_PER_SESSION

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PACKAGE_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).resolve().parent / "status_report_template.html"

# Tech: display order of the known session packages; anything else sorts after.
# Why:  colour follows the entity, never its rank — `day` must be the same blue
#       whether or not `night` is running, so the slot is keyed by name.
KNOWN_ORDER = ("day", "night", "fullday", "hybrid")

# Tech: thresholds at which a finding turns from ✓ to !.
# Why:  a report generated unattended cannot say "this looks high" by judgement;
#       it needs a fixed line. 85 % VRAM leaves ~5 GiB on a 32 GiB card — about
#       one more Toto2-1B process — and a heartbeat is written every few seconds,
#       so five minutes of silence means the loop is not running.
VRAM_WARN = 0.85
COMMIT_WARN = 0.80
HEARTBEAT_STALE_S = 300.0


# --------------------------------------------------------------------------- processes

@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    created: Optional[str]
    cmd: str


def list_processes() -> List[Proc]:
    # Tech: every python.exe with its parent, start time and command line, via CIM.
    # Why:  `uv run` starts three processes per deployment (uv → venv shim → the
    #       real interpreter) and only the leaf holds the GPU and the shioaji
    #       login, so the parent links are needed to pick it.
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
          "Select-Object @{n='pid';e={$_.ProcessId}}, @{n='ppid';e={$_.ParentProcessId}}, "
          "@{n='created';e={if ($_.CreationDate) {$_.CreationDate.ToString('s')}}}, "
          "@{n='cmd';e={$_.CommandLine}} | ConvertTo-Json -Compress")
    rows = _powershell_json(ps)
    if rows is None:
        return []
    if isinstance(rows, dict):
        rows = [rows]
    return [Proc(int(r["pid"]), int(r["ppid"]), r.get("created"), r.get("cmd") or "")
            for r in rows]


def find_processes(procs: Iterable[Proc]) -> Dict[str, Any]:
    """The owner process and one leaf process per `--strategy`, from a process list."""
    procs = list(procs)
    live = [p for p in procs if re.search(r"-m\s+forecast_eval\.live\.cli\b", p.cmd)]
    owner = [p for p in procs if re.search(r"-m\s+forecast_eval\.live\.owner_cli\b", p.cmd)]

    def leaves(group: List[Proc]) -> List[Proc]:
        parents = {p.ppid for p in group}
        return [p for p in group if p.pid not in parents]

    deployments: Dict[str, Proc] = {}
    for p in leaves(live):
        m = re.search(r"--(?:strategy|config)[ =](\S+)", p.cmd)
        if m:
            deployments.setdefault(m.group(1).strip('"'), p)
    own = leaves(owner)
    return {"owner": own[0] if own else None, "deployments": deployments}


# --------------------------------------------------------------------------- sessions

def session_of(ts: datetime) -> Optional[Dict[str, Any]]:
    # Tech: the TAIFEX session a timestamp falls in, keyed by the date it OPENED.
    # Why:  a night session runs 15:00 → 05:00, so 02:00 on 10-01 belongs to the
    #       session that opened on 09-30; labelling by calendar date would split
    #       one session in two at midnight.
    kind = classify_session(ts)
    if kind is None:
        return None
    if kind == "DAY":
        opened = ts.date()
        start = datetime.combine(opened, DAY_OPEN)
        end = datetime.combine(opened, DAY_CLOSE)
    else:
        opened = ts.date() if ts.time() >= NIGHT_OPEN else ts.date() - timedelta(days=1)
        start = datetime.combine(opened, NIGHT_OPEN)
        end = datetime.combine(opened + timedelta(days=1), NIGHT_CLOSE)
    return {"label": f"{kind} {opened:%m-%d}", "kind": kind, "start": start, "end": end}


# --------------------------------------------------------------------------- deployments

@dataclass(frozen=True)
class Deployment:
    slug: str
    run_dir: Optional[Path]             # the newest folder: the one being written to;
                                        # None for a ledger-only deployment (below)
    params: Dict[str, Any]
    soak: Dict[str, Any]
    restart: Dict[str, Any]
    run_dirs: Tuple[Path, ...] = ()     # every folder of the soak, oldest first


def _dirs(dep: Deployment) -> Tuple[Path, ...]:
    # Tech: the soak's run folders, oldest first: `run_dirs`, else the one
    #       `run_dir`, else none (a ledger-only deployment).
    # Why:  one place for the fallback every reader of the folders shares.
    return dep.run_dirs or ((dep.run_dir,) if dep.run_dir is not None else ())


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _iter_jsonl(path: Path) -> Iterable[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue            # a line being written right now
    except OSError:
        return


def find_deployments(outputs: Path) -> List[Deployment]:
    # Tech: one deployment per `soak_epoch_<slug>.json`, matched to every
    #       `live_*` run folder whose `params.json` carries the same `soak_id`,
    #       oldest first; the newest is also kept as `run_dir`.
    # Why:  the soak id is the only key that ties the shared state files (named
    #       by slug — fullday's is `day_night`) to a run folder (named by
    #       timestamp). A `--resume` restart writes a new folder under the same
    #       id, so the soak is ALL of them. Reading only the newest put every
    #       count back to zero at each restart (MEASURED 2026-10-03: 0 forecasts
    #       on the page, 453 on disk). The newest is the one being written to,
    #       and the only one whose fills/trades cover the whole soak.
    by_soak: Dict[str, List[Path]] = defaultdict(list)
    for d in outputs.glob("live_*"):
        if d.is_dir():
            p = _read_json(d / "params.json")
            if p and p.get("soak_id"):
                by_soak[p["soak_id"]].append(d)
    out = []
    for epoch in sorted(outputs.glob("soak_epoch_*.json")):
        slug = epoch.stem[len("soak_epoch_"):]
        soak = _read_json(epoch)
        if not soak:
            continue
        restart = _read_json(outputs / f"live_restart_{slug}.json") or {}
        # Tech: a soak with no run folder but a fill ledger is listed with no
        #       folder (`run_dir` None) and params built from its live config
        #       and the package's current `PARAMS` (`_ledger_only_params`).
        # Why:  the ledger is the deployment's record (position, fills, P&L),
        #       and it outlives its run folders: on 2026-12-28 night's
        #       `live_night_*` folder was deleted with the night research, and
        #       night vanished from the page while its ledger still held its
        #       trades. Without a ledger there is nothing to show.
        if soak.get("soak_id") not in by_soak:
            if (outputs / f"fills_{slug}.csv").is_file():
                out.append(Deployment(slug, None, _ledger_only_params(slug, soak),
                                      soak, restart, ()))
            continue
        run_dirs = tuple(sorted(by_soak[soak["soak_id"]], key=lambda d: d.name))
        run_dir = run_dirs[-1]
        params = _read_json(run_dir / "params.json") or {}
        out.append(Deployment(slug, run_dir, params, soak, restart, run_dirs))
    return out


def _ledger_only_params(slug: str, soak: Dict[str, Any]) -> Dict[str, Any]:
    # Tech: the params a ledger-only deployment shows: the package's current
    #       `PARAMS` (read with `ast`), its package and sessions from the live
    #       config whose file slug this is, the soak id, and the package's
    #       hash now (the page labels it so); no git commit, since no run
    #       recorded one.
    # Why:  with no run folder there is no `params.json`; the package is what
    #       the deployment's next start will trade. `live.config` is plain data
    #       (it imports a strategy only inside methods not called here), so
    #       this keeps the module's "never imports a strategy" promise.
    from .config import CONFIGS
    cfg = next((c for c in CONFIGS.values() if c.policy.cache_slug() == slug), None)
    package = cfg.strategy_package if cfg is not None else slug
    return {**package_params(package), "strategy_package": package,
            "sessions": sorted(cfg.policy.sessions) if cfg is not None else [],
            "soak_id": soak.get("soak_id"),
            "strategy_sha": (strategy_sha(package)
                             if (PACKAGE_ROOT / "strategy" / package).is_dir() else None)}


def package_params(package: str) -> Dict[str, Any]:
    # Tech: the package's `PARAMS` literal, read from `wiring.py` with `ast`.
    # Why:  knobs such as night's `long_only` are not in `params.json`, and
    #       importing the wiring would import the forecaster (torch). Parsing the
    #       literal reads the same values with no side effects; `strategy_sha` is
    #       compared separately so a package edited since the run started is
    #       flagged rather than silently described.
    path = PACKAGE_ROOT / "strategy" / package / "wiring.py"
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return {}
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id == "PARAMS" and node.value is not None:
            try:
                return ast.literal_eval(node.value)
            except ValueError:
                return {}
    return {}


def _pct(xs: List[float], q: float) -> Optional[float]:
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


def _rows(path: Path) -> List[Dict[str, str]]:
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _now(run: Dict[str, Any]) -> Any:
    # Tech: the fill ledger's net when the deployment has one, else the last bar's.
    # Why:  the ledger is what the owner seeds the next start from, so it is the
    #       current position; the last bar misses fills booked while stopped.
    p = run["position"]
    return p["ledger_now"] if p.get("ledger_now") is not None else p["now"]


def _fill_price_gaps(ticks: Any, dep: Deployment, outputs: Path, marks: Any) -> Any:
    """`ticks` with the minutes it lacks taken from the other price records."""
    # Tech: over the span of the soak's capture and the markers, take each
    #       minute from the first source that has it: the soak's own capture
    #       (`ticks`), this deployment's `bars_cache_<slug>.csv`, the other
    #       `live_*` folders' captures, then the other bar caches.
    # Why:  the capture only exists while the deployment runs, so the line
    #       stopped at every downtime and plotly bridged it with a straight
    #       segment; fills booked while stopped (a flatten, a catch-up, an
    #       expiry settle, a replayed ledger) sat in empty space (2026-11-21:
    #       11-14 -> 11-19 on every chart). The other records are the same TXF
    #       market: a start backfills the bar cache with the venue's kbars over
    #       the downtime, and the other deployments capture the same feed. Own
    #       data always wins a minute, so a running soak's chart is unchanged.
    #       Reads only; the report still writes nothing under outputs/.
    import pandas as pd

    from .prices import capture_span, minute_series

    edges = []
    for frame, col in ((ticks, "timestamp"), (marks, "timestamp")):
        if frame is not None and not frame.empty:
            ts = pd.to_datetime(frame[col])
            edges += [ts.min(), ts.max()]
    if not edges:
        return ticks
    lo, hi = min(edges).floor("min"), max(edges)

    def cache(path: Path) -> Any:
        try:
            df = pd.read_csv(path, usecols=["timestamp", "price"])
        except (OSError, ValueError):
            return None
        df["timestamp"] = pd.to_datetime(df["timestamp"], format="mixed")
        return df[(df["timestamp"] >= lo) & (df["timestamp"] <= hi)]

    own = {Path(d).resolve() for d in _dirs(dep)}
    others = []
    for capture in sorted(outputs.glob("live_*/ticks.csv")):
        if capture.parent.resolve() in own:
            continue
        span = capture_span(capture)
        if span and span[0].floor("min") <= hi and span[1] >= lo:
            others.append(minute_series(capture))
    own_cache = outputs / f"bars_cache_{dep.slug}.csv"
    sources = [ticks, cache(own_cache), *others,
               *(cache(p) for p in sorted(outputs.glob("bars_cache_*.csv")) if p != own_cache)]
    frames = [f[["timestamp", "price"]].assign(_rank=i)
              for i, f in enumerate(sources) if f is not None and not f.empty]
    if not frames:
        return ticks
    merged = pd.concat(frames, ignore_index=True)
    merged["timestamp"] = pd.to_datetime(merged["timestamp"])
    merged = merged[(merged["timestamp"] >= lo) & (merged["timestamp"] <= hi)]
    merged = (merged.sort_values(["timestamp", "_rank"], kind="stable")
              .drop_duplicates("timestamp", keep="first"))
    return merged[["timestamp", "price"]].reset_index(drop=True)


def _held(delta: Any) -> str:
    # Why:  a hover label is read at a glance; "3d 14h" beats "3 days 14:02:00".
    mins = int(delta.total_seconds() // 60)
    d, h, m = mins // 1440, mins % 1440 // 60, mins % 60
    return f"{d}d {h}h" if d else f"{h}h {m}m"


def _round_trip_traces(trades: Any) -> List[Any]:
    """Two plotly line traces, winning and losing: each closed round trip as entry -> exit."""
    # Tech: number the round trips 1.. in exit order (section 6's table order),
    #       then draw the winners (net > 0, section 6's "wins") in green and the
    #       rest in red, each group one line trace with segments split by None;
    #       the hover names the number, side, prices, points, net and holding
    #       time. Lines only: the ends sit on the BUY/SELL markers.
    # Why:  a BUY can open or close a lot, so the markers alone did not say
    #       which fills made a trade. The user asked (2026-11-21) for each
    #       closed round trip, colored green/red for win/loss, with no end
    #       markers of its own (they overlapped the BUY/SELL ones). One trace per
    #       result keeps the legend to two toggles however many trades there are.
    import pandas as pd
    import plotly.graph_objects as go

    if trades is None or trades.empty:
        return []
    t = trades.sort_values("exit_ts", kind="stable").reset_index(drop=True)
    win = t["net_pnl_points"].astype(float) > 0
    out = []
    for name, color, rows in (("winning round trip", "#2ca02c", t[win]),
                              ("losing round trip", "#d62728", t[~win])):
        xs: List[Any] = []
        ys: List[Any] = []
        text: List[str] = []
        for i, r in rows.iterrows():
            entry, exit_ = pd.Timestamp(r["entry_ts"]), pd.Timestamp(r["exit_ts"])
            label = (f"#{i + 1} {r['side']} {float(r['entry_price']):,.0f} → {float(r['exit_price']):,.0f}"
                     f"<br>{float(r['pnl_points']):+,.0f} pts · net {float(r['net_pnl_points']):+,.1f}"
                     f" · held {_held(exit_ - entry)}")
            xs += [entry, exit_, None]
            ys += [float(r["entry_price"]), float(r["exit_price"]), None]
            text += [label, label, ""]
        if xs:
            out.append(go.Scatter(
                x=xs, y=ys, mode="lines", name=name, line=dict(color=color, width=2),
                hovertext=text, hoverinfo="text"))
    return out


def collect_performance(dep: Deployment, *, ledger_fills: List[Dict[str, str]] = (),
                        ledger_trades: List[Dict[str, Any]] = (),
                        ledger_only: bool = False,
                        outputs: Optional[Path] = None) -> Dict[str, Any]:
    """The per-run report's trading metrics and two charts, for one deployment.

    `ledger_fills` / `ledger_trades` are the soak's fills that only
    `fills_<slug>.csv` has and the round trips they close (`collect_transactions`);
    they join the run folder's, so the metrics and charts match section 6.
    With `ledger_only`, they are the whole record instead (`collect_run` then
    passes every ledger row and the round trips section 6 pairs from them) and
    the run folder's fills and trades are not read. `outputs`, when given,
    fills the price line's missing minutes (`_fill_price_gaps`).
    """
    # Tech: imported here, not at module level.
    # Why:  `reports` pulls matplotlib and plotly, and `metrics` pulls pandas;
    #       the rest of this module reads plain CSV and JSON, so the heavy
    #       imports stay with the one section that needs them.
    import pandas as pd

    from .. import reports
    from ..metrics import TradeRecord, trading_metrics
    from .prices import minute_series

    # Tech: trades and fills from the newest folder, read by the per-run report's
    #       own reader; `point_value` and `fee_rate` from params.json with the
    #       same TXF defaults `reports.generate_report` falls back to.
    # Why:  the newest folder's files already cover the whole soak (`--resume`
    #       replays its fills — see `collect_run`), and the same reader and the
    #       same defaults are what make these numbers the per-run report's
    #       numbers rather than a second implementation of them.
    trades = reports._read_artifact(dep.run_dir, "trades") if dep.run_dir else None
    fills = reports._read_artifact(dep.run_dir, "fills") if dep.run_dir else None
    # Tech: in `ledger_only` mode start from empty frames in the artifacts'
    #       columns, so only the ledger's fills and round trips go in below.
    # Why:  the newest folder's fills.csv is not the venue's record: a
    #       `--resume` whose ledger replay disagrees with the venue seeds ONE
    #       synthetic opening fill at the venue's average price, stamped at the
    #       restart (`live/cli.py`, `fills_synthesised`) — on 2026-11-21 night's
    #       chart drew a SELL @ 35765 at 03:30 against a market near 34000 — and
    #       a ledger replayed afterwards (2026-11-19, 11-21) no longer matches
    #       any run folder. The user's decision (2026-11-21): show the ledger.
    if ledger_only or dep.run_dir is None:
        trades = pd.DataFrame(columns=list(TradeRecord.__dataclass_fields__))
        fills = pd.DataFrame(columns=["timestamp", "side", "fill_price", "quantity", "fee"])
    # Tech: append the ledger-only fills and the round trips they close, in the
    #       artifacts' own columns, then re-sort by time.
    # Why:  a fill booked while the deployment was stopped (a flatten, a row
    #       added by hand) is in no run folder; without it the equity curve and
    #       the metrics would stop at the last trade the deployment wrote.
    if ledger_trades:
        extra = pd.DataFrame([{
            "entry_ts": pd.Timestamp(t["entry_ts"]), "exit_ts": pd.Timestamp(t["exit_ts"]),
            "side": t["side"], "entry_price": t["entry"], "exit_price": t["exit"],
            "pnl_points": t["points"], "fees_points": t["fees"], "net_pnl_points": t["net"],
            "session": classify_session(datetime.fromisoformat(t["exit_ts"])) or "",
            "bars_held": 0, "rolled": 0} for t in ledger_trades])
        trades = (extra if trades is None or trades.empty
                  else pd.concat([trades, extra], ignore_index=True))
        trades = trades.sort_values("exit_ts", ignore_index=True)
    if ledger_fills:
        extra = pd.DataFrame([{
            "timestamp": pd.Timestamp(f["timestamp"]), "side": f["side"],
            "fill_price": float(f["fill_price"]), "quantity": int(float(f["quantity"])),
            "fee": float(f["fee"])} for f in ledger_fills])
        fills = (extra if fills is None or fills.empty
                 else pd.concat([fills, extra], ignore_index=True))
        fills = fills.sort_values("timestamp", ignore_index=True)
    point_value = float(dep.params.get("point_value") or 200.0)
    fee_rate = float(dep.params.get("fee_rate") or 0.0002)
    m = trading_metrics([TradeRecord(**t) for t in trades.to_dict("records")])
    # Why:  NaN is not JSON; null renders as "—" like every other missing value.
    m = {k: None if isinstance(v, float) and math.isnan(v) else v for k, v in m.items()}

    # Tech: the price line is every soak folder's capture at one row a minute,
    #       through the helper the per-run report's price cache is built from.
    # Why:  `prices.soak_price_series` would also give this line, but it writes
    #       `prices_<slug>.csv`, and this report must never write anywhere but
    #       its own output. The soak's folders are the ones its fills came from.
    frames = [f for f in (minute_series(rd / "ticks.csv") for rd in _dirs(dep))
              if f is not None]
    ticks = pd.concat(frames).sort_values("timestamp", ignore_index=True) if frames else None

    if outputs is not None:
        ticks = _fill_price_gaps(ticks, dep, outputs, fills)

    # Tech: the two plotly figures, as JSON for `Plotly.newPlot` in the page.
    # Why:  the same functions the per-run report draws with, so the charts are
    #       identical to it; without plotly the section keeps its table.
    figs = {"equity": None, "price": None}
    if reports._HAS_PLOTLY:
        # Tech: one x range for both figures: from the earliest to the latest
        #       time either draws (price line, fills, round-trip entries and
        #       exits); every x axis of the equity figure (both panels) included.
        #       The equity curve is held flat to its end (`until`), so buy & hold
        #       runs from the first entry to it.
        # Why:  the equity curve spans first entry -> last exit and the price
        #       line its capture and markers, so the two charts, read one above
        #       the other, showed different dates (2026-11-21: day's PnL ended
        #       at 11-17, its prices ran to 11-21), and a deployment that stopped
        #       trading lost its buy-and-hold line (fullday, after 10-31). The
        #       user wants buy & hold from the first entry (2026-11-21).
        stamps = [pd.to_datetime(s, format="mixed") for s in (
            ticks["timestamp"] if ticks is not None and not ticks.empty else None,
            fills["timestamp"] if not fills.empty else None,
            trades["entry_ts"] if not trades.empty else None,
            trades["exit_ts"] if not trades.empty else None) if s is not None]
        span = [min(s.min() for s in stamps), max(s.max() for s in stamps)] if stamps else None
        equity = reports.plot_equity_drawdown_plotly(
            trades, ticks=ticks, fee_rate=fee_rate, point_value=point_value,
            until=span[1] if span else None)
        price = reports.plot_price_fills_plotly(fills, ticks)
        # Tech: the round trips go between the price line and the BUY/SELL
        #       markers, so the markers stay on top.
        # Why:  a marker is what a reader hovers for the fill's own time and
        #       price; the connectors explain which fills belong together.
        pairs = _round_trip_traces(trades)
        if pairs:
            n = len(price.data)
            price.add_traces(pairs)                  # plotly only reorders traces it holds
            price.data = price.data[:1] + price.data[n:] + price.data[1:n]
        if span:
            for fig in (equity, price):
                fig.update_xaxes(range=span)
        figs["equity"] = json.loads(equity.to_json())
        figs["price"] = json.loads(price.to_json())
    # Why:  pairs, not a dict — the page JSON is written with sorted keys, and the
    #       table should keep the per-run report's row order.
    return {"metrics": list(m.items()), "point_value": point_value, "figs": figs}


def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _sec(ts: str) -> str:
    # Why:  `orders.csv` writes `2026-10-15 19:33:00` and `fills.csv` adds
    #       nanoseconds; cut to the second as ISO text they compare correctly,
    #       and every browser's `Date` parses them (a space and nine fraction
    #       digits are not part of the format JavaScript guarantees).
    return ts[:19].replace(" ", "T")


def collect_transactions(orders: List[Dict[str, str]], fills: List[Dict[str, str]],
                         trades: List[Dict[str, str]],
                         mark: Optional[Dict[str, Any]] = None,
                         ledger_fills: List[Dict[str, str]] = (),
                         book: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
    """One deployment's transaction record: orders with outcomes, closed trades, open lot.

    `mark` is the newest bar (`timestamp`, `price`); the open lot is valued at it.
    `ledger_fills` are the soak's fills in `fills_<slug>.csv` after the run
    folder's last one (a flatten with the deployment stopped, a row added by
    hand): they close lots like any fill, and a round trip they close is added
    to the trades, since no `trades.csv` holds it.

    With `book` (every row of `fills_<slug>.csv`), the round trips, the open
    lot and the fees are the ledger's alone, paired FIFO from its first row;
    `fills` then only tell which orders filled, and `trades` and
    `ledger_fills` are not used.
    """
    def _fill(f: Dict[str, str], ledger: bool) -> Dict[str, Any]:
        return {"ts": _sec(f.get("timestamp", "")), "side": f.get("side", ""),
                "price": _num(f.get("fill_price")), "qty": int(_num(f.get("quantity")) or 0),
                "fee": _num(f.get("fee")), "ledger": ledger}
    # Tech: with `book`, the record is the ledger's rows (all flagged `ledger`,
    #       so every lot they close is booked below) and the orders are matched
    #       against the run folder's fills on their own.
    # Why:  the user's decision (2026-11-21): sections 5 and 6 show what the
    #       venue recorded, which is the ledger, even where a replay wrote it
    #       (the 2026-11-19 and 11-21 replays rewrote night/day/hybrid/fullday).
    #       The run folders keep what each live process saw, so they still say
    #       whether an order filled; a ledger row with no order behind it (a
    #       replay, a settle, a catch-up) is not a fault, so none is counted.
    if book is not None:
        fl = sorted((_fill(f, True) for f in book), key=lambda f: f["ts"])
        to_match = sorted((_fill(f, False) for f in fills), key=lambda f: f["ts"])
        trades = []
    else:
        fl = sorted([_fill(f, False) for f in fills] + [_fill(f, True) for f in ledger_fills],
                    key=lambda f: f["ts"])
        to_match = fl
    od = sorted(({"ts": _sec(o.get("timestamp", "")), "side": o.get("side", ""),
                  "intent": o.get("intent", ""), "limit": _num(o.get("limit_price")),
                  "qty": int(_num(o.get("quantity")) or 0)} for o in orders), key=lambda o: o["ts"])

    # Tech: each order takes the first unclaimed fill on its side at or after its
    #       own timestamp and before the next order's; an order with none is
    #       "no fill".
    # Why:  `orders.csv` and `fills.csv` share no order id — the venue's `ordno`
    #       lives only in the owner's log. The window is sound because a
    #       deployment holds at most `max_position` and sends its next order only
    #       after the last one filled or was cancelled (the owner cancels an
    #       unfilled limit after 15 min). An unmatched order is the one a reader
    #       most needs to see: on 2026-10-17 night's two closes were cancelled
    #       and its long stayed open.
    claimed: set = set()
    for i, o in enumerate(od):
        end = od[i + 1]["ts"] if i + 1 < len(od) else None
        hit = next((j for j, f in enumerate(to_match) if j not in claimed and not f["ledger"]
                    and f["side"] == o["side"] and f["ts"] >= o["ts"]
                    and (end is None or f["ts"] < end)), None)
        if hit is not None:
            claimed.add(hit)
            o.update(outcome="filled", fill_ts=to_match[hit]["ts"],
                     fill_price=to_match[hit]["price"])
        else:
            o.update(outcome="no fill", fill_ts=None, fill_price=None)

    # Tech: the open position is what FIFO matching of the fills leaves over.
    # Why:  `trades.csv` holds only closed round trips, so a held lot appears in
    #       no file as such; the fills are the one record that covers both.
    # Tech: a ledger fill that closes a lot also writes that round trip, with
    #       both fills' fees pro rata.
    # Why:  the run folder's `trades.csv` was written by the deployment, which
    #       never saw that fill; without it the realised P&L would stop short.
    lots: List[Dict[str, Any]] = []
    closed_by_ledger: List[Dict[str, Any]] = []
    for f in fl:
        sign, q = (1 if f["side"] == "BUY" else -1), f["qty"]
        unit_fee = (f["fee"] or 0.0) / f["qty"] if f["qty"] else 0.0
        while q and lots and lots[0]["sign"] != sign:
            take = min(q, lots[0]["qty"])
            if f["ledger"] and lots[0]["price"] is not None and f["price"] is not None:
                points = lots[0]["sign"] * (f["price"] - lots[0]["price"]) * take
                fees = (lots[0]["unit_fee"] + unit_fee) * take
                closed_by_ledger.append({
                    "entry_ts": lots[0]["ts"], "exit_ts": f["ts"],
                    "side": "LONG" if lots[0]["sign"] > 0 else "SHORT",
                    "entry": lots[0]["price"], "exit": f["price"], "points": points,
                    "fees": fees, "net": points - fees,
                    # the ledger IS the record in `book` mode: nothing to mark
                    **({} if book is not None else {"source": "ledger"})})
            lots[0]["qty"] -= take
            q -= take
            if not lots[0]["qty"]:
                lots.pop(0)
        if q:
            lots.append({"sign": sign, "qty": q, "price": f["price"], "ts": f["ts"],
                         "unit_fee": unit_fee})
    open_lots = [{"side": "LONG" if l["sign"] > 0 else "SHORT", "qty": l["qty"],
                  "entry": l["price"], "since": l["ts"]} for l in lots]

    # Tech: the open lots valued at the newest bar's price, in points, before
    #       fees; 0.0 when flat, None when a lot is held but no bar or entry
    #       price is known.
    # Why:  realised P&L alone hides a losing hold — on 2026-10-17 night's long
    #       could not be closed and showed only as "LONG 1 @ 47037". The fees
    #       stay out: the entry fee is already in "Fees on all fills", and the
    #       exit fee is not paid until the lot closes.
    mark_price = _num((mark or {}).get("price"))
    if not lots:
        unrealised: Optional[float] = 0.0
    elif mark_price is None or any(l["price"] is None for l in lots):
        unrealised = None
    else:
        unrealised = sum(l["sign"] * (mark_price - l["price"]) * l["qty"] for l in lots)

    tr = [{"entry_ts": _sec(t.get("entry_ts") or ""), "exit_ts": _sec(t.get("exit_ts") or ""), "side": t.get("side"),
           "entry": _num(t.get("entry_price")), "exit": _num(t.get("exit_price")),
           "points": _num(t.get("pnl_points")), "fees": _num(t.get("fees_points")),
           "net": _num(t.get("net_pnl_points"))} for t in trades] + closed_by_ledger
    n_ledger = 0 if book is not None else sum(f["ledger"] for f in fl)
    return {
        "orders": od, "fills": len(fl) - n_ledger, "ledger_fills": n_ledger,
        "basis": "ledger" if book is not None else "run",
        "trades": tr, "open": open_lots,
        "unfilled": sum(o["outcome"] != "filled" for o in od),
        # Tech: fills no order claimed. Never negative: a fill is claimed once.
        #       Not counted in `book` mode (see above).
        # Why:  zero means every fill is explained by an order. More means an
        #       order filled in parts, a fill added by hand (2026-10-06), or a
        #       fill landing after the next order's bar, which the matching
        #       window then misreads — each one a reason to read the files.
        "unmatched_fills": 0 if book is not None else len(fl) - n_ledger - len(claimed),
        "net_points": sum(t["net"] or 0.0 for t in tr),
        "unrealised_points": unrealised,
        "mark": {"ts": _sec(str(mark.get("timestamp") or "")), "price": mark_price}
                if mark_price is not None else None,
        "fees_points":sum(f["fee"] or 0.0 for f in fl),
        "wins": sum((t["net"] or 0) > 0 for t in tr),
    }


def collect_catchup(path: Path) -> Optional[Dict[str, Any]]:
    """`catchup_<slug>.csv` as round trips: the strategy's paper trades over downtime.

    None when the deployment has no record. The record is paired FIFO from flat,
    so it must start with the fill that opened any lot its first row closes
    (`catchup.record_gap` writes it; earlier records had it added by hand).
    """
    # Tech: sort the rows by time and pair them FIFO; a closing row writes one
    #       round trip with both fills' fees pro rata, whatever is left is open.
    # Why:  the record holds fills only, like the ledger, and nothing else knows
    #       which paper fill closed which: the replay folders behind it are not
    #       kept for every record (day's 2026-11-11 rows were written by hand).
    rows = sorted(({"ts": _sec(r.get("timestamp", "")), "side": r.get("side", ""),
                    "price": _num(r.get("fill_price")), "qty": int(_num(r.get("quantity")) or 0),
                    "fee": _num(r.get("fee")) or 0.0} for r in _rows(path)),
                  key=lambda f: f["ts"])
    if not rows:
        return None
    lots: List[Dict[str, Any]] = []
    trades: List[Dict[str, Any]] = []
    for f in rows:
        sign, q = (1 if f["side"] == "BUY" else -1), f["qty"]
        unit_fee = f["fee"] / f["qty"] if f["qty"] else 0.0
        while q and lots and lots[0]["sign"] != sign:
            take = min(q, lots[0]["qty"])
            points = lots[0]["sign"] * (f["price"] - lots[0]["price"]) * take
            fees = (lots[0]["unit_fee"] + unit_fee) * take
            trades.append({"entry_ts": lots[0]["ts"], "exit_ts": f["ts"],
                           "side": "LONG" if lots[0]["sign"] > 0 else "SHORT",
                           "entry": lots[0]["price"], "exit": f["price"], "points": points,
                           "fees": fees, "net": points - fees, "source": "catchup"})
            lots[0]["qty"] -= take
            q -= take
            if not lots[0]["qty"]:
                lots.pop(0)
        if q:
            lots.append({"sign": sign, "qty": q, "price": f["price"], "ts": f["ts"],
                         "unit_fee": unit_fee})
    return {"fills": len(rows), "first": rows[0]["ts"], "last": rows[-1]["ts"],
            "trades": trades,
            "open": [{"side": "LONG" if l["sign"] > 0 else "SHORT", "qty": l["qty"],
                      "entry": l["price"], "since": l["ts"]} for l in lots]}


def with_catchup(tx: Dict[str, Any], catchup: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """`tx` with the catch-up record's round trips in place of the venue's it covers."""
    # Tech: keep the venue round trips entered after the record's last row, put
    #       the record's paper round trips before them, and recount the realised
    #       P&L and the wins over that list.
    # Why:  the user's decision (2026-11-12): section 6's realised P&L follows
    #       the strategy, so the record replaces the venue trades of the same
    #       stretch — day's paper take-profit close (+8,580.9) instead of the
    #       flatten that closed the same short (+2,705.7). A venue trade entered
    #       after the record is the deployment trading again (the catch-up's own
    #       fill opens one), so it counts. The open lot, the orders and the fees
    #       stay the venue's: they describe the account.
    if not catchup:
        return tx
    kept = [t for t in tx["trades"] if (t.get("entry_ts") or "") > catchup["last"]]
    trades = catchup["trades"] + kept
    return {**tx, "trades": trades,
            "net_points": sum(t["net"] or 0.0 for t in trades),
            "wins": sum((t["net"] or 0) > 0 for t in trades),
            "catchup": {"fills": catchup["fills"], "first": catchup["first"],
                        "last": catchup["last"], "trades": len(catchup["trades"]),
                        "replaced": len(tx["trades"]) - len(kept)}}


def collect_run(dep: Deployment, outputs: Path, now: datetime) -> Dict[str, Any]:
    """Everything the report shows about one deployment, as plain JSON-able data."""
    params, d = dep.params, dep.run_dir
    dirs = list(_dirs(dep))
    package = params.get("strategy_package") or dep.slug
    # Tech: every run folder's session.jsonl, oldest first, each record tagged
    #       with the index of the folder it came from (`_run`).
    # Why:  the soak is all of its folders (`find_deployments`). `bar_idx`
    #       restarts at 0 in every folder, so a bar is identified by
    #       (folder, bar_idx), never by bar_idx alone.
    events = [{**e, "_run": i} for i, rd in enumerate(dirs)
              for e in _iter_jsonl(rd / "session.jsonl")]
    started = datetime.fromisoformat(dep.soak["started_at"])

    # ---- bars and sessions
    bars = [e for e in events if e.get("event") == "bar"]
    bar_minutes = {e["timestamp"][:16] for e in bars}
    by_sess: Dict[str, Dict[str, Any]] = {}
    for b in bars:
        s = session_of(datetime.fromisoformat(b["timestamp"]))
        if s is None:
            continue
        entry = by_sess.setdefault(s["label"], {**s, "bars": 0, "first": b["timestamp"]})
        entry["bars"] += 1
        entry["last"] = b["timestamp"]

    # ---- ticks
    ticks = {"total": 0, "volume": 0, "trial": 0, "first": None, "last": None,
             "codes": Counter(), "by_session": Counter(), "by_hour": Counter(),
             "lat": [], "max_gap": {}}
    tick_minutes = set()
    prev: Dict[str, datetime] = {}
    for rd in dirs:
        try:
            with open(rd / "ticks.csv", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        ts = datetime.fromisoformat(r["timestamp"])
                        rc = datetime.fromisoformat(r["received"])
                    except (KeyError, ValueError):
                        continue
                    ticks["total"] += 1
                    ticks["first"] = ticks["first"] or r["timestamp"]
                    ticks["last"] = r["timestamp"]
                    ticks["codes"][r.get("code", "")] += 1
                    ticks["volume"] += int(float(r.get("volume") or 0))
                    ticks["by_hour"][ts.strftime("%Y-%m-%dT%H:00")] += 1
                    ticks["lat"].append((rc - ts).total_seconds())
                    if r.get("simtrade") == "1":
                        ticks["trial"] += 1
                    s = session_of(ts)
                    key = s["label"] if s else "outside"
                    ticks["by_session"][key] += 1
                    if s:
                        tick_minutes.add(r["timestamp"][:16])
                        if key in prev:
                            gap = (ts - prev[key]).total_seconds()
                            ticks["max_gap"][key] = max(ticks["max_gap"].get(key, 0.0), gap)
                        prev[key] = ts
        except OSError:
            pass

    # Tech: per session, the minutes that had a trade but no bar.
    # Why:  a bar is only built for a minute with at least one print, so a bar
    #       count below 300/840 is normally a quiet market, not a loss. A minute
    #       the tick capture HAS but the bars do not is a real gap. Minutes at
    #       or after the newest bar are excluded — that bar may not be flushed yet.
    newest_bar = bars[-1]["timestamp"][:16] if bars else ""
    sessions = []
    for lab, s in sorted(by_sess.items(), key=lambda kv: kv[1]["start"]):
        lost = sorted(m for m in tick_minutes
                      if m < newest_bar and m not in bar_minutes
                      and s["start"] <= datetime.fromisoformat(m) < s["end"])
        sessions.append({
            "label": lab, "kind": s["kind"], "bars": s["bars"],
            "expected": MINUTES_PER_SESSION[s["kind"]],
            "first": s["first"], "last": s["last"],
            "start": s["start"].isoformat(), "end": s["end"].isoformat(),
            "complete": now >= s["end"], "lost_minutes": lost,
        })

    # ---- forecasts and decisions
    pkg = package_params(package)
    long_only = bool(pkg.get("long_only", False))
    buy, sell = params.get("buy_threshold"), params.get("sell_threshold")
    min_prob, horizon = params.get("min_prob"), params.get("horizon_bars") or 30
    # Tech: a routed package's per-session band and gate, `{"day": {...}, ...}`,
    #       read from its `<half>_` knobs; None for a single-strategy package.
    # Why:  hybrid's unprefixed band knobs are None, so every forecast read as
    #       inside the band. Each forecast is judged by the half of its own
    #       session. Read from the package like `long_only`, so a `--param` on
    #       a half knob is not reflected (`overridden` flags that run).
    halves = {h: {"buy": pkg.get(f"{h}_buy_threshold"),
                  "sell": pkg.get(f"{h}_sell_threshold"),
                  "min_prob": pkg.get(f"{h}_min_prob")}
              for h in ("day", "night") if f"{h}_buy_threshold" in pkg} or None
    # Tech: each bar's position in the soak's bar series, keyed (folder, bar_idx).
    # Why:  the realized return is the price `horizon` bars after the forecast's
    #       bar. Counting along the whole series rather than within one folder
    #       lets a forecast whose horizon crosses a restart still be scored: the
    #       bars after a restart are the next bars the model saw, the same splice
    #       the live context makes from the bar cache.
    bar_pos = {(b["_run"], b["bar_idx"]): i for i, b in enumerate(bars)}
    signals = {e["timestamp"]: e for e in events if e.get("event") == "signal"}
    rows, band_pass, prob_pass, hits, n_eval, abs_err = [], 0, 0, 0, 0, []
    vetoes: Counter = Counter()
    for e in (e for e in events if e.get("event") == "forecast"):
        p = e.get("payload", {})
        r, pu = p.get("predicted_return"), p.get("prob_up")
        if r is None:
            continue
        if halves:
            sess = classify_session(datetime.fromisoformat(e["timestamp"]))
            half = halves.get((sess or "").lower(), {})
            buy, sell, min_prob = half.get("buy"), half.get("sell"), half.get("min_prob")
        direction = "BUY" if buy is not None and r >= buy else (
            "SELL" if sell is not None and r <= sell else None)
        crossed = direction is not None
        # Tech: a crossed forecast passes min_prob when no gate is set, when the
        #       payload has no prob_up, or when its directional probability
        #       clears the gate.
        # Why:  `ThresholdEmitter._decide` skips the min_prob gate for a payload
        #       without prob_up (night's ridge logs none), so counting it as a
        #       failure reported every night forecast as failing and hid the
        #       trend-filter vetoes that held them.
        prob_ok = crossed and (min_prob is None or pu is None or (
            (pu if direction == "BUY" else 1 - pu) >= min_prob))
        band_pass += crossed
        prob_pass += prob_ok
        s = signals.get(e["timestamp"], {})
        # Tech: for a forecast that passed band and min_prob but whose logged
        #       signal is HOLD, name the emitter veto that held it: "trend" when
        #       the median path's midpoint sits on the signal's side of
        #       last_price (the path check passes), else "trend or path".
        # Why:  `ThresholdEmitter._decide` runs the trend filter, then the path
        #       check, and nothing else after min_prob. The path check is
        #       stateless, so the payload re-runs it exactly; the trend filter's
        #       price window holds warm-up samples that are never logged, so it
        #       is named only by elimination. When both checks fail, the trend
        #       filter, which runs first, may have been the one that blocked it.
        veto = None
        if prob_ok and s.get("direction") == "HOLD":
            path, last = p.get("median_path"), p.get("last_price")
            path_ok = (not path or last is None or len(path) < 2
                       or (path[len(path) // 2] >= last if direction == "BUY"
                           else path[len(path) // 2] <= last))
            veto = "trend" if path_ok else "trend or path"
            vetoes[veto] += 1
        # Tech: score at the forecast's own logged horizon, else the deployment's.
        # Why:  a hybrid with per-half horizons (horizon_bars None, 2026-11-26)
        #       has no single one; each forecast event carries its half's.
        h = e.get("horizon_bars") or horizon
        i = bar_pos.get((e["_run"], e["bar_idx"]))
        future = (bars[i + h]["price"]
                  if i is not None and i + h < len(bars) else None)
        last = p.get("last_price")
        realized = (future / last - 1) if (future and last) else None
        if realized is not None and r != 0 and realized != 0:
            n_eval += 1
            hits += (r > 0) == (realized > 0)
            if p.get("predicted_price") is not None:
                abs_err.append(abs(p["predicted_price"] - future))
        rows.append({"ts": e["timestamp"], "ret": r, "prob": pu, "realized": realized,
                     "sig": s.get("direction", "HOLD"), "crossed": crossed, "veto": veto})
    sig_counts = Counter(s.get("direction") for s in signals.values())
    # Tech: orders summed over every folder; fills and trades from the newest.
    # Why:  a `--resume` seeds the soak's earlier fills into the new run
    #       (`live/cli.py`, `fills_replayed`), so the newest folder's fills.csv
    #       and trades.csv already cover the whole soak and summing them would
    #       double-count. Orders are not replayed, so each folder holds only its own.
    orders = [r for rd in dirs for r in _rows(rd / "orders.csv")]
    fills, trades = ((_rows(d / f) if d is not None else [])
                     for f in ("fills.csv", "trades.csv"))
    # Tech: the fill ledger; this soak's rows dated after the folder's last fill.
    # Why:  a fill booked while the deployment was stopped (a flatten, §6.2; a
    #       hand-added row, §6.9) is in the ledger and in no run folder, so the
    #       transactions below would still show the lot it closed.
    ledger = _rows(outputs / f"fills_{dep.slug}.csv")
    last_fill = max((_sec(f.get("timestamp", "")) for f in fills), default="")
    ledger_later = [f for f in ledger if f.get("soak_id") == params.get("soak_id")
                    and _sec(f.get("timestamp", "")) > last_fill]

    # ---- positions: the deployment's view, the owner's, and the fill ledger's
    pos = [b.get("position", 0) for b in bars]
    # Tech: the signed net of every row in `fills_<slug>.csv`; None without one.
    # Why:  the ledger is what the owner seeds from, and it can be newer than
    #       the last bar: a flatten run with the deployments stopped (§6.2) or a
    #       row added by hand (§6.9) reaches the ledger and no bar. Summed over
    #       every epoch, exactly as the owner's seed (`ledger.per_deployment_nets`).
    ledger_now = (sum(int(r.get("quantity") or 0) * (1 if r.get("side") == "BUY" else -1)
                      for r in ledger) if ledger else None)
    owner_pos: Counter = Counter()
    owner_last = None
    for o in _iter_jsonl(outputs / f"events_{dep.slug}.jsonl"):
        if o.get("kind") == "position":
            owner_pos[o.get("signed_qty")] += 1
            owner_last = o.get("signed_qty")

    # ---- stability
    relogins = [e for e in events if e.get("event") == "relogin"]
    failed = [e for e in events if e.get("event") == "relogin_failed"]
    verified = [e for e in events if e.get("event") == "verified"]
    alerts = Counter(f'{a.get("severity")}:{a.get("kind")}' for a in events
                     if a.get("event") == "alert")
    warm = next((e for e in reversed(events) if e.get("event") == "warm_up"), {})
    hb = dep.restart.get("last_heartbeat")
    lat = ticks.pop("lat")
    # Tech: transactions first; their ledger-closed round trips feed performance.
    # Why:  sections 5 and 6 must count the same trades.
    # Tech: with a ledger, both sections are its rows (`book`); without one, the
    #       run folder's fills and trades plus the catch-up record, as before.
    # Why:  the user's decision (2026-11-21): sections 5 and 6 show what the
    #       venue recorded — the ledger, replayed rows included — over the
    #       ledger's whole history, not the soak, and no longer swap in
    #       `catchup_<slug>.csv` (which nothing then reads).
    if ledger:
        # Tech: the orders are matched against every folder's fills.csv, each
        #       fill once (same timestamp, side and price), not the newest's.
        # Why:  orders come from every folder, and a resume whose ledger replay
        #       is refused keeps only a synthetic fill in the new folder: on
        #       2026-11-21 all 11 of night's orders read "no fill" against it.
        seen, venue_fills = set(), []
        for f in (f for rd in dirs for f in _rows(rd / "fills.csv")):
            key = (_sec(f.get("timestamp", "")), f.get("side"), f.get("fill_price"))
            if key not in seen:
                seen.add(key)
                venue_fills.append(f)
        tx = collect_transactions(orders, venue_fills, [], bars[-1] if bars else None, book=ledger)
    else:
        tx = with_catchup(collect_transactions(orders, fills, trades, bars[-1] if bars else None,
                                               ledger_later),
                          collect_catchup(outputs / f"catchup_{dep.slug}.csv"))

    return {
        "slug": dep.slug, "package": package, "dir": d.name if d else None,
        "dirs": [x.name for x in dirs], "ledger_only": d is None,
        "started": started.isoformat(), "uptime_h": (now - started).total_seconds() / 3600,
        "heartbeat": hb,
        "heartbeat_age_s": max(0.0, (now - datetime.fromisoformat(hb)).total_seconds()) if hb else None,
        "params": {
            "sessions": params.get("sessions", []),
            "buy": None if halves else buy, "sell": None if halves else sell,
            "min_prob": None if halves else min_prob, "halves": halves, "horizon": horizon if params.get("horizon_bars", 30) is not None else "per-half", "stride": params.get("stride_bars"),
            "ctx": params.get("context_length"), "ckpt": params.get("checkpoint"),
            "max_position": params.get("max_position"), "long_only": long_only,
            "git": params.get("git_commit"), "dirty": params.get("git_dirty"),
            "strategy_sha": params.get("strategy_sha"),
            "package_sha_now": strategy_sha(package) if (PACKAGE_ROOT / "strategy" / package).is_dir() else None,
            "overridden": params.get("strategy_overridden"), "soak_id": params.get("soak_id"),
        },
        "warm_up": {k: warm.get(k) for k in ("bars", "first", "last", "emitter_primed")},
        "sessions": sessions,
        "bars": len(bars),
        "ticks": {**ticks, "codes": dict(ticks["codes"]), "by_session": dict(ticks["by_session"]),
                  "by_hour": sorted(ticks["by_hour"].items()),
                  "lat_med": _pct(lat, .5), "lat_p95": _pct(lat, .95), "lat_p99": _pct(lat, .99)},
        "decisions": {
            "forecasts": len(rows), "signals": dict(sig_counts),
            "nonhold": sum(v for k, v in sig_counts.items() if k != "HOLD"),
            "band_pass": band_pass, "prob_pass": prob_pass, "vetoes": dict(vetoes),
            "orders": len(orders), "fills": len(fills), "trades": len(trades),
            "pnl_points": sum(float(t.get("net_pnl_points") or 0) for t in trades),
            "hit": hits, "n_eval": n_eval,
            "mae_pts": statistics.mean(abs_err) if abs_err else None, "rows": rows,
        },
        "position": {
            "now": pos[-1] if pos else None, "values": sorted(set(pos)),
            "changes": sum(1 for a, b in zip(pos, pos[1:]) if a != b),
            "owner_events": sum(owner_pos.values()),
            "owner_values": {str(k): v for k, v in owner_pos.items()}, "owner_now": owner_last,
            "ledger_now": ledger_now,
        },
        # Sections 5 and 6 count the same trades: the ledger's, when there is one.
        "performance": collect_performance(
            dep, ledger_fills=ledger if ledger else ledger_later,
            ledger_trades=(tx["trades"] if ledger
                           else [t for t in tx["trades"] if t.get("source") == "ledger"]),
            ledger_only=bool(ledger), outputs=outputs),
        "transactions": tx,
        "stability": {
            "relogins": [e.get("when") for e in relogins],
            "relogin_failed": [{"when": e.get("wall"), "backoff": e.get("backoff_seconds")} for e in failed],
            "verified": len(verified),
            "token_age": [round(e["token_age_seconds"]) for e in verified if "token_age_seconds" in e],
            "alerts": dict(alerts),
            "feed": dict(Counter(e.get("verdict") for e in events if e.get("event") == "feed_check")),
            "consecutive_failures": dep.restart.get("consecutive_failures"),
            "backfills": dep.restart.get("backfills_today"),
            "retired": dep.soak.get("retired", []),
        },
    }


# --------------------------------------------------------------------------- shioaji.log

_LOG_LINE = re.compile(r"^\[pid:(\d+)\] (\S+?)Z\s+(\w+) (\S+): (.*)$")


def parse_shioaji_log(path: Path, pids: Iterable[int],
                      tz: Optional[tzinfo] = None) -> Dict[str, Dict[str, Any]]:
    # Tech: per PID, every "Stored new token" line (a successful login), every
    #       "performing new login" line (an attempt) and every ERROR line, with
    #       the UTC stamp converted to local time.
    # Why:  the owner prints only to its console, so the SDK's own log is the one
    #       record of its logins that survives; it is also the only place a
    #       deployment's login is visible from outside its session.jsonl.
    wanted = {str(p) for p in pids}
    out: Dict[str, Dict[str, Any]] = {p: {"logins": [], "attempts": 0, "errors": []} for p in wanted}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        m = _LOG_LINE.match(line)
        if not m or m.group(1) not in wanted:
            continue
        pid, stamp, level, _module, msg = m.groups()
        try:
            utc = datetime.fromisoformat(stamp[:26] + "+00:00")
        except ValueError:
            continue
        local = utc.astimezone(tz).replace(tzinfo=None).isoformat(timespec="seconds")
        if "performing new login" in msg:
            out[pid]["attempts"] += 1
        elif "Stored new token" in msg:
            out[pid]["logins"].append(local)
        elif level == "ERROR":
            out[pid]["errors"].append({"when": local, "msg": msg[:200]})
    return out


# --------------------------------------------------------------------------- hardware

def _powershell_json(script: str) -> Any:
    exe = shutil.which("pwsh") or shutil.which("powershell")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=60, check=True).stdout
        return json.loads(out) if out.strip() else None
    except (subprocess.SubprocessError, ValueError, OSError):
        return None


def read_hardware(pids: Iterable[int]) -> Dict[str, Any]:
    # Tech: one snapshot — per-PID dedicated/shared VRAM from the Windows
    #       `GPU Process Memory` counters, RAM/CPU from Get-Process, the card
    #       totals from nvidia-smi, and the system commit charge from CIM.
    # Why:  on a WDDM display GPU nvidia-smi reports per-process memory as N/A,
    #       so the OS counters are the only per-process source. Each probe
    #       degrades to None on its own, so a missing tool blanks one tile rather
    #       than failing the report.
    pids = [int(p) for p in pids]
    procs = None
    if pids:
        plist = ",".join(map(str, pids))
        procs = _powershell_json(rf"""
$d = (Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -ErrorAction SilentlyContinue).CounterSamples
$s = (Get-Counter '\GPU Process Memory(*)\Shared Usage' -ErrorAction SilentlyContinue).CounterSamples
@(foreach ($id in @({plist})) {{
  $pr = Get-Process -Id $id -ErrorAction SilentlyContinue
  if (-not $pr) {{ continue }}
  $dd = ($d | Where-Object {{ $_.InstanceName -match "pid_${{id}}_" }} | Measure-Object CookedValue -Sum).Sum
  $ss = ($s | Where-Object {{ $_.InstanceName -match "pid_${{id}}_" }} | Measure-Object CookedValue -Sum).Sum
  [pscustomobject]@{{pid=$id; ded=[math]::Round($dd/1MB,1); shr=[math]::Round($ss/1MB,1);
    ws=[math]::Round($pr.WorkingSet64/1MB); priv=[math]::Round($pr.PrivateMemorySize64/1MB);
    cpu=[math]::Round($pr.CPU); threads=$pr.Threads.Count; handles=$pr.HandleCount}}
}}) | ConvertTo-Json -Compress
""")
        if isinstance(procs, dict):
            procs = [procs]
    mem = _powershell_json(
        "$o=Get-CimInstance Win32_OperatingSystem; @{ram=$o.TotalVisibleMemorySize/1MB;"
        "ram_free=$o.FreePhysicalMemory/1MB; commit=$o.TotalVirtualMemorySize/1MB;"
        "commit_free=$o.FreeVirtualMemory/1MB; cpu=(Get-CimInstance Win32_Processor | "
        "Select-Object -First 1).Name.Trim()} | ConvertTo-Json -Compress")
    gpu = None
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            q = subprocess.run([smi, "--query-gpu=name,memory.used,memory.total,utilization.gpu,"
                                "temperature.gpu,power.draw,power.limit,driver_version",
                                "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=30, check=True)
            f = [x.strip() for x in q.stdout.strip().splitlines()[0].split(",")]
            gpu = {"name": f[0], "used": float(f[1]), "total": float(f[2]), "util": float(f[3]),
                   "temp": float(f[4]), "power": float(f[5]), "power_limit": float(f[6]),
                   "driver": f[7]}
        except (subprocess.SubprocessError, ValueError, IndexError, OSError):
            gpu = None
    return {"procs": procs or [], "gpu": gpu, "mem": mem}


# --------------------------------------------------------------------------- findings

def _dur(hours: float) -> str:
    return f"{int(hours // 24)}d {int(hours % 24)}h {int(round(hours * 60 % 60)):02d}m"


def _hhmm(iso: str) -> str:
    return iso[5:16].replace("T", " ")


def findings(data: Mapping[str, Any]) -> List[Dict[str, str]]:
    # Tech: the "Key findings" list — each item a fixed rule over the collected
    #       data, levelled ok / warn / info.
    # Why:  the page is meant to be regenerated unattended, so nothing in it may
    #       depend on someone's reading of the numbers. Every sentence here is a
    #       template filled from data; there is no free-form commentary.
    runs = data["runs"]
    if not runs:
        return [{"level": "warn", "html": "<b>No deployments found</b> under the outputs folder."}]
    out = []
    esc = html.escape
    names = {r["package"]: r["package"].capitalize() for r in runs}

    stopped = [r for r in runs if not r["running"]]
    stale = [r for r in runs if r["heartbeat_age_s"] is not None and r["heartbeat_age_s"] > HEARTBEAT_STALE_S]
    fails = [r for r in runs if (r["stability"]["consecutive_failures"] or 0) > 0]
    up = [r["uptime_h"] for r in runs]
    if stopped or stale or fails:
        bits = []
        if stopped:
            bits.append("no live process for " + ", ".join(names[r["package"]] for r in stopped))
        if stale:
            bits.append("stale heartbeat for " + ", ".join(
                f'{names[r["package"]]} ({r["heartbeat_age_s"] / 60:.0f} min)' for r in stale))
        if fails:
            bits.append("consecutive failures recorded for " + ", ".join(names[r["package"]] for r in fails))
        out.append({"level": "warn", "html": f"<b>Not every deployment is healthy:</b> {esc('; '.join(bits))}."})
    else:
        newest = max(r["heartbeat_age_s"] or 0 for r in runs)
        out.append({"level": "ok", "html":
                    f"<b>All {len(runs)} deployments are running with fresh heartbeats.</b> Up "
                    f"{_dur(min(up))}–{_dur(max(up))}; the oldest heartbeat is {newest:.0f} s old and "
                    f"no consecutive failures are recorded."})

    parts = []
    for r in runs:
        done = [s for s in r["sessions"] if s["complete"]]
        kinds = Counter(s["kind"].lower() for s in done)
        open_ = any(not s["complete"] for s in r["sessions"])
        parts.append(f'{names[r["package"]]} {len(done)} ('
                     + " + ".join(f"{v} {k}" for k, v in kinds.items()) + ")"
                     + (" + 1 open" if open_ else ""))
    out.append({"level": "ok", "html": "<b>Sessions passed:</b> " + esc(", ".join(parts)) + "."})

    lost = {r["package"]: sum(len(s["lost_minutes"]) for s in r["sessions"]) for r in runs}
    ticks = ", ".join(f'{names[r["package"]]} {r["ticks"]["total"]:,}' for r in runs)
    if any(lost.values()):
        out.append({"level": "warn", "html":
                    f"<b>Data gaps found.</b> Minutes with trades on the tape but no bar: "
                    + esc(", ".join(f"{names[k]} {v}" for k, v in lost.items() if v))
                    + f". Ticks received: {esc(ticks)}."})
    else:
        out.append({"level": "ok", "html":
                    f"<b>No data gaps.</b> Ticks received: {esc(ticks)}. Every minute that had a trade "
                    f"on the tape has a bar; sessions short of 300/840 bars are minutes with no trade."})

    dec = []
    for r in runs:
        d, n = r["decisions"], names[r["package"]]
        v = d["vetoes"]
        vetoed = f'{v.get("trend", 0)} vetoed by the trend filter'
        if v.get("trend or path"):
            vetoed += f', {v["trend or path"]} by the trend filter or path check'
        s = (f'{n}: {d["forecasts"]} forecasts, {d["band_pass"]} crossed the band, '
             f'{d["band_pass"] - d["prob_pass"]} failed min_prob, {vetoed}, '
             f'{d["nonhold"]} signals, {d["orders"]} orders')
        sells = d["signals"].get("SELL", 0)
        if r["params"]["long_only"] and sells and d["orders"] == 0:
            s += f' — long-only, so its {sells} SELL signal(s) while flat stood aside'
        dec.append(s + ".")
    total_orders = sum(r["decisions"]["orders"] for r in runs)
    out.append({"level": "info", "html": f"<b>{'No orders yet' if total_orders == 0 else f'{total_orders} orders placed'}.</b> "
                + esc(" ".join(dec))})

    hit = ", ".join(f'{names[r["package"]]} {r["decisions"]["hit"] / r["decisions"]["n_eval"]:.0%} '
                    f'({r["decisions"]["hit"]}/{r["decisions"]["n_eval"]})'
                    for r in runs if r["decisions"]["n_eval"])
    if hit:
        out.append({"level": "info", "html": f"<b>Forecast direction hit rate</b> (sign of the "
                    f"{runs[0]['params']['horizon']}-bar return, horizon finished): {esc(hit)}."})

    nonflat = [r for r in runs if any(v != 0 for v in r["position"]["values"])
               or any(k not in ("0", "None") for k in r["position"]["owner_values"])]
    out.append({"level": "info" if nonflat else "ok", "html":
                ("<b>Positions taken:</b> " + esc(", ".join(names[r["package"]] for r in nonflat))
                 + f". Now (fill ledger): " + esc(", ".join(f'{names[r["package"]]} {_now(r)}' for r in runs)) + "."
                 if nonflat else
                 "<b>Flat the whole time.</b> Every bar recorded position 0 and every owner position "
                 f"event reported 0 ({sum(r['position']['owner_events'] for r in runs):,} events).")})

    # Tech: warn when the ledger's net and the last bar's position differ.
    # Why:  the ledger is the newer record then (a flatten, a hand-added fill
    #       or a replayed ledger after the last bar); sections 5 and 6 are
    #       built from the ledger, so the last bar is the one that is stale.
    split = [r for r in runs if r["position"]["ledger_now"] is not None
             and r["position"]["now"] is not None
             and r["position"]["ledger_now"] != r["position"]["now"]]
    if split:
        out.append({"level": "warn", "html":
                    "<b>Fill ledger and last bar disagree:</b> "
                    + esc(", ".join(f'{names[r["package"]]} ledger {r["position"]["ledger_now"]:+d}, '
                                    f'last bar {r["position"]["now"]:+d}' for r in split))
                    + ". A fill reached the ledger after the deployment's last bar: a flatten run "
                      "with the deployments stopped (§6.2), a row added by hand (§6.9) or a "
                      "replayed ledger. \"Now\" above and sections 5 and 6 are the ledger."})

    unmatched = [r for r in runs if r["transactions"]["unmatched_fills"]]
    if unmatched:
        out.append({"level": "warn", "html":
                    "<b>Fill records that no order explains:</b> "
                    + esc(", ".join(f'{names[r["package"]]} {r["transactions"]["unmatched_fills"]} of '
                                    f'{r["transactions"]["fills"]}' for r in unmatched))
                    + ". An order filled in parts, a fill added to the ledger by hand, or a fill that "
                      "arrived after the next order's bar; compare fills.csv with orders.csv (§6)."})

    logins = data["logins"]
    procs = [("Owner", data["owner"]["pid"])] if data["owner"] else []
    procs += [(names[r["package"]], r["pid"]) for r in runs if r["pid"]]
    counts = ", ".join(f"{n} {len(logins.get(str(p), {}).get('logins', []))}" for n, p in procs)
    failed = [(names[r["package"]], f) for r in runs for f in r["stability"]["relogin_failed"]]
    errors = [(n, e) for n, p in procs for e in logins.get(str(p), {}).get("errors", [])]
    unverified = [names[r["package"]] for r in runs
                  if r["stability"]["verified"] < len(r["stability"]["relogins"])]
    text = f"<b>Logins</b> (successful, from shioaji.log): {esc(counts)}."
    if failed:
        text += " Failed re-login attempts: " + esc(", ".join(f"{n} at {_hhmm(f['when'])}" for n, f in failed)) + "."
    if unverified:
        text += " Re-login not confirmed by a later check: " + esc(", ".join(unverified)) + "."
    if errors:
        text += " SDK errors: " + esc(", ".join(f"{n} at {_hhmm(e['when'])}" for n, e in errors)) + "."
    if not (failed or unverified or errors):
        text += " Every re-login was confirmed and no SDK errors were logged."
    out.append({"level": "warn" if (failed or unverified or errors) else "ok", "html": text})

    hw = data["hardware"]
    gpu, mem = hw.get("gpu"), hw.get("mem")
    if gpu:
        frac = gpu["used"] / gpu["total"]
        sim = sum(p["ded"] for p in hw["procs"] if p["pid"] in {r["pid"] for r in runs})
        text = (f"<b>VRAM {frac:.0%} used</b> ({gpu['used'] / 1024:.1f} of {gpu['total'] / 1024:.1f} GiB); "
                f"the deployments hold {sim / 1024:.1f} GiB and {(gpu['total'] - gpu['used']) / 1024:.1f} GiB is free.")
        level = "warn" if frac >= VRAM_WARN else "ok"
        if mem:
            cfrac = (mem["commit"] - mem["commit_free"]) / mem["commit"]
            text += f" System commit {cfrac:.0%} ({mem['commit'] - mem['commit_free']:.0f} of {mem['commit']:.0f} GiB)."
            if cfrac >= COMMIT_WARN:
                level = "warn"
        if level == "warn":
            text += f" Above the {VRAM_WARN:.0%} VRAM / {COMMIT_WARN:.0%} commit warning line."
        out.append({"level": level, "html": text})
    else:
        out.append({"level": "info", "html": "<b>Hardware snapshot unavailable</b> (nvidia-smi not found)."})
    return out


def attribute_fatal(fatal: List[Dict[str, Any]], runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    # Tech: each `fatal.jsonl` entry, tagged with the retired soak whose lifetime
    #       contains it, else left unattributed.
    # Why:  `fatal.jsonl` is shared by every deployment and carries no slug, so
    #       "which run crashed" can only be recovered from the soak epochs'
    #       timing; when the timing does not settle it, saying so beats a guess.
    out = []
    for f in fatal:
        when = f.get("when", "")
        tag = None
        for r in runs:
            for old in r["stability"]["retired"]:
                if old.get("started_at", "") <= when <= old.get("retired_at", ""):
                    tag = (f'{r["package"]}: soak {old["soak_id"]}, '
                           f'replaced at {old["retired_at"][:19].replace("T", " ")}')
        out.append({"when": when[:19], "kind": f.get("kind"), "message": f.get("message", "")[:400],
                    "attributed": tag})
    return out


# --------------------------------------------------------------------------- assembly

def collect(outputs: Path, log: Path, now: datetime, *,
            processes: Optional[List[Proc]] = None,
            hardware: Optional[Dict[str, Any]] = None,
            tz: Optional[tzinfo] = None) -> Dict[str, Any]:
    """Collect every input into one dict. `processes`/`hardware` are injectable for tests."""
    found = find_processes(list_processes() if processes is None else processes)
    runs = []
    for dep in find_deployments(outputs):
        r = collect_run(dep, outputs, now)
        proc = found["deployments"].get(r["package"])
        r["pid"] = proc.pid if proc else None
        r["running"] = proc is not None
        runs.append(r)
    runs.sort(key=lambda r: (KNOWN_ORDER.index(r["package"]) if r["package"] in KNOWN_ORDER
                             else len(KNOWN_ORDER), r["package"]))
    owner = found["owner"]
    pids = [r["pid"] for r in runs if r["pid"]] + ([owner.pid] if owner else [])
    data = {
        "generated": now.isoformat(timespec="seconds"),
        "outputs": str(outputs),
        "session_hours": {"day_open": DAY_OPEN.strftime("%H:%M"), "day_close": DAY_CLOSE.strftime("%H:%M"),
                          "night_open": NIGHT_OPEN.strftime("%H:%M"), "night_close": NIGHT_CLOSE.strftime("%H:%M")},
        "runs": runs,
        "owner": {"pid": owner.pid, "started": owner.created} if owner else None,
        "logins": parse_shioaji_log(log, pids, tz),
        "hardware": read_hardware(pids) if hardware is None else hardware,
    }
    data["fatal"] = attribute_fatal(list(_iter_jsonl(outputs / "fatal.jsonl")), runs)
    data["findings"] = findings(data)
    return data


def render(data: Mapping[str, Any], template: Path = TEMPLATE) -> str:
    # Tech: substitute the data, as JSON with `</` escaped, into the template.
    # Why:  the page must open offline from a file share, so it carries its data
    #       and code inline; escaping `</` stops a log message containing
    #       `</script>` from ending the script block early.
    payload = json.dumps(data, default=str, sort_keys=True).replace("</", "<\\/")
    # Tech: plotly.js goes in inline, once, before the data; empty without plotly.
    # Why:  the same offline rule — a CDN link would leave the performance charts
    #       blank on a machine without internet. Substituted first so a data
    #       string that happens to contain the placeholder is never expanded.
    try:
        from plotly.offline import get_plotlyjs
        plotly_js = get_plotlyjs()
    except ImportError:
        plotly_js = ""
    page = template.read_text(encoding="utf-8").replace("__PLOTLY_JS__", plotly_js)
    return page.replace("__STATUS_DATA__", payload)


def default_output(now: datetime, root: Optional[Path] = None) -> Path:
    # Tech: `simtrade_status_report_<YYYYMMDD_HHMMSS>.html` at the repo root,
    #       stamped with the report time.
    # Why:  one fixed name meant every run overwrote the last, so a page could
    #       not be compared with an earlier one. The stamp is the report time
    #       rather than the wall clock, so `--now` gives the same name as well as
    #       the same page, and the names sort in time order.
    return (root or REPO_ROOT) / f"simtrade_status_report_{now:%Y%m%d_%H%M%S}.html"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--outputs", type=Path, default=REPO_ROOT / "outputs",
                    help="folder holding the run folders and soak_epoch_<slug>.json (default: outputs/)")
    ap.add_argument("--log", type=Path, default=REPO_ROOT / "shioaji.log",
                    help="the shioaji SDK log (default: shioaji.log at the repo root)")
    ap.add_argument("--output", type=Path, default=None,
                    help="where to write the HTML (default: simtrade_status_report_<YYYYMMDD_HHMMSS>.html "
                         "at the repo root, stamped with the report time)")
    ap.add_argument("--json", type=Path, default=None, help="also write the collected data as JSON")
    ap.add_argument("--now", type=datetime.fromisoformat, default=None,
                    help="report time (ISO, local); default now. Fixes uptime/ages for a reproducible build")
    args = ap.parse_args(argv)

    now = args.now or datetime.now().replace(microsecond=0)
    output = args.output or default_output(now)
    data = collect(args.outputs, args.log, now)
    output.write_text(render(data), encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps(data, default=str, indent=1, sort_keys=True), encoding="utf-8")
    for f in data["findings"]:
        mark = {"ok": "ok  ", "warn": "WARN", "info": "info"}[f["level"]]
        print(f"[{mark}] {re.sub(r'<[^>]+>', '', html.unescape(f['html']))}")
    print(f"\nreport: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
