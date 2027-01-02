"""live/status_report.py — collection rules on a synthetic outputs folder.

GPU-free and process-free: processes and hardware are injected, so nothing here
touches a running soak.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from forecast_eval.live import status_report as sr
from forecast_eval.metrics import trading_metrics
from forecast_eval.live.status_report import Proc

NOW = datetime(2026, 10, 1, 18, 30, 0)
UTC = timezone.utc
HW = {"procs": [{"pid": 300, "ded": 8000.0, "shr": 0.0, "ws": 400, "priv": 14000, "cpu": 60,
                 "threads": 10, "handles": 100}],
      "gpu": {"name": "GPU", "used": 30000.0, "total": 32000.0, "util": 0.0, "temp": 50.0,
              "power": 50.0, "power_limit": 500.0, "driver": "1"},
      "mem": {"ram": 128.0, "ram_free": 64.0, "commit": 130.0, "commit_free": 60.0, "cpu": "CPU"}}
# The headers `logging_io.write_fills` / `write_trades` produce.
FILLS_HEAD = "timestamp,side,fill_price,quantity,fee"
TRADES_HEAD = ("entry_ts,exit_ts,side,entry_price,exit_price,pnl_points,fees_points,"
               "net_pnl_points,session,bars_held,rolled")


def _procs():
    cmd = "python -m forecast_eval.live.cli --strategy night --broker client"
    own = "python -m forecast_eval.live.owner_cli --out outputs"
    return [Proc(100, 1, None, "uv run --no-sync " + cmd), Proc(200, 100, None, cmd),
            Proc(300, 200, None, cmd), Proc(400, 1, None, own), Proc(401, 400, None, own)]


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _outputs(tmp_path):
    out = tmp_path / "outputs"
    run = out / "live_night_20260930_080000"
    run.mkdir(parents=True)
    soak = "soak_20260930_080000_000000"
    (out / "soak_epoch_night.json").write_text(json.dumps(
        {"soak_id": soak, "started_at": "2026-09-30T08:00:00", "retired": [
            {"soak_id": "soak_old", "started_at": "2026-09-30T07:50:00",
             "retired_at": "2026-09-30T08:00:00"}]}))
    (out / "live_restart_night.json").write_text(json.dumps(
        {"consecutive_failures": 0, "backfills_today": 1, "last_heartbeat": "2026-10-01T18:29:50"}))
    (run / "params.json").write_text(json.dumps({
        "soak_id": soak, "strategy_package": "night", "sessions": ["NIGHT"],
        "buy_threshold": 0.001, "sell_threshold": -0.001, "min_prob": 0.6,
        "horizon_bars": 2, "stride_bars": 2, "context_length": 10, "checkpoint": "x/y",
        "max_position": 1, "git_commit": "abc", "git_dirty": False, "strategy_sha": "s"}))
    # Night session that opened 09-30: bars at 15:00..15:03 and 00:01 (next calendar
    # day, same session). 15:02 has a trade in ticks.csv but no bar — a lost minute.
    bar_ts = ["2026-09-30T15:00:00", "2026-09-30T15:01:00", "2026-09-30T15:03:00",
              "2026-09-30T15:04:00", "2026-10-01T00:01:00"]
    prices = [100.0, 101.0, 102.0, 99.0, 98.0]
    events = [{"event": "warm_up", "bars": 50, "first": "a", "last": "b", "emitter_primed": 4}]
    events += [{"event": "bar", "bar_idx": i, "timestamp": t, "price": p, "position": 0}
               for i, (t, p) in enumerate(zip(bar_ts, prices))]
    # forecast 0: up 0.5 %, realised +2 % (hit), crossed, prob ok -> BUY emitted
    # forecast 2: down 0.2 %, realised -3.9 % (hit), crossed, prob 0.5 fails min_prob
    events += [
        {"event": "forecast", "bar_idx": 0, "timestamp": bar_ts[0], "payload": {
            "predicted_return": 0.005, "prob_up": 0.8, "last_price": 100.0, "predicted_price": 100.5}},
        {"event": "signal", "timestamp": bar_ts[0], "direction": "BUY"},
        {"event": "forecast", "bar_idx": 2, "timestamp": bar_ts[2], "payload": {
            "predicted_return": -0.002, "prob_up": 0.5, "last_price": 102.0, "predicted_price": 101.8}},
        {"event": "signal", "timestamp": bar_ts[2], "direction": "HOLD"},
        {"event": "relogin", "when": "2026-10-01T14:55:00"},
        {"event": "relogin_failed", "wall": "2026-10-01T08:40:30", "backoff_seconds": 60.0},
        {"event": "verified", "token_age_seconds": 240.2},
        {"event": "feed_check", "verdict": "quiet"},
    ]
    _write_jsonl(run / "session.jsonl", events)
    (run / "session.jsonl").open("a", encoding="utf-8").write('{"truncated": ')  # mid-write line
    ticks = ["timestamp,received,code,price,volume,simtrade",
             "2026-09-30T14:59:00,2026-09-30T14:59:01,TXF,100,1,1"]
    for m in ("15:00:10", "15:01:10", "15:02:30", "15:03:10", "15:04:10"):
        ticks.append(f"2026-09-30T{m},2026-09-30T{m}.500000,TXF,100,2,0")
    (run / "ticks.csv").write_text("\n".join(ticks) + "\n", encoding="utf-8")
    for name, head in (("orders.csv", "timestamp,side"), ("fills.csv", FILLS_HEAD),
                       ("trades.csv", TRADES_HEAD)):
        (run / name).write_text(head + "\n", encoding="utf-8")
    _write_jsonl(out / "events_night.jsonl", [{"kind": "position", "signed_qty": 0}] * 3)
    _write_jsonl(out / "fatal.jsonl", [{"kind": "crashed", "when": "2026-09-30T07:55:00", "message": "boom"}])
    log = tmp_path / "shioaji.log"
    log.write_text(
        "[pid:300] 2026-09-30T00:00:01.000000Z  INFO shioaji::auth: Stored new token in slot 1\n"
        "[pid:300] 2026-09-30T06:55:00.000000Z  INFO shioaji::auth: No cached token available, performing new login\n"
        "[pid:300] 2026-09-30T06:55:01.000000Z  INFO shioaji::auth: Stored new token in slot 1\n"
        "[pid:401] 2026-09-30T00:00:00.000000Z ERROR rsolace::solclient: send msg to channel error: ReceiveClosed\n"
        "[pid:999] 2026-09-30T00:00:02.000000Z  INFO shioaji::auth: Stored new token in slot 2\n",
        encoding="utf-8")
    return out, log


def test_find_processes_takes_the_leaf_of_the_uv_chain():
    found = sr.find_processes(_procs())
    assert found["deployments"]["night"].pid == 300
    assert found["owner"].pid == 401


def test_session_of_labels_a_night_session_by_the_date_it_opened():
    assert sr.session_of(datetime(2026, 10, 1, 2, 0))["label"] == "NIGHT 09-30"
    assert sr.session_of(datetime(2026, 10, 1, 9, 0))["label"] == "DAY 10-01"
    assert sr.session_of(datetime(2026, 10, 1, 14, 0)) is None


def _fake_packages(tmp_path, monkeypatch):
    # The real packages differ by branch (night gained `long_only` on simtrade_0929),
    # so the tests read a fixture package tree instead.
    root = tmp_path / "pkg"
    for name, body in (("night", '{"buy_threshold": 0.001, "long_only": True}'),
                       ("day", '{"buy_threshold": 0.001, "max_aggression_ticks": None}')):
        (root / "strategy" / name).mkdir(parents=True)
        (root / "strategy" / name / "wiring.py").write_text(
            "import torch  # never imported by the report\n"
            "from typing import Any, Dict\n"
            f"PARAMS: Dict[str, Any] = {body}\n", encoding="utf-8")
    monkeypatch.setattr(sr, "PACKAGE_ROOT", root)


def test_package_params_reads_the_literal_without_importing(tmp_path, monkeypatch):
    _fake_packages(tmp_path, monkeypatch)
    assert sr.package_params("night").get("long_only") is True
    assert sr.package_params("day") == {"buy_threshold": 0.001, "max_aggression_ticks": None}
    assert sr.package_params("missing") == {}


def test_collect_counts_sessions_ticks_decisions_and_logins(tmp_path, monkeypatch):
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    (r,) = data["runs"]
    assert r["running"] and r["pid"] == 300
    assert r["params"]["long_only"] is True                 # from the fixture wiring.py
    (s,) = r["sessions"]
    assert s["label"] == "NIGHT 09-30" and s["bars"] == 5 and s["complete"]
    assert s["lost_minutes"] == ["2026-09-30T15:02"]        # trade on tape, no bar
    assert r["ticks"]["total"] == 6 and r["ticks"]["trial"] == 1
    assert r["ticks"]["by_session"] == {"outside": 1, "NIGHT 09-30": 5}
    d = r["decisions"]
    assert (d["forecasts"], d["band_pass"], d["prob_pass"], d["nonhold"]) == (2, 2, 1, 1)
    assert (d["hit"], d["n_eval"]) == (2, 2)
    assert r["position"]["owner_events"] == 3 and r["position"]["changes"] == 0
    assert data["logins"]["300"]["logins"] == ["2026-09-30T00:00:01", "2026-09-30T06:55:01"]
    assert data["logins"]["300"]["attempts"] == 1
    assert len(data["logins"]["401"]["errors"]) == 1
    assert "999" not in data["logins"]                      # a PID that is not running
    assert data["fatal"][0]["attributed"].startswith("night: soak soak_old")


def _resumed(out):
    """A `--resume` restart: a second run folder under the same soak id.

    The new folder starts its own `bar_idx` at 0, re-seeds the soak's fills
    (the ledger replay), and has no orders of its own yet."""
    old = out / "live_night_20260930_080000"
    new = out / "live_night_20261001_090000"
    new.mkdir()
    (new / "params.json").write_text((old / "params.json").read_text())
    # the old folder: one order and its fill, plus a forecast on its LAST bar,
    # whose 2-bar horizon can only be scored from the new folder's bars
    (old / "orders.csv").write_text("timestamp,side\n2026-09-30T15:01:00,BUY\n", encoding="utf-8")
    (old / "fills.csv").write_text(f"{FILLS_HEAD}\n2026-09-30T15:01:05,BUY,100,1,0.02\n", encoding="utf-8")
    with (old / "session.jsonl").open("a", encoding="utf-8") as f:
        f.write("\n" + json.dumps({"event": "forecast", "bar_idx": 4, "timestamp": "2026-10-01T00:01:00",
                                   "payload": {"predicted_return": -0.003, "prob_up": 0.1,
                                               "last_price": 98.0, "predicted_price": 97.7}}) + "\n")
    _write_jsonl(new / "session.jsonl", [
        {"event": "warm_up", "bars": 77, "first": "c", "last": "d", "emitter_primed": 5},
        {"event": "bar", "bar_idx": 0, "timestamp": "2026-10-01T15:00:00", "price": 97.0, "position": 0},
        {"event": "bar", "bar_idx": 1, "timestamp": "2026-10-01T15:01:00", "price": 96.0, "position": 0},
    ])
    (new / "ticks.csv").write_text(
        "timestamp,received,code,price,volume,simtrade\n"
        "2026-10-01T15:00:10,2026-10-01T15:00:10.500000,TXF,97,1,0\n", encoding="utf-8")
    (new / "orders.csv").write_text("timestamp,side\n", encoding="utf-8")
    (new / "fills.csv").write_text(f"{FILLS_HEAD}\n2026-09-30T15:01:05,BUY,100,1,0.02\n", encoding="utf-8")
    (new / "trades.csv").write_text(TRADES_HEAD + "\n", encoding="utf-8")
    return old, new


def test_collect_covers_every_run_folder_of_the_soak(tmp_path, monkeypatch):
    """MEASURED 2026-10-03: after a weekend `--resume` the page showed 0
    forecasts, because it read only the newest folder; 453 were on disk."""
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    old, new = _resumed(out)
    (dep,) = sr.find_deployments(out)
    assert dep.run_dir == new and dep.run_dirs == (old, new)
    (r,) = sr.collect(out, log, NOW + timedelta(days=1), processes=_procs(), hardware=HW, tz=UTC)["runs"]
    assert r["dir"] == new.name and r["dirs"] == [old.name, new.name]
    assert [s["label"] for s in r["sessions"]] == ["NIGHT 09-30", "NIGHT 10-01"]
    assert r["bars"] == 7 and r["ticks"]["total"] == 7
    d = r["decisions"]
    assert d["forecasts"] == 3                      # all from the old folder
    assert len(d["rows"]) == 3
    assert d["orders"] == 1                         # summed: 1 old + 0 new
    assert d["fills"] == 1                          # newest only: it holds the replay
    assert r["warm_up"]["emitter_primed"] == 5      # the newest run's warm-up


def test_a_forecast_whose_horizon_crosses_a_restart_is_still_scored(tmp_path, monkeypatch):
    """`bar_idx` restarts at 0 per folder: the old folder's bar 4 + 2 must land
    on the new folder's bar 1 (96.0), not on the old folder's missing bar 6 or
    on the new folder's bar_idx 6."""
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    _resumed(out)
    (r,) = sr.collect(out, log, NOW + timedelta(days=1), processes=_procs(), hardware=HW, tz=UTC)["runs"]
    last = r["decisions"]["rows"][-1]
    assert last["ts"] == "2026-10-01T00:01:00"
    assert abs(last["realized"] - (96.0 / 98.0 - 1)) < 1e-12
    assert (r["decisions"]["hit"], r["decisions"]["n_eval"]) == (3, 3)


def test_a_hold_past_band_and_min_prob_names_its_veto(tmp_path, monkeypatch):
    """The emitter's only gates after min_prob are the trend filter, then the
    path check. A HOLD whose median path agrees with the signal is the trend
    filter's; one whose path disagrees could be either, so it says so. An
    emitted signal and a min_prob failure carry no veto."""
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    sell = {"predicted_return": -0.005, "prob_up": 0.1, "last_price": 99.0}
    _write_jsonl(run / "session.jsonl", [
        json.loads(l) for l in (run / "session.jsonl").read_text(encoding="utf-8").splitlines()
        if not l.startswith('{"truncated"')] + [
        {"event": "forecast", "bar_idx": 3, "timestamp": "2026-09-30T15:04:00",
         "payload": {**sell, "median_path": [99.0, 98.0, 97.0]}},       # path agrees
        {"event": "signal", "timestamp": "2026-09-30T15:04:00", "direction": "HOLD"},
        {"event": "forecast", "bar_idx": 4, "timestamp": "2026-10-01T00:01:00",
         "payload": {**sell, "median_path": [99.0, 100.0, 97.0]}},      # path disagrees
        {"event": "signal", "timestamp": "2026-10-01T00:01:00", "direction": "HOLD"},
    ])
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    d = data["runs"][0]["decisions"]
    assert [f["veto"] for f in d["rows"]] == [None, None, "trend", "trend or path"]
    assert d["vetoes"] == {"trend": 1, "trend or path": 1}
    text = " ".join(f["html"] for f in sr.findings(data))
    assert "1 vetoed by the trend filter, 1 by the trend filter or path check" in text


def test_a_forecast_without_prob_up_passes_min_prob(tmp_path, monkeypatch):
    """The emitter skips min_prob for a payload with no prob_up (night's ridge
    logs none, and no median_path either), so such a forecast is not a min_prob
    failure, and its HOLD is the trend filter's veto."""
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    sell = {"predicted_return": -0.005, "last_price": 99.0}
    _write_jsonl(run / "session.jsonl", [
        json.loads(l) for l in (run / "session.jsonl").read_text(encoding="utf-8").splitlines()
        if not l.startswith('{"truncated"')] + [
        {"event": "forecast", "bar_idx": 3, "timestamp": "2026-09-30T15:04:00", "payload": sell},
        {"event": "signal", "timestamp": "2026-09-30T15:04:00", "direction": "HOLD"},
        {"event": "forecast", "bar_idx": 4, "timestamp": "2026-10-01T00:01:00", "payload": sell},
        {"event": "signal", "timestamp": "2026-10-01T00:01:00", "direction": "SELL"},
    ])
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    d = data["runs"][0]["decisions"]
    assert (d["band_pass"], d["prob_pass"]) == (4, 3)   # only the fixture's prob 0.5 fails
    assert [f["veto"] for f in d["rows"]] == [None, None, "trend", None]
    assert d["vetoes"] == {"trend": 1}
    text = " ".join(f["html"] for f in sr.findings(data))
    assert "4 crossed the band, 1 failed min_prob, 1 vetoed by the trend filter" in text


def test_performance_is_the_per_run_reports_metrics_and_charts(tmp_path):
    """The table is `metrics.trading_metrics` over trades.csv, in its own key
    order; the charts are the per-run report's plotly figures, drawn against the
    soak's capture; and nothing is written under outputs/ — the soak price
    cache belongs to the live process."""
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    (run / "trades.csv").write_text(
        TRADES_HEAD + "\n"
        "2026-09-30T15:00:30,2026-09-30T15:01:30,LONG,100,103,3,0.04,2.96,NIGHT,1,0\n"
        "2026-09-30T15:03:30,2026-09-30T15:04:30,SHORT,102,103,-1,0.04,-1.04,NIGHT,1,0\n",
        encoding="utf-8")
    (run / "fills.csv").write_text(
        FILLS_HEAD + "\n2026-09-30T15:00:30,BUY,100,1,0.02\n2026-09-30T15:01:30,SELL,103,1,0.02\n"
        "2026-09-30T15:03:30,SELL,102,1,0.02\n2026-09-30T15:04:30,BUY,103,1,0.02\n", encoding="utf-8")
    before = sorted(str(p) for p in out.rglob("*"))
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    assert sorted(str(p) for p in out.rglob("*")) == before
    perf = data["runs"][0]["performance"]
    assert [k for k, _ in perf["metrics"]] == list(trading_metrics([]))
    m = dict(perf["metrics"])
    assert m["n_trades"] == 2 and m["net_pnl_points"] == pytest.approx(1.92)
    assert m["hit_rate"] == 0.5 and m["max_drawdown_points"] == pytest.approx(-1.04)
    assert perf["point_value"] == 200.0                     # the per-run report's TXF default
    assert "strategy" in {t["name"] for t in perf["figs"]["equity"]["data"]}
    assert [t["name"] for t in perf["figs"]["price"]["data"]] == [
        "price", "winning round trip", "losing round trip", "BUY", "SELL"]


def test_performance_without_trades_is_valid_json(tmp_path):
    """No round trip leaves the ratios undefined; they must reach the page as
    null, since NaN is not JSON."""
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    m = dict(data["runs"][0]["performance"]["metrics"])
    assert m["n_trades"] == 0 and m["hit_rate"] is None
    json.dumps(data, default=str, allow_nan=False)


def test_findings_flag_gaps_failed_relogins_and_vram(tmp_path):
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    text = {f["html"].split("</b>")[0]: f["level"] for f in data["findings"]}
    assert text["<b>Data gaps found."] == "warn"
    assert any(k.startswith("<b>VRAM 94% used") and v == "warn" for k, v in text.items())
    assert any(k.startswith("<b>Logins") and v == "warn" for k, v in text.items())


def test_a_deployment_without_a_process_is_reported_stopped(tmp_path):
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=[], hardware=HW, tz=UTC)
    assert data["runs"][0]["running"] is False and data["owner"] is None
    assert data["findings"][0]["level"] == "warn"


def test_render_is_deterministic_and_escapes_script_end(tmp_path):
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    data["fatal"][0]["message"] = "</script><b>x"
    a, b = sr.render(data), sr.render(json.loads(json.dumps(data, default=str)))
    assert a == b
    assert "__STATUS_DATA__" not in a and "__PLOTLY_JS__" not in a
    assert a.count("</script>") == 2                # plotly.js + the page's own script


def test_main_writes_the_page_and_json(tmp_path, monkeypatch):
    out, log = _outputs(tmp_path)
    monkeypatch.setattr(sr, "list_processes", _procs)
    monkeypatch.setattr(sr, "read_hardware", lambda pids: HW)
    page, js = tmp_path / "r.html", tmp_path / "r.json"
    assert sr.main(["--outputs", str(out), "--log", str(log), "--output", str(page),
                    "--json", str(js), "--now", (NOW + timedelta(0)).isoformat()]) == 0
    assert page.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert json.loads(js.read_text(encoding="utf-8"))["generated"] == NOW.isoformat()


def test_default_output_is_stamped_with_the_report_time(tmp_path):
    """One fixed name meant every run overwrote the last page."""
    assert sr.default_output(NOW, tmp_path) == tmp_path / "simtrade_status_report_20261001_183000.html"
    later = sr.default_output(NOW + timedelta(seconds=1), tmp_path)
    assert later != sr.default_output(NOW, tmp_path)
    assert sorted([later.name, sr.default_output(NOW, tmp_path).name])[0].endswith("183000.html")


def test_main_without_output_writes_the_stamped_page(tmp_path, monkeypatch):
    """The stamp follows --now, so a pinned build gets a pinned name too."""
    out, log = _outputs(tmp_path)
    monkeypatch.setattr(sr, "list_processes", _procs)
    monkeypatch.setattr(sr, "read_hardware", lambda pids: HW)
    monkeypatch.setattr(sr, "REPO_ROOT", tmp_path)
    assert sr.main(["--outputs", str(out), "--log", str(log), "--now", NOW.isoformat()]) == 0
    page = tmp_path / "simtrade_status_report_20261001_183000.html"
    assert page.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert not (tmp_path / "simtrade_status_report.html").exists()


def test_explicit_output_still_wins(tmp_path, monkeypatch):
    out, log = _outputs(tmp_path)
    monkeypatch.setattr(sr, "list_processes", _procs)
    monkeypatch.setattr(sr, "read_hardware", lambda pids: HW)
    monkeypatch.setattr(sr, "REPO_ROOT", tmp_path)
    page = tmp_path / "mine.html"
    assert sr.main(["--outputs", str(out), "--log", str(log), "--output", str(page),
                    "--now", NOW.isoformat()]) == 0
    assert page.exists()
    assert list(tmp_path.glob("simtrade_status_report_*.html")) == []


# ---- transactions ------------------------------------------------------------

def _order(ts, side, intent, limit):
    return {"timestamp": ts, "side": side, "limit_price": str(limit), "intent": intent,
            "quantity": "1"}


def _fill(ts, side, price):
    return {"timestamp": ts, "side": side, "fill_price": str(price), "quantity": "1",
            "fee": "9.5"}


CATCHUP_HEAD = "timestamp,side,fill_price,quantity,fee,catchup_run"


def test_catchup_record_replaces_the_venue_trades_it_covers(tmp_path):
    # Day 2026-11-12: the venue short from 10-28 was flattened at 44301; the
    # record closes it at the paper take-profit 38427 and holds a long from 11-11.
    path = tmp_path / "catchup_day.csv"
    path.write_text(CATCHUP_HEAD + "\r\n"
                    "2026-11-06 09:15:00,BUY,38427.0,1,7.6854,r\r\n"
                    "2026-10-28 10:46:03.983184099,SELL,47025.0,1,9.405,r\r\n"
                    "2026-11-11 11:54:00,BUY,43829.0,1,8.7658,r\r\n", encoding="utf-8")
    cu = sr.collect_catchup(path)
    assert cu["fills"] == 3 and cu["last"] == "2026-11-11T11:54:00"
    assert [(t["side"], t["entry"], t["exit"]) for t in cu["trades"]] == [("SHORT", 47025.0, 38427.0)]
    assert cu["trades"][0]["net"] == pytest.approx(8598 - 9.405 - 7.6854)
    assert cu["open"] == [{"side": "LONG", "qty": 1, "entry": 43829.0, "since": "2026-11-11T11:54:00"}]

    def trade(entry_ts, exit_ts, side, entry, exit_, pnl):
        return {"entry_ts": entry_ts, "exit_ts": exit_ts, "side": side, "entry_price": str(entry),
                "exit_price": str(exit_), "pnl_points": str(pnl), "fees_points": "19",
                "net_pnl_points": str(pnl - 19)}
    venue = sr.collect_transactions([], [
        _fill("2026-10-28 10:46:03", "SELL", 47025), _fill("2026-11-11 17:14:39", "BUY", 44301),
        _fill("2026-11-12 09:03:13", "BUY", 44194), _fill("2026-11-13 10:00:00", "SELL", 44400)],
        [trade("2026-10-28 10:46:03", "2026-11-11 17:14:39", "SHORT", 47025, 44301, 2724),
         trade("2026-11-12 09:03:13", "2026-11-13 10:00:00", "LONG", 44194, 44400, 206)])
    tx = sr.with_catchup(venue, cu)
    # the flatten round trip is replaced; the one entered after the record counts
    assert [t["exit"] for t in tx["trades"]] == [38427.0, 44400.0]
    assert tx["net_points"] == pytest.approx(8598 - 9.405 - 7.6854 + 206 - 19)
    assert tx["wins"] == 2 and tx["catchup"]["replaced"] == 1
    # the open lot, orders and fees stay the venue's
    assert tx["open"] == venue["open"] and tx["fees_points"] == venue["fees_points"]


def test_no_catchup_record_leaves_the_venue_record_alone(tmp_path):
    venue = sr.collect_transactions([], [_fill("2026-10-01 09:00", "BUY", 100),
                                         _fill("2026-10-01 10:00", "SELL", 101)], [])
    assert sr.collect_catchup(tmp_path / "catchup_night.csv") is None
    assert sr.with_catchup(venue, None) is venue


# Night's soak as recorded 2026-10-12..17: four filled orders, then a long that
# two closing orders could not get out of (both cancelled unfilled).
NIGHT_ORDERS = [_order("2026-10-12 21:32:00", "BUY", "OPEN", 49098),
                _order("2026-10-13 21:48:00", "SELL", "CLOSE", 48735),
                _order("2026-10-15 20:33:00", "BUY", "OPEN", 47042),
                _order("2026-10-17 04:05:00", "SELL", "CLOSE", 46270),
                _order("2026-10-17 04:36:00", "SELL", "CLOSE", 46222)]
NIGHT_FILLS = [_fill("2026-10-12 21:33:00.642668962", "BUY", 49097),
               _fill("2026-10-13 21:49:09.907921076", "SELL", 48735),
               _fill("2026-10-15 20:34:02.904072046", "BUY", 47037)]
NIGHT_TRADES = [{"entry_ts": "2026-10-12 21:33:00", "exit_ts": "2026-10-13 21:49:09",
                 "side": "LONG", "entry_price": "49097", "exit_price": "48735",
                 "pnl_points": "-362", "fees_points": "19.0", "net_pnl_points": "-381.0"}]


def test_transactions_match_orders_to_fills_and_mark_the_unfilled():
    t = sr.collect_transactions(NIGHT_ORDERS, NIGHT_FILLS, NIGHT_TRADES)
    assert [(o["outcome"], o["fill_price"]) for o in t["orders"]] == [
        ("filled", 49097.0), ("filled", 48735.0), ("filled", 47037.0),
        ("no fill", None), ("no fill", None)]
    assert t["unfilled"] == 2 and t["fills"] == 3


def test_the_open_position_is_what_the_fills_leave_over():
    """`trades.csv` has no row for a held lot; the fills are the only record."""
    t = sr.collect_transactions(NIGHT_ORDERS, NIGHT_FILLS, NIGHT_TRADES)
    assert t["open"] == [{"side": "LONG", "qty": 1, "entry": 47037.0,
                          "since": "2026-10-15T20:34:02"}]
    assert t["net_points"] == -381.0 and t["wins"] == 0
    assert t["fees_points"] == pytest.approx(28.5)


def test_a_fill_is_claimed_once_and_only_on_its_own_side():
    orders = [_order("2026-10-01 09:00:00", "BUY", "OPEN", 100),
              _order("2026-10-01 09:01:00", "BUY", "OPEN", 100)]
    t = sr.collect_transactions(orders, [_fill("2026-10-01 09:00:30", "BUY", 100),
                                         _fill("2026-10-01 09:00:40", "SELL", 101)], [])
    assert [o["outcome"] for o in t["orders"]] == ["filled", "no fill"]
    assert t["open"] == [], "a buy then a sell nets flat"


def test_no_orders_is_an_empty_record():
    t = sr.collect_transactions([], [], [])
    assert t == {"orders": [], "fills": 0, "ledger_fills": 0, "basis": "run", "trades": [], "open": [], "unfilled": 0,
                 "unmatched_fills": 0, "net_points": 0.0, "unrealised_points": 0.0, "mark": None,
                 "fees_points": 0.0, "wins": 0}


def test_the_open_lot_is_marked_at_the_newest_bar():
    """Night's held long (entry 47037) valued at a later bar, before fees."""
    bar = {"timestamp": "2026-10-17T04:59:00", "price": 46200.0}
    t = sr.collect_transactions(NIGHT_ORDERS, NIGHT_FILLS, NIGHT_TRADES, bar)
    assert t["unrealised_points"] == -837.0
    assert t["mark"] == {"ts": "2026-10-17T04:59:00", "price": 46200.0}
    assert t["net_points"] == -381.0, "realised is unchanged by the mark"
    short = sr.collect_transactions([], [_fill("2026-10-01 09:00:30", "SELL", 100)], [], {"price": 90})
    assert short["unrealised_points"] == 10.0


def test_a_held_lot_without_a_bar_has_no_unrealised_value():
    t = sr.collect_transactions(NIGHT_ORDERS, NIGHT_FILLS, NIGHT_TRADES)
    assert t["unrealised_points"] is None and t["mark"] is None


def test_collect_carries_the_transactions_into_the_page(tmp_path, monkeypatch):
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW)
    assert data["runs"][0]["transactions"]["orders"] == []
    page = sr.render(data)
    assert 'id="transactions"' in page and "renderTransactions()" in page


def test_fill_records_never_fall_below_the_filled_orders():
    """Each fill is claimed by one order at most, so the gap is the fills no
    order explains — here a 2-lot order filled 1 + 1, and a hand-added row."""
    orders = [{**_order("2026-10-01 09:00:00", "BUY", "OPEN", 100), "quantity": "2"}]
    fills = [_fill("2026-10-01 09:00:30", "BUY", 100), _fill("2026-10-01 09:00:40", "BUY", 100),
             _fill("2026-10-01 08:00:00", "SELL", 99)]
    t = sr.collect_transactions(orders, fills, [])
    assert [o["outcome"] for o in t["orders"]] == ["filled"]
    assert t["fills"] == 3 and t["unmatched_fills"] == 2
    assert sr.collect_transactions(NIGHT_ORDERS, NIGHT_FILLS, NIGHT_TRADES)["unmatched_fills"] == 0


def test_unmatched_fills_raise_a_finding_and_none_raise_nothing(tmp_path, monkeypatch):
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW)
    assert not any("no order explains" in f["html"] for f in data["findings"])
    data["runs"][0]["transactions"].update(fills=3, unmatched_fills=1)
    hits = [f for f in sr.findings(data) if "no order explains" in f["html"]]
    assert len(hits) == 1 and hits[0]["level"] == "warn" and "Night 1 of 3" in hits[0]["html"]


def test_a_routed_deployment_is_banded_by_each_forecasts_session(tmp_path, monkeypatch):
    """Hybrid's unprefixed band knobs are None, so every forecast read as
    "inside the band". Each forecast is judged by its own session's half."""
    _fake_packages(tmp_path, monkeypatch)
    pkg = sr.PACKAGE_ROOT / "strategy" / "hybrid"
    pkg.mkdir(parents=True)
    (pkg / "wiring.py").write_text(
        "PARAMS = {'buy_threshold': None, 'sell_threshold': None, 'min_prob': None,\n"
        "          'day_buy_threshold': 0.001, 'day_sell_threshold': -0.001,\n"
        "          'day_min_prob': 0.65,\n"
        "          'night_buy_threshold': 0.003, 'night_sell_threshold': -0.003,\n"
        "          'night_min_prob': 0.6}\n", encoding="utf-8")
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    params = json.loads((run / "params.json").read_text())
    params.update(strategy_package="hybrid", sessions=["DAY", "NIGHT"],
                  buy_threshold=None, sell_threshold=None, min_prob=None)
    (run / "params.json").write_text(json.dumps(params))
    # The fixture's two NIGHT forecasts (+0.5 %, -0.2 %) plus one DAY forecast of
    # +0.2 %: night's 0.3 % band passes only the first, day's 0.1 % the third.
    with (run / "session.jsonl").open("a", encoding="utf-8") as f:
        f.write("\n" + json.dumps({"event": "forecast", "bar_idx": 9,
                                   "timestamp": "2026-10-01T09:00:00", "payload": {
                                       "predicted_return": 0.002, "prob_up": 0.8,
                                       "last_price": 98.0}}) + "\n")
    (r,) = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)["runs"]
    d = r["decisions"]
    assert (d["forecasts"], d["band_pass"], d["prob_pass"]) == (3, 2, 2)
    assert r["params"]["halves"] == {
        "day": {"buy": 0.001, "sell": -0.001, "min_prob": 0.65},
        "night": {"buy": 0.003, "sell": -0.003, "min_prob": 0.6}}
    assert r["params"]["buy"] is None


# -------- positions: the fill ledger is the current one -----------------------

LEDGER_HEAD = "timestamp,side,fill_price,quantity,fee,soak_id,contract"


def _positions_line(data):
    return next(f for f in sr.findings(data) if f["html"].startswith("<b>Positions taken"))


def test_collect_reads_the_fill_ledger_net(tmp_path, monkeypatch):
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW)
    assert data["runs"][0]["position"]["ledger_now"] is None        # no ledger yet
    (out / "fills_night.csv").write_text(
        LEDGER_HEAD + "\n2026-09-30 15:00:30,SELL,100.0,1,0.02,s,TXFK6\n"
        "2026-10-01 17:14:39,BUY,98.0,1,0.0196,s,TXFK6\n", encoding="utf-8")
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW)
    assert data["runs"][0]["position"]["ledger_now"] == 0


def test_a_flatten_after_the_last_bar_shows_the_ledger_and_warns(tmp_path, monkeypatch):
    # the 2026-11-11 shape: the deployment's last bar held -1, then a flatten
    # with every process stopped booked the close in the ledger only
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW)
    data["runs"][0]["position"].update(now=-1, values=[-1, 0], ledger_now=0)
    assert "Now (fill ledger): Night 0." in _positions_line(data)["html"]
    warn = [f for f in sr.findings(data) if "Fill ledger and last bar disagree" in f["html"]]
    assert len(warn) == 1 and warn[0]["level"] == "warn"
    assert "Night ledger +0, last bar -1" in warn[0]["html"]


def test_an_agreeing_or_missing_ledger_raises_nothing(tmp_path, monkeypatch):
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW)
    for ledger_now in (-1, None):
        data["runs"][0]["position"].update(now=-1, values=[-1, 0], ledger_now=ledger_now)
        assert not any("disagree" in f["html"] for f in sr.findings(data))
        assert "Now (fill ledger): Night -1." in _positions_line(data)["html"]


def test_a_soak_with_a_ledger_but_no_run_folder_is_listed_ledger_only(tmp_path, monkeypatch):
    # 2026-12-28: night's live_night_* folder was deleted with the night research
    # while fills_night.csv survived; night vanished from the page until this
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    (out / "soak_epoch_day.json").write_text(json.dumps(
        {"soak_id": "soak_day", "started_at": "2026-09-30T08:00:00", "retired": []}))
    (out / "fills_day.csv").write_text(
        LEDGER_HEAD + "\n2026-09-30 09:00:00,BUY,100.0,1,0.02,soak_day,TXFK6\n"
        "2026-09-30 10:00:00,SELL,103.0,1,0.0206,soak_day,TXFK6\n", encoding="utf-8")
    deps = {d.slug: d for d in sr.find_deployments(out)}
    assert deps["night"].run_dir is not None                    # a folder: as before
    day = deps["day"]
    assert day.run_dir is None and day.run_dirs == ()
    assert day.params["strategy_package"] == "day" and day.params["sessions"] == ["DAY"]
    assert day.params["max_aggression_ticks"] is None           # the package's PARAMS
    assert day.params["soak_id"] == "soak_day"
    data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)
    run = next(r for r in data["runs"] if r["slug"] == "day")
    assert run["ledger_only"] is True and run["dir"] is None and run["dirs"] == []
    assert run["position"]["ledger_now"] == 0
    assert run["bars"] == 0
    assert "none — ledger only" in sr.render(data)


def test_a_soak_with_neither_folder_nor_ledger_is_not_listed(tmp_path, monkeypatch):
    _fake_packages(tmp_path, monkeypatch)
    out, _ = _outputs(tmp_path)
    (out / "soak_epoch_day.json").write_text(json.dumps(
        {"soak_id": "soak_day", "started_at": "2026-09-30T08:00:00", "retired": []}))
    assert [d.slug for d in sr.find_deployments(out)] == ["night"]


# ---- fills the deployment never saw (a flatten while stopped) -----------------

def test_a_ledger_fill_closes_the_open_lot_and_books_the_round_trip():
    # 2026-11-11: night stopped short 1 @ 42571; the flatten bought it back at
    # 44301 with every process stopped, so only fills_night.csv has that fill
    folder = [_fill("2026-11-10 23:45:58.352705002", "SELL", 42571)]
    flatten = [_fill("2026-11-11 17:14:41.759821000", "BUY", 44301)]
    orders = [_order("2026-11-10 23:45:00", "SELL", "OPEN", 42575)]
    t = sr.collect_transactions(orders, folder, [], {"timestamp": "2026-11-11 04:59:00", "price": "42522"},
                                ledger_fills=flatten)
    assert t["open"] == [] and t["unrealised_points"] == 0.0
    assert (t["fills"], t["ledger_fills"], t["unmatched_fills"]) == (1, 1, 0)
    (rt,) = t["trades"]
    assert (rt["side"], rt["entry"], rt["exit"], rt["points"], rt["source"]) == ("SHORT", 42571, 44301, -1730, "ledger")
    assert rt["fees"] == pytest.approx(19.0) and rt["net"] == pytest.approx(-1749.0)
    assert t["net_points"] == pytest.approx(-1749.0)
    assert t["fees_points"] == pytest.approx(19.0)


def test_with_a_ledger_section_6_is_the_whole_ledger(tmp_path, monkeypatch):
    # user decision 2026-11-21: sections 5 and 6 are what the venue recorded,
    # the ledger from its first row (other epochs and replayed rows included),
    # not the run folder; orders still say whether they filled, from fills.csv
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    (run / "orders.csv").write_text("timestamp,side,limit_price,intent,quantity\n"
                                    "2026-09-30 15:00:00,SELL,100,CLOSE,1\n", encoding="utf-8")
    (run / "fills.csv").write_text(FILLS_HEAD + "\n2026-09-30 15:00:30,SELL,135.0,1,0.0\n",
                                   encoding="utf-8")         # e.g. a synthetic resume fill
    (run / "trades.csv").write_text(
        TRADES_HEAD + "\n2026-09-30T15:00:30,2026-09-30T15:01:30,SHORT,135,1,134,0,134,NIGHT,1,0\n",
        encoding="utf-8")
    soak = "soak_20260930_080000_000000"
    (out / "fills_night.csv").write_text(
        LEDGER_HEAD + "\n"
        "2026-09-30 07:55:00,BUY,90.0,1,0.018,soak_old,TXFK6\n"           # another epoch
        f"2026-09-30 15:00:30,SELL,100.0,1,0.02,{soak},TXFK6\n"           # closes it
        f"2026-10-01 17:14:39,SELL,98.0,1,0.0196,{soak},TXFK6\n",         # a replayed row
        encoding="utf-8")
    (out / "catchup_night.csv").write_text(
        "timestamp,side,fill_price,quantity,fee,catchup_run\n"
        "2026-09-30 15:00:00,BUY,1,1,0,x\n2026-09-30 16:00:00,SELL,999,1,0,x\n", encoding="utf-8")
    r = sr.collect(out, log, NOW, processes=_procs(), hardware=HW)["runs"][0]
    t = r["transactions"]
    assert (t["basis"], t["fills"], t["ledger_fills"], t["unmatched_fills"]) == ("ledger", 3, 0, 0)
    (rt,) = t["trades"]                                   # the catch-up record is not read
    assert (rt["side"], rt["entry"], rt["exit"], rt["points"]) == ("LONG", 90.0, 100.0, 10.0)
    assert "source" not in rt and "catchup" not in t
    assert t["open"] == [{"side": "SHORT", "qty": 1, "entry": 98.0, "since": "2026-10-01T17:14:39"}]
    assert t["fees_points"] == pytest.approx(0.0576)
    assert t["orders"][0]["outcome"] == "filled"          # matched against fills.csv
    m = dict(r["performance"]["metrics"])                 # section 5 counts the same trade
    assert m["n_trades"] == 1 and m["net_pnl_points"] == pytest.approx(t["net_points"])


def test_without_a_ledger_section_6_is_the_run_folder():
    t = sr.collect_transactions([], [_fill("2026-10-01 09:00:00", "BUY", 100)], [])
    assert t["basis"] == "run" and t["fills"] == 1 and t["open"][0]["entry"] == 100.0


def test_performance_counts_the_round_trip_only_the_ledger_has(tmp_path, monkeypatch):
    # sections 5 and 6 must agree: a short the run folder still shows open,
    # closed by a fill booked in fills_night.csv while the deployment was stopped
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    (run / "fills.csv").write_text(FILLS_HEAD + "\n2026-09-30T15:00:30,SELL,100,1,0.02\n",
                                   encoding="utf-8")
    soak = "soak_20260930_080000_000000"
    (out / "fills_night.csv").write_text(
        LEDGER_HEAD + "\n"
        f"2026-09-30 15:00:30,SELL,100.0,1,0.02,{soak},TXFK6\n"
        f"2026-09-30 15:04:30,BUY,97.0,1,0.0194,{soak},TXFK6\n", encoding="utf-8")
    run_data = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)["runs"][0]
    m = dict(run_data["performance"]["metrics"])
    assert m["n_trades"] == 1 and m["net_pnl_points"] == pytest.approx(3 - 0.0394)
    assert m["net_pnl_points"] == pytest.approx(run_data["transactions"]["net_points"])
    if run_data["performance"]["figs"]["price"] is not None:
        assert [t["name"] for t in run_data["performance"]["figs"]["price"]["data"]] == [
            "price", "winning round trip", "BUY", "SELL"]


# ---- section 5's price chart: ledger markers on a gap-free line ---------------

def _trace(fig, name):
    import base64
    import numpy as np
    t = next(t for t in fig["data"] if t["name"] == name)
    dec = lambda v: (np.frombuffer(base64.b64decode(v["bdata"]), dtype=v["dtype"]).tolist()
                     if isinstance(v, dict) else list(v))
    return list(zip(dec(t["x"]), dec(t["y"])))


def test_price_chart_marks_every_ledger_row_not_a_synthetic_resume_fill(tmp_path, monkeypatch):
    # 2026-11-21: a resume whose ledger replay disagreed with the venue seeded one
    # synthetic SELL @ the venue's average, stamped at the restart; the chart drew
    # it far from the market and none of the soak's real fills
    pytest.importorskip("plotly")
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    (run / "fills.csv").write_text(FILLS_HEAD + "\n2026-09-30T15:04:00,SELL,135,1,0.0\n",
                                   encoding="utf-8")
    soak = "soak_20260930_080000_000000"
    (out / "fills_night.csv").write_text(
        LEDGER_HEAD + "\n"
        "2026-09-30 07:55:00,BUY,90.0,1,0.018,soak_old,TXFK6\n"           # another epoch
        f"2026-09-30 15:01:00,SELL,100.0,1,0.02,{soak},TXFK6\n"
        f"2026-09-30 15:03:00,BUY,100.0,1,0.02,{soak},TXFK6\n", encoding="utf-8")
    fig = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)["runs"][0]["performance"]["figs"]["price"]
    assert [y for _, y in _trace(fig, "SELL")] == [100.0]
    assert [y for _, y in _trace(fig, "BUY")] == [90.0, 100.0]       # every epoch's rows


def test_price_line_fills_the_downtime_from_the_other_price_records(tmp_path, monkeypatch):
    # the capture stops while the deployment is down; a fill booked then sat in
    # empty space. The bar cache and another deployment's capture hold the market.
    pytest.importorskip("plotly")
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    soak = "soak_20260930_080000_000000"
    (out / "fills_night.csv").write_text(
        LEDGER_HEAD + f"\n2026-09-30 15:20:00,BUY,107.0,1,0.02,{soak},TXFK6\n", encoding="utf-8")
    (out / "bars_cache_night.csv").write_text(
        "timestamp,price,volume,contract\n"
        "2026-09-30 15:01:00,555.0,1,202610\n"            # the capture has this minute: it wins
        "2026-09-30 15:10:00,105.0,1,202610\n"            # downtime, from the cache
        "2026-09-29 10:00:00,1.0,1,202610\n", encoding="utf-8")   # outside the span: dropped
    other = out / "live_day_20260930_150000"
    other.mkdir()
    (other / "ticks.csv").write_text(
        "timestamp,received,code,price,volume,simtrade\n"
        "2026-09-30T15:20:10,2026-09-30T15:20:11,TXF,107,1,0\n", encoding="utf-8")
    before = sorted(str(p) for p in out.rglob("*"))
    fig = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)["runs"][0]["performance"]["figs"]["price"]
    assert sorted(str(p) for p in out.rglob("*")) == before        # reads only
    line = dict((x[:16], y) for x, y in _trace(fig, "price"))
    assert line["2026-09-30T15:01"] == 100.0
    assert line["2026-09-30T15:10"] == 105.0 and line["2026-09-30T15:20"] == 107.0
    assert not any(k.startswith("2026-09-29") for k in line)


def test_price_and_pnl_charts_share_one_time_range(tmp_path):
    # 2026-11-21: the PnL chart spanned first entry -> last exit while the price
    # chart ran to the last print, so the two charts showed different dates
    pytest.importorskip("plotly")
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    (run / "trades.csv").write_text(
        TRADES_HEAD + "\n2026-09-30T15:01:00,2026-09-30T15:02:00,LONG,100,103,3,0.04,2.96,NIGHT,1,0\n",
        encoding="utf-8")
    (run / "fills.csv").write_text(
        FILLS_HEAD + "\n2026-09-30T15:01:00,BUY,100,1,0.02\n2026-09-30T15:02:00,SELL,103,1,0.02\n",
        encoding="utf-8")
    figs = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)["runs"][0]["performance"]["figs"]
    ranges = {k: [v["range"] for a, v in figs[k]["layout"].items() if a.startswith("xaxis")]
              for k in ("price", "equity")}
    assert len(ranges["equity"]) == 1                     # one x axis under both panels (2026-12-31)
    assert {tuple(r) for rs in ranges.values() for r in rs} == {
        ("2026-09-30T15:00:00", "2026-09-30T15:04:00")}   # the price line's span
    # buy & hold runs from the first entry to the chart's end, past the last exit
    bh = _trace(figs["equity"], "buy & hold")
    assert (bh[0][0][:16], bh[-1][0][:16]) == ("2026-09-30T15:01", "2026-09-30T15:04")


def test_price_chart_draws_each_round_trip_by_result(tmp_path):
    # user request 2026-11-21: each closed round trip entry -> exit, green for a
    # win and red for a loss, no end markers of its own (they overlapped the
    # BUY/SELL markers), numbered in exit order like section 6's table
    pytest.importorskip("plotly")
    out, log = _outputs(tmp_path)
    run = out / "live_night_20260930_080000"
    (run / "trades.csv").write_text(
        TRADES_HEAD + "\n"
        "2026-09-30T15:00:30,2026-09-30T15:01:30,LONG,100,103,3,0.04,2.96,NIGHT,1,0\n"
        "2026-09-30T15:03:30,2026-09-30T15:04:30,SHORT,102,103,-1,0.04,-1.04,NIGHT,1,0\n",
        encoding="utf-8")
    fig = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)["runs"][0]["performance"]["figs"]["price"]
    by_name = {t["name"]: t for t in fig["data"]}
    win, loss = by_name["winning round trip"], by_name["losing round trip"]
    assert (win["line"]["color"], loss["line"]["color"]) == ("#2ca02c", "#d62728")
    assert win["mode"] == loss["mode"] == "lines"                    # no end markers
    assert [y for _, y in _trace(fig, "winning round trip")] == [100.0, 103.0, None]
    assert [y for _, y in _trace(fig, "losing round trip")] == [102.0, 103.0, None]
    assert win["hovertext"][0].startswith("#1 LONG 100 → 103")
    assert loss["hovertext"][0].startswith("#2 SHORT 102 → 103")
    assert "held 0h 1m" in loss["hovertext"][0]

def test_a_forecast_is_scored_at_its_own_logged_horizon(tmp_path, monkeypatch):
    """A hybrid with per-half horizons (horizon_bars None, 2026-11-26) has no one
    horizon, so each forecast event's own `horizon_bars` wins over params'. The
    fixture's forecast 0 hits at params' 2 bars (102 > 100) and misses at 4 (98)."""
    _fake_packages(tmp_path, monkeypatch)
    out, log = _outputs(tmp_path)
    path = out / "live_night_20260930_080000" / "session.jsonl"
    text = path.read_text(encoding="utf-8")
    old = '{"event": "forecast", "bar_idx": 0,'
    assert text.count(old) == 1
    path.write_text(text.replace(old, '{"event": "forecast", "bar_idx": 0, "horizon_bars": 4,'),
                    encoding="utf-8")
    (r,) = sr.collect(out, log, NOW, processes=_procs(), hardware=HW, tz=UTC)["runs"]
    assert (r["decisions"]["hit"], r["decisions"]["n_eval"]) == (1, 2)
