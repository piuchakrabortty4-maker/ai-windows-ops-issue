"""Turn Windows server-health JSON into an incident summary.

The default path is deliberately offline and deterministic: rule-based
severity scoring plus remediation suggestions. An LLM summary is optional
and only runs when explicitly requested with --llm and an API key in the
environment, so the tool is useful (and testable) with no keys at all.

Beyond single-snapshot scoring, the tool can analyse a history of
snapshots: linear-regression trends (e.g. disk fill rate with a
days-until-full projection, memory-pressure drift, recurring event-log
errors) and z-score anomaly detection of the latest reading against the
history baseline. Thresholds are data-driven via a JSON config file.

Subcommands:
    analyze <snapshot.json> [--history DIR] [--config FILE]
            [--format markdown|json] [--llm]
    trend   <snapshot.json|DIR> [...] [--config FILE] [--format ...]
    serve   [--host 127.0.0.1] [--port 8765] [--config FILE]

For backwards compatibility, ``analyze.py <snapshot.json> [--json]``
(without a subcommand) still works exactly as before.

Pure standard library; no third-party dependencies.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCHEMA_VERSION = "1.0"

# --------------------------------------------------------------------------
# Configuration: thresholds are data, not hard-coded constants.
# --------------------------------------------------------------------------

DEFAULT_CONFIG: dict = {
    "cpu": {"warning": 75, "critical": 90},
    "memory": {"warning": 80, "critical": 90},
    # Disk thresholds are on *free* percent: below warning/critical is bad.
    "disk_free": {"warning": 20, "critical": 10},
    "event_errors": {"warning_count": 20},
    "uptime_days": {"info": 90},
    "trend": {
        "disk_fill_rate_warning_per_day": 1.0,
        "disk_days_until_full_critical": 7,
        "disk_days_until_full_warning": 30,
        "memory_rise_warning_per_day": 2.0,
        "recurring_error_min_snapshots": 3,
    },
    "anomaly": {
        "z_warning": 2.5,
        "z_critical": 4.0,
        "min_history_points": 4,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: str | Path | None = None) -> dict:
    """Return DEFAULT_CONFIG deep-merged with an optional JSON config file."""
    defaults = json.loads(json.dumps(DEFAULT_CONFIG))  # defensive copy
    if path is None:
        return defaults
    user = json.loads(Path(path).read_text())
    if not isinstance(user, dict):
        raise ValueError("config file must contain a JSON object")
    user.pop("_comment", None)
    return _deep_merge(defaults, user)


# --------------------------------------------------------------------------
# Single-snapshot scoring (deterministic rules)
# --------------------------------------------------------------------------

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _finding(severity: str, area: str, detail: str, action: str) -> dict:
    return {"severity": severity, "area": area, "detail": detail, "action": action}


def score_health(data: dict, config: dict | None = None) -> list[dict]:
    """Return findings sorted worst-first. Each: severity, area, detail, action."""
    cfg = config or load_config()
    findings: list[dict] = []

    cpu = data.get("cpu_percent")
    if cpu is not None:
        if cpu >= cfg["cpu"]["critical"]:
            findings.append(_finding(
                "critical", "CPU", f"CPU at {cpu}%",
                "Identify the top process; check for a runaway job or a stuck update before restarting anything."))
        elif cpu >= cfg["cpu"]["warning"]:
            findings.append(_finding(
                "warning", "CPU", f"CPU at {cpu}%",
                "Watch the trend for 15 minutes; correlate with scheduled tasks and patching windows."))

    mem = data.get("memory_percent")
    if mem is not None:
        if mem >= cfg["memory"]["critical"]:
            findings.append(_finding(
                "critical", "Memory", f"Memory at {mem}%",
                "Find the largest working sets; check for a leak (steadily growing private bytes) before adding RAM."))
        elif mem >= cfg["memory"]["warning"]:
            findings.append(_finding(
                "warning", "Memory", f"Memory at {mem}%",
                "Review top consumers and pagefile usage; confirm this is not the normal peak for this server."))

    for disk in data.get("disks", []):
        free = disk.get("free_percent")
        if free is None:
            continue
        drive = disk.get("drive", "?")
        if free < cfg["disk_free"]["critical"]:
            findings.append(_finding(
                "critical", "Disk", f"Drive {drive} has {free}% free",
                "Clear temp/update caches and old logs first; then find the largest folders before extending the volume."))
        elif free < cfg["disk_free"]["warning"]:
            findings.append(_finding(
                "warning", "Disk", f"Drive {drive} has {free}% free",
                "Schedule cleanup and check log rotation; forecast when it reaches 10% at the current growth rate."))

    for svc in data.get("services", []):
        if svc.get("expected_running") and svc.get("status", "").lower() != "running":
            findings.append(_finding(
                "critical", "Service",
                f"{svc.get('name', 'unknown')} is {svc.get('status', 'unknown')}, expected Running",
                "Check the service's event-log entries around the stop time; restart only after noting the failure reason."))

    errors = data.get("recent_errors", [])
    if len(errors) >= cfg["event_errors"]["warning_count"]:
        findings.append(_finding(
            "warning", "Event log", f"{len(errors)} errors in the collection window",
            "Group by source/event ID; fix the most frequent source first instead of chasing individual events."))
    elif errors:
        findings.append(_finding(
            "info", "Event log", f"{len(errors)} error(s) in the collection window",
            "Skim for new sources; a familiar recurring error is lower priority than a first-time one."))

    uptime = data.get("uptime_days")
    if uptime is not None and uptime > cfg["uptime_days"]["info"]:
        findings.append(_finding(
            "info", "Patching", f"Uptime is {uptime} days",
            "Confirm patching/reboot policy for this server; long uptime often means missed security updates."))

    return sorted(findings, key=lambda f: SEVERITY_ORDER[f["severity"]])


def overall_status(findings: list[dict]) -> str:
    severities = {f["severity"] for f in findings}
    if "critical" in severities:
        return "ACTION REQUIRED"
    if "warning" in severities:
        return "NEEDS ATTENTION"
    return "HEALTHY"


# --------------------------------------------------------------------------
# History: loading, trends, anomalies
# --------------------------------------------------------------------------

def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _sort_key(snap: dict) -> datetime:
    return parse_time(snap.get("collected_at")) or datetime.min.replace(tzinfo=timezone.utc)


def load_snapshots(paths: list[str | Path]) -> list[dict]:
    """Load snapshots from files and/or directories of *.json, oldest first."""
    snapshots: list[dict] = []
    for raw in paths:
        p = Path(raw)
        files = sorted(p.glob("*.json")) if p.is_dir() else [p]
        for f in files:
            data = json.loads(f.read_text())
            if isinstance(data, list):  # a file may hold a list of snapshots
                snapshots.extend(data)
            else:
                snapshots.append(data)
    snapshots.sort(key=_sort_key)
    return snapshots


def linear_slope_per_day(points: list[tuple[datetime, float]]) -> float | None:
    """Least-squares slope in units/day, or None if not computable."""
    if len(points) < 2:
        return None
    t0 = points[0][0]
    xs = [(t - t0).total_seconds() / 86400.0 for t, _ in points]
    ys = [v for _, v in points]
    if max(xs) == min(xs):
        return None
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return None
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom


def _series(snapshots: list[dict], getter) -> list[tuple[datetime, float]]:
    points = []
    for snap in snapshots:
        t, v = parse_time(snap.get("collected_at")), getter(snap)
        if t is not None and isinstance(v, (int, float)):
            points.append((t, float(v)))
    return points


def _disk_free(snap: dict, drive: str):
    return next((d.get("free_percent") for d in snap.get("disks", [])
                 if d.get("drive") == drive), None)


def analyze_trends(snapshots: list[dict], config: dict | None = None) -> list[dict]:
    """Detect worsening trends across snapshots. Returns trend findings.

    Each trend: {severity, area, detail, action, metric, slope_per_day,
    projection_days (disk only)}.
    """
    cfg = (config or load_config())["trend"]
    trends: list[dict] = []
    if len(snapshots) < 2:
        return trends

    # --- Disk fill rate + days-until-full projection, per drive ---
    drives = sorted({d.get("drive") for s in snapshots
                     for d in s.get("disks", []) if d.get("drive")})
    for drive in drives:
        points = _series(snapshots, lambda s, drv=drive: _disk_free(s, drv))
        slope = linear_slope_per_day(points)  # free-% points per day
        if slope is None or slope >= 0:
            continue
        latest_free = points[-1][1]
        days_until_full = latest_free / abs(slope)
        fill_rate = abs(slope)
        if days_until_full <= cfg["disk_days_until_full_critical"]:
            severity = "critical"
        elif (days_until_full <= cfg["disk_days_until_full_warning"]
              or fill_rate >= cfg["disk_fill_rate_warning_per_day"]):
            severity = "warning"
        else:
            continue
        span_days = (points[-1][0] - points[0][0]).days
        trends.append({
            **_finding(
                severity, "Disk trend",
                f"Drive {drive} free space falling {fill_rate:.1f} pts/day "
                f"({points[0][1]:.0f}% -> {latest_free:.0f}% over {span_days} days); "
                f"projected full in ~{days_until_full:.1f} days at the current rate",
                "Find what is growing (logs, temp, update cache, data) and fix the "
                "growth source or extend the volume before the projection date."),
            "metric": f"disk_free_percent:{drive}",
            "slope_per_day": round(slope, 3),
            "projection_days": round(days_until_full, 1),
        })

    # --- Memory pressure trend ---
    mem_points = _series(snapshots, lambda s: s.get("memory_percent"))
    mem_slope = linear_slope_per_day(mem_points)
    if mem_slope is not None and mem_slope >= cfg["memory_rise_warning_per_day"]:
        trends.append({
            **_finding(
                "warning", "Memory trend",
                f"Memory use rising {mem_slope:.1f} pts/day "
                f"({mem_points[0][1]:.0f}% -> {mem_points[-1][1]:.0f}%)",
                "A steady climb suggests a leak: track private bytes of the top "
                "processes across restarts before adding RAM."),
            "metric": "memory_percent",
            "slope_per_day": round(mem_slope, 3),
        })

    # --- CPU trend ---
    cpu_points = _series(snapshots, lambda s: s.get("cpu_percent"))
    cpu_slope = linear_slope_per_day(cpu_points)
    if cpu_slope is not None and cpu_slope >= 5.0:
        trends.append({
            **_finding(
                "warning", "CPU trend",
                f"CPU use rising {cpu_slope:.1f} pts/day "
                f"({cpu_points[0][1]:.0f}% -> {cpu_points[-1][1]:.0f}%)",
                "Correlate the climb with new workloads, scheduled jobs, or a "
                "process that is gradually doing more work."),
            "metric": "cpu_percent",
            "slope_per_day": round(cpu_slope, 3),
        })

    # --- Recurring event-log errors ---
    per_snapshot: Counter = Counter()
    total: Counter = Counter()
    for snap in snapshots:
        keys = [(e.get("source", "?"), e.get("event_id"))
                for e in snap.get("recent_errors", [])]
        per_snapshot.update(set(keys))
        total.update(keys)
    for (source, event_id), snap_count in per_snapshot.most_common():
        if snap_count >= cfg["recurring_error_min_snapshots"]:
            trends.append({
                **_finding(
                    "warning", "Event log trend",
                    f"Error {source} / event {event_id} recurred in {snap_count} of "
                    f"{len(snapshots)} snapshots ({total[(source, event_id)]} occurrences)",
                    "Recurring errors are a root cause, not noise: investigate this "
                    "source first instead of clearing individual events."),
                "metric": f"event:{source}:{event_id}",
                "slope_per_day": None,
            })

    return sorted(trends, key=lambda f: SEVERITY_ORDER[f["severity"]])


def detect_anomalies(snapshots: list[dict], config: dict | None = None) -> list[dict]:
    """Z-score flag the latest snapshot's metrics vs the history baseline.

    The baseline is every snapshot except the latest. A metric needs at
    least ``min_history_points`` baseline points and non-zero variance.
    """
    cfg = (config or load_config())["anomaly"]
    anomalies: list[dict] = []
    if len(snapshots) < cfg["min_history_points"] + 1:
        return anomalies
    baseline, latest = snapshots[:-1], snapshots[-1]

    def values(key):
        return [s[key] for s in baseline if isinstance(s.get(key), (int, float))]

    metrics: dict[str, tuple[list[float], float | None, str]] = {
        "cpu_percent": (values("cpu_percent"), latest.get("cpu_percent"), "CPU"),
        "memory_percent": (values("memory_percent"), latest.get("memory_percent"), "Memory"),
    }
    drives = sorted({d.get("drive") for s in snapshots
                     for d in s.get("disks", []) if d.get("drive")})
    for drive in drives:
        history = [v for s in baseline
                   if isinstance((v := _disk_free(s, drive)), (int, float))]
        metrics[f"disk_free_percent:{drive}"] = (
            history, _disk_free(latest, drive), f"Drive {drive} free space")

    for metric, (history, current, label) in metrics.items():
        if current is None or len(history) < cfg["min_history_points"]:
            continue
        mean = statistics.fmean(history)
        stdev = statistics.pstdev(history)
        if stdev == 0:
            continue
        z = (current - mean) / stdev
        if abs(z) < cfg["z_warning"]:
            continue
        severity = "critical" if abs(z) >= cfg["z_critical"] else "warning"
        direction = "above" if z > 0 else "below"
        anomalies.append({
            **_finding(
                severity, "Anomaly",
                f"{label} at {current}% is {abs(z):.1f} standard deviations {direction} "
                f"its history baseline (mean {mean:.1f}%, sd {stdev:.1f}, n={len(history)})",
                "Confirm whether something changed (deployment, workload, failure) "
                "at the time this metric left its normal range."),
            "metric": metric,
            "z_score": round(z, 2),
            "baseline_mean": round(mean, 2),
            "baseline_stdev": round(stdev, 2),
        })
    return sorted(anomalies, key=lambda f: SEVERITY_ORDER[f["severity"]])


# --------------------------------------------------------------------------
# Structured report (schema v1.0) and Markdown rendering
# --------------------------------------------------------------------------

def build_report(data: dict, config: dict | None = None,
                 history: list[dict] | None = None) -> dict:
    """Build the structured report dict (the --format json schema).

    Schema v1.0:
      schema_version: str
      hostname, collected_at: str | null
      status: "ACTION REQUIRED" | "NEEDS ATTENTION" | "HEALTHY"
      metrics: {cpu_percent, memory_percent, uptime_days, disks[], services[]}
      findings: [{severity, area, detail, action}]
      trends:   [finding + {metric, slope_per_day, projection_days?}]
      anomalies:[finding + {metric, z_score, baseline_mean, baseline_stdev}]
      history_snapshots: int (snapshots used for trend/anomaly analysis, 0 if none)
    """
    cfg = config or load_config()
    findings = score_health(data, cfg)
    snapshots = list(history or [])
    if data not in snapshots:
        snapshots.append(data)
    snapshots.sort(key=_sort_key)
    has_history = len(snapshots) >= 2
    trends = analyze_trends(snapshots, cfg) if has_history else []
    anomalies = detect_anomalies(snapshots, cfg) if has_history else []
    return {
        "schema_version": SCHEMA_VERSION,
        "hostname": data.get("hostname"),
        "collected_at": data.get("collected_at"),
        "status": overall_status(findings + trends + anomalies),
        "metrics": {
            "cpu_percent": data.get("cpu_percent"),
            "memory_percent": data.get("memory_percent"),
            "uptime_days": data.get("uptime_days"),
            "disks": data.get("disks", []),
            "services": data.get("services", []),
        },
        "findings": findings,
        "trends": trends,
        "anomalies": anomalies,
        "history_snapshots": len(snapshots) if has_history else 0,
    }


def _render_section(lines: list[str], title: str, items: list[dict], empty: str) -> None:
    lines += [f"## {title}", ""]
    if not items:
        lines += [empty, ""]
    for f in items:
        lines += [f"### [{f['severity'].upper()}] {f['area']}: {f['detail']}",
                  f"Suggested next step: {f['action']}", ""]


def render_markdown(data: dict, findings: list[dict],
                    trends: list[dict] | None = None,
                    anomalies: list[dict] | None = None) -> str:
    all_items = findings + (trends or []) + (anomalies or [])
    lines = [
        f"# Server health: {data.get('hostname', 'unknown host')}",
        "",
        f"- Collected: {data.get('collected_at', 'unknown')}",
        f"- Status: **{overall_status(all_items)}**",
        f"- CPU: {data.get('cpu_percent', 'n/a')}%  |  "
        f"Memory: {data.get('memory_percent', 'n/a')}%  |  "
        f"Uptime: {data.get('uptime_days', 'n/a')} days",
        "",
    ]
    _render_section(lines, "Findings", findings,
                    "No findings. All checked signals are within thresholds.")
    if trends is not None:
        _render_section(lines, "Trends", trends,
                        "No worsening trends detected across the snapshot history.")
    if anomalies is not None:
        _render_section(lines, "Anomalies", anomalies,
                        "No anomalies: latest metrics are within their history baseline.")
    return "\n".join(lines)


def render_report_markdown(report: dict) -> str:
    data = {"hostname": report["hostname"], "collected_at": report["collected_at"],
            **{k: report["metrics"][k]
               for k in ("cpu_percent", "memory_percent", "uptime_days")}}
    has_history = report["history_snapshots"] >= 2
    return render_markdown(data, report["findings"],
                           report["trends"] if has_history else None,
                           report["anomalies"] if has_history else None)


# --------------------------------------------------------------------------
# Optional LLM brief
# --------------------------------------------------------------------------

def llm_summary(report: str) -> str:
    """Optional: ask an OpenAI-compatible endpoint for a plain-English brief.

    Uses only the standard library. Requires LLM_API_KEY; LLM_BASE_URL and
    LLM_MODEL can point at any compatible provider.
    """
    key = os.environ.get("LLM_API_KEY")
    if not key:
        raise SystemExit("--llm needs LLM_API_KEY in the environment.")
    base = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")
    model = os.environ.get("LLM_MODEL", "gpt-4o-mini")
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system",
             "content": "You are an SRE assistant. Summarise this server-health "
                        "report in 5 sentences for an on-call engineer. Name the "
                        "single most urgent action first. Do not invent facts "
                        "that are not in the report."},
            {"role": "user", "content": report},
        ],
    }).encode()
    req = urllib.request.Request(
        f"{base}/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read())
    return payload["choices"][0]["message"]["content"]


# --------------------------------------------------------------------------
# HTTP API (stdlib http.server)
# --------------------------------------------------------------------------

def make_handler(config: dict):
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 (http.server API)
            if self.path == "/health":
                self._send_json(200, {"status": "ok", "schema_version": SCHEMA_VERSION})
            else:
                self._send_json(404, {"error": "not found",
                                      "routes": ["/health", "/analyze", "/trend"]})

        def do_POST(self):  # noqa: N802
            try:
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._send_json(400, {"error": "request body must be valid JSON"})
                return
            try:
                if self.path == "/analyze":
                    # Body: a snapshot, or {"snapshot": {...}, "history": [...]}
                    if isinstance(payload, dict) and "snapshot" in payload:
                        report = build_report(payload["snapshot"], config,
                                              payload.get("history"))
                    else:
                        report = build_report(payload, config)
                    self._send_json(200, report)
                elif self.path == "/trend":
                    snapshots = payload.get("snapshots") if isinstance(payload, dict) else payload
                    if not isinstance(snapshots, list) or len(snapshots) < 2:
                        self._send_json(400, {"error": '/trend needs {"snapshots": [at least 2 snapshots]}'})
                        return
                    snapshots.sort(key=_sort_key)
                    self._send_json(200, build_report(snapshots[-1], config, snapshots[:-1]))
                else:
                    self._send_json(404, {"error": "not found",
                                          "routes": ["/health", "/analyze", "/trend"]})
            except Exception as exc:  # keep the server up on bad input
                self._send_json(400, {"error": f"could not analyse input: {exc}"})

        def log_message(self, *args):  # quiet by default
            pass

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8765,
          config: dict | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(config or load_config()))
    print(f"Serving on http://{host}:{server.server_address[1]} "
          f"(GET /health, POST /analyze, POST /trend). Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return server


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", help="JSON thresholds config (merged over defaults)")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown",
                        help="Output format (default: markdown)")
    parser.add_argument("--json", action="store_true",
                        help="Shortcut for --format json (backwards compatible)")


def _emit(report: dict, args) -> int:
    if args.json or args.format == "json":
        print(json.dumps(report, indent=2))
        return 0
    text = render_report_markdown(report)
    print(text)
    if getattr(args, "llm", False):
        print("\n## On-call brief (LLM)\n")
        print(llm_summary(text))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Backwards compatibility: no subcommand => legacy analyze mode.
    if not argv or argv[0] not in ("analyze", "trend", "serve", "-h", "--help"):
        argv = ["analyze", *argv]

    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze", help="Score one snapshot (optionally with history)")
    p_analyze.add_argument("input",
                           help="Health JSON from Get-ServerHealth.ps1 (or sample/health.json)")
    p_analyze.add_argument("--history", action="append", default=[],
                           help="Directory or file of earlier snapshots for "
                                "trend/anomaly analysis (repeatable)")
    p_analyze.add_argument("--llm", action="store_true",
                           help="Append an LLM-written brief (needs LLM_API_KEY)")
    _add_common(p_analyze)

    p_trend = sub.add_parser("trend", help="Trend + anomaly analysis over multiple snapshots")
    p_trend.add_argument("inputs", nargs="+",
                         help="Snapshot files and/or directories of snapshot JSON")
    p_trend.add_argument("--llm", action="store_true",
                         help="Append an LLM-written brief (needs LLM_API_KEY)")
    _add_common(p_trend)

    p_serve = sub.add_parser("serve", help="HTTP API: GET /health, POST /analyze, POST /trend")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--config", help="JSON thresholds config (merged over defaults)")

    args = parser.parse_args(argv)
    config = load_config(getattr(args, "config", None))

    if args.command == "serve":
        serve(args.host, args.port, config)
        return 0
    if args.command == "trend":
        snapshots = load_snapshots(args.inputs)
        if len(snapshots) < 2:
            raise SystemExit("trend needs at least 2 snapshots")
        return _emit(build_report(snapshots[-1], config, snapshots[:-1]), args)
    # analyze
    data = json.loads(Path(args.input).read_text())
    history = load_snapshots(args.history) if args.history else None
    return _emit(build_report(data, config, history), args)


if __name__ == "__main__":
    sys.exit(main())
