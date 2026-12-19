import json
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analyze import (  # noqa: E402
    analyze_trends,
    build_report,
    detect_anomalies,
    linear_slope_per_day,
    load_config,
    load_snapshots,
    main,
    make_handler,
    overall_status,
    parse_time,
    render_markdown,
    score_health,
)

ROOT = Path(__file__).resolve().parents[1]


def healthy():
    return {
        "hostname": "OK-01", "cpu_percent": 30, "memory_percent": 50,
        "uptime_days": 10,
        "disks": [{"drive": "C:", "free_percent": 60}],
        "services": [{"name": "Spooler", "status": "Running",
                      "expected_running": True}],
        "recent_errors": [],
    }


def snap(day, cpu=40, mem=55, cfree=50, errors=None):
    return {
        "hostname": "DEMO-01",
        "collected_at": f"2026-12-{day:02d}T07:30:00+05:30",
        "cpu_percent": cpu, "memory_percent": mem, "uptime_days": 10,
        "disks": [{"drive": "C:", "free_percent": cfree}],
        "services": [{"name": "Spooler", "status": "Running",
                      "expected_running": True}],
        "recent_errors": errors or [],
    }


# --- original single-snapshot behaviour -----------------------------------

def test_healthy_server_has_no_findings():
    findings = score_health(healthy())
    assert findings == []
    assert overall_status(findings) == "HEALTHY"


def test_criticals_come_first():
    data = healthy()
    data["cpu_percent"] = 95          # critical
    data["memory_percent"] = 85       # warning
    findings = score_health(data)
    assert [f["severity"] for f in findings] == ["critical", "warning"]
    assert overall_status(findings) == "ACTION REQUIRED"


def test_stopped_expected_service_is_critical():
    data = healthy()
    data["services"][0]["status"] = "Stopped"
    findings = score_health(data)
    assert findings[0]["area"] == "Service"
    assert findings[0]["severity"] == "critical"


def test_low_disk_thresholds():
    data = healthy()
    data["disks"] = [{"drive": "C:", "free_percent": 5},
                     {"drive": "D:", "free_percent": 15}]
    severities = {f["detail"].split()[1]: f["severity"]
                  for f in score_health(data)}
    assert severities == {"C:": "critical", "D:": "warning"}


def test_report_names_host_and_status():
    report = render_markdown(healthy(), [])
    assert "OK-01" in report and "HEALTHY" in report


# --- configurable thresholds ----------------------------------------------

def test_config_overrides_thresholds():
    data = healthy()
    data["cpu_percent"] = 60  # fine by default (warning at 75)
    assert score_health(data) == []
    strict = load_config()
    strict["cpu"]["warning"] = 50
    findings = score_health(data, strict)
    assert findings[0]["area"] == "CPU"
    assert findings[0]["severity"] == "warning"


def test_load_config_merges_partial_file(tmp_path):
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(json.dumps({"cpu": {"critical": 80}}))
    cfg = load_config(cfg_file)
    assert cfg["cpu"]["critical"] == 80
    assert cfg["cpu"]["warning"] == 75       # default preserved
    assert cfg["disk_free"]["critical"] == 10  # untouched section preserved


# --- trends ----------------------------------------------------------------

def test_linear_slope_per_day():
    points = [(parse_time(f"2026-12-{d:02d}T00:00:00+00:00"), v)
              for d, v in [(14, 20.0), (15, 18.0), (16, 16.0)]]
    assert linear_slope_per_day(points) == -2.0
    assert linear_slope_per_day(points[:1]) is None


def test_disk_fill_trend_projects_days_until_full():
    history = [snap(14, cfree=18), snap(15, cfree=15.5), snap(16, cfree=13),
               snap(17, cfree=10.5), snap(18, cfree=8)]
    trends = analyze_trends(history)
    disk = [t for t in trends if t["metric"] == "disk_free_percent:C:"]
    assert len(disk) == 1
    assert disk[0]["severity"] == "critical"        # ~3.2 days to full
    assert abs(disk[0]["slope_per_day"] + 2.5) < 0.01
    assert abs(disk[0]["projection_days"] - 3.2) < 0.1
    assert "projected full" in disk[0]["detail"]


def test_stable_disk_has_no_trend():
    history = [snap(d, cfree=50) for d in range(14, 19)]
    assert analyze_trends(history) == []


def test_memory_rise_trend():
    history = [snap(14, mem=55), snap(15, mem=60), snap(16, mem=65),
               snap(17, mem=70)]
    trends = analyze_trends(history)
    mem = [t for t in trends if t["metric"] == "memory_percent"]
    assert len(mem) == 1 and mem[0]["severity"] == "warning"


def test_recurring_event_error_trend():
    err = [{"source": "disk", "event_id": 51, "time": "2026-12-14T07:00:00+05:30"}]
    history = [snap(d, errors=err) for d in range(14, 18)]
    trends = analyze_trends(history)
    rec = [t for t in trends if t["area"] == "Event log trend"]
    assert len(rec) == 1
    assert "4 of 4 snapshots" in rec[0]["detail"]


def test_trend_needs_two_snapshots():
    assert analyze_trends([snap(14)]) == []


# --- anomalies -------------------------------------------------------------

def test_cpu_spike_is_anomaly():
    history = [snap(14, cpu=42), snap(15, cpu=45), snap(16, cpu=48),
               snap(17, cpu=51), snap(18, cpu=93)]
    anomalies = detect_anomalies(history)
    cpu = [a for a in anomalies if a["metric"] == "cpu_percent"]
    assert len(cpu) == 1
    assert cpu[0]["severity"] == "critical"
    assert cpu[0]["z_score"] > 4


def test_stable_metrics_have_no_anomalies():
    history = [snap(d, cpu=40 + (d % 2), mem=55, cfree=50) for d in range(14, 20)]
    assert detect_anomalies(history) == []


def test_anomaly_needs_enough_history():
    history = [snap(14, cpu=40), snap(15, cpu=95)]
    assert detect_anomalies(history) == []


# --- structured report / schema -------------------------------------------

def test_build_report_schema_and_history():
    history = load_snapshots([ROOT / "sample" / "history"])
    report = build_report(history[-1], history=history[:-1])
    assert report["schema_version"] == "1.0"
    assert report["hostname"] == "DEMO-SERVER-01"
    assert report["status"] == "ACTION REQUIRED"
    assert report["history_snapshots"] == 5
    assert report["findings"] and report["trends"] and report["anomalies"]
    for item in report["findings"] + report["trends"] + report["anomalies"]:
        assert {"severity", "area", "detail", "action"} <= set(item)
    json.dumps(report)  # must be JSON-serialisable


def test_build_report_without_history():
    report = build_report(healthy())
    assert report["history_snapshots"] == 0
    assert report["trends"] == [] and report["anomalies"] == []
    assert report["status"] == "HEALTHY"


# --- CLI -------------------------------------------------------------------

def test_cli_legacy_mode_still_works(capsys):
    assert main([str(ROOT / "sample" / "health.json")]) == 0
    out = capsys.readouterr().out
    assert "DEMO-SERVER-01" in out and "ACTION REQUIRED" in out


def test_cli_trend_json(capsys):
    assert main(["trend", str(ROOT / "sample" / "history"),
                 "--format", "json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["history_snapshots"] == 5
    assert any(t["area"] == "Disk trend" for t in report["trends"])


def test_cli_analyze_with_history_and_config(capsys):
    assert main(["analyze", str(ROOT / "sample" / "health.json"),
                 "--history", str(ROOT / "sample" / "history"),
                 "--config", str(ROOT / "config" / "thresholds.example.json")]) == 0
    out = capsys.readouterr().out
    assert "## Trends" in out and "## Anomalies" in out


# --- HTTP API ---------------------------------------------------------------

def test_http_api_health_analyze_trend():
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(load_config()))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=5) as resp:
            assert json.loads(resp.read())["status"] == "ok"

        req = urllib.request.Request(
            f"{base}/analyze", method="POST",
            data=json.dumps(healthy()).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert json.loads(resp.read())["status"] == "HEALTHY"

        history = load_snapshots([ROOT / "sample" / "history"])
        req = urllib.request.Request(
            f"{base}/trend", method="POST",
            data=json.dumps({"snapshots": history}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            report = json.loads(resp.read())
            assert report["trends"] and report["anomalies"]
    finally:
        server.shutdown()
        server.server_close()
