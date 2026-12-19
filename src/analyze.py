"""Turn Windows server-health JSON into an incident summary.

The default path is deliberately offline and deterministic: rule-based
severity scoring plus remediation suggestions. An LLM summary is optional
and only runs when explicitly requested with --llm and an API key in the
environment, so the tool is useful (and testable) with no keys at all.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path


def score_health(data: dict) -> list[dict]:
    """Return findings sorted worst-first. Each: severity, area, detail, action."""
    findings: list[dict] = []

    def add(severity: str, area: str, detail: str, action: str) -> None:
        findings.append(
            {"severity": severity, "area": area, "detail": detail, "action": action}
        )

    cpu = data.get("cpu_percent")
    if cpu is not None:
        if cpu >= 90:
            add("critical", "CPU", f"CPU at {cpu}%",
                "Identify the top process; check for a runaway job or a stuck update before restarting anything.")
        elif cpu >= 75:
            add("warning", "CPU", f"CPU at {cpu}%",
                "Watch the trend for 15 minutes; correlate with scheduled tasks and patching windows.")

    mem = data.get("memory_percent")
    if mem is not None:
        if mem >= 90:
            add("critical", "Memory", f"Memory at {mem}%",
                "Find the largest working sets; check for a leak (steadily growing private bytes) before adding RAM.")
        elif mem >= 80:
            add("warning", "Memory", f"Memory at {mem}%",
                "Review top consumers and pagefile usage; confirm this is not the normal peak for this server.")

    for disk in data.get("disks", []):
        free = disk.get("free_percent")
        if free is None:
            continue
        drive = disk.get("drive", "?")
        if free < 10:
            add("critical", "Disk", f"Drive {drive} has {free}% free",
                "Clear temp/update caches and old logs first; then find the largest folders before extending the volume.")
        elif free < 20:
            add("warning", "Disk", f"Drive {drive} has {free}% free",
                "Schedule cleanup and check log rotation; forecast when it reaches 10% at the current growth rate.")

    for svc in data.get("services", []):
        if svc.get("expected_running") and svc.get("status", "").lower() != "running":
            add("critical", "Service",
                f"{svc.get('name', 'unknown')} is {svc.get('status', 'unknown')}, expected Running",
                "Check the service's event-log entries around the stop time; restart only after noting the failure reason.")

    errors = data.get("recent_errors", [])
    if len(errors) >= 20:
        add("warning", "Event log", f"{len(errors)} errors in the collection window",
            "Group by source/event ID; fix the most frequent source first instead of chasing individual events.")
    elif errors:
        add("info", "Event log", f"{len(errors)} error(s) in the collection window",
            "Skim for new sources; a familiar recurring error is lower priority than a first-time one.")

    uptime = data.get("uptime_days")
    if uptime is not None and uptime > 90:
        add("info", "Patching", f"Uptime is {uptime} days",
            "Confirm patching/reboot policy for this server; long uptime often means missed security updates.")

    order = {"critical": 0, "warning": 1, "info": 2}
    return sorted(findings, key=lambda f: order[f["severity"]])


def overall_status(findings: list[dict]) -> str:
    severities = {f["severity"] for f in findings}
    if "critical" in severities:
        return "ACTION REQUIRED"
    if "warning" in severities:
        return "NEEDS ATTENTION"
    return "HEALTHY"


def render_markdown(data: dict, findings: list[dict]) -> str:
    lines = [
        f"# Server health: {data.get('hostname', 'unknown host')}",
        "",
        f"- Collected: {data.get('collected_at', 'unknown')}",
        f"- Status: **{overall_status(findings)}**",
        f"- CPU: {data.get('cpu_percent', 'n/a')}%  |  "
        f"Memory: {data.get('memory_percent', 'n/a')}%  |  "
        f"Uptime: {data.get('uptime_days', 'n/a')} days",
        "",
        "## Findings",
        "",
    ]
    if not findings:
        lines.append("No findings. All checked signals are within thresholds.")
    for f in findings:
        lines += [
            f"### [{f['severity'].upper()}] {f['area']}: {f['detail']}",
            f"Suggested next step: {f['action']}",
            "",
        ]
    return "\n".join(lines)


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Health JSON from Get-ServerHealth.ps1 (or sample/health.json)")
    parser.add_argument("--llm", action="store_true",
                        help="Append an LLM-written brief (needs LLM_API_KEY)")
    parser.add_argument("--json", action="store_true",
                        help="Print findings as JSON instead of Markdown")
    args = parser.parse_args(argv)

    data = json.loads(Path(args.input).read_text())
    findings = score_health(data)

    if args.json:
        print(json.dumps({"status": overall_status(findings),
                          "findings": findings}, indent=2))
        return 0

    report = render_markdown(data, findings)
    print(report)
    if args.llm:
        print("\n## On-call brief (LLM)\n")
        print(llm_summary(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
