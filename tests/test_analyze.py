import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analyze import overall_status, render_markdown, score_health  # noqa: E402


def healthy():
    return {
        "hostname": "OK-01", "cpu_percent": 30, "memory_percent": 50,
        "uptime_days": 10,
        "disks": [{"drive": "C:", "free_percent": 60}],
        "services": [{"name": "Spooler", "status": "Running",
                      "expected_running": True}],
        "recent_errors": [],
    }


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
