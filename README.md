# AI-Assisted Windows Operations Agent

A small tool that turns Windows server health snapshots into a prioritised
incident summary: what is wrong, how bad it is, what is getting worse, and
what to do first.

It bridges two worlds I work between — Windows/Wintel operations automation
(PowerShell) and applied AI. The design choice that matters: **the default
path needs no AI at all.** Deterministic rules score severity and suggest
remediation, statistics (linear-regression trends, z-score anomalies) add
history awareness, and an LLM brief is an optional layer on top for a
plain-English on-call summary — never a dependency, and instructed not to
invent facts beyond the report.

> Status: a personal learning/portfolio project, built to practise combining
> operations automation with applied AI/ML concepts from my MTech. Sample
> data is included; it has not run against production servers. Pure Python
> standard library — zero dependencies.

## Architecture

```
Get-ServerHealth.ps1            analyze.py
Windows server  ──JSON──▶  ┌─────────────────────────────────────────┐
CPU, memory, disks,        │ score_health()   deterministic rules,   │
services, event errors,    │                  config-driven thresholds│
uptime                     │ analyze_trends() least-squares slopes:  │
                           │                  disk fill rate +       │
  snapshot history  ──────▶│                  days-until-full,       │
  (folder of JSON,         │                  memory/CPU drift,      │
   one per collection)     │                  recurring event errors │
                           │ detect_anomalies() z-score of latest    │
                           │                  vs history baseline    │
                           │ build_report()   schema v1.0 dict       │
                           └──────────────┬──────────────────────────┘
                                          ▼
                        Markdown report  |  JSON (schema v1.0)
                        HTTP API (serve) |  optional LLM brief (--llm)
```

1. **Collect** — `scripts/Get-ServerHealth.ps1` gathers CPU, memory, disk
   free space, watched-service state, recent System-log errors, and uptime
   into one JSON snapshot. Collect on a schedule and keep the files: that
   folder becomes the history.
2. **Score** — `score_health()` applies thresholds from a JSON config
   (e.g. CPU ≥ 90% or a stopped expected-running service is critical;
   disk < 10% free is critical) and attaches a concrete next step to every
   finding, written the way an experienced operator would phrase it.
3. **Trend** — `analyze_trends()` fits least-squares slopes over the
   snapshot history: disk free-space fill rate with a projected
   days-until-full date, memory-pressure drift (a leak signature), CPU
   climb, and event-log errors recurring across snapshots.
4. **Anomalies** — `detect_anomalies()` z-scores the latest reading of each
   metric against the mean/standard deviation of its history, so "CPU 93%"
   becomes "CPU 93%, 13.9σ above its baseline" — a spike, not a norm.
5. **Brief (optional)** — with `--llm`, the finished report is sent to an
   OpenAI-compatible endpoint for a five-sentence summary that leads with
   the most urgent action.

## Try it

No Windows machine or API key needed — sample data is included, including a
five-day history (`sample/history/`) where drive C: fills up:

```bash
# Single snapshot (original behaviour)
python3 src/analyze.py sample/health.json

# Trend + anomaly analysis over the sample history
python3 src/analyze.py trend sample/history

# One snapshot scored in the context of its history
python3 src/analyze.py analyze sample/health.json --history sample/history

# Structured JSON output (schema v1.0, see below)
python3 src/analyze.py trend sample/history --format json

# Custom thresholds
python3 src/analyze.py analyze sample/health.json --config config/thresholds.example.json
```

The generated sample report (findings + trends + anomalies) is in
[`examples/sample-report.md`](examples/sample-report.md). Headline from the
sample data: C: free space falling 2.5 points/day, projected full in
~3.2 days; memory rising 3.3 points/day; CPU a 13.9σ anomaly; a disk error
recurring in all 5 snapshots.

On a Windows server:

```powershell
.\scripts\Get-ServerHealth.ps1 -OutFile health.json
python src\analyze.py health.json
```

## HTTP API

```bash
python3 src/analyze.py serve --port 8765
curl http://127.0.0.1:8765/health
curl -X POST http://127.0.0.1:8765/analyze -d @sample/health.json
curl -X POST http://127.0.0.1:8765/trend \
  -d '{"snapshots": [ ...snapshot objects... ]}'
```

`POST /analyze` also accepts `{"snapshot": {...}, "history": [...]}`.
Responses are the schema-v1.0 report. Binds to localhost by default; there
is no authentication, so do not expose it beyond a trusted network.

## Configuration

Thresholds are data, not constants. Copy
[`config/thresholds.example.json`](config/thresholds.example.json), edit any
subset of keys, and pass `--config`. Omitted keys keep the defaults:

```json
{ "cpu": {"warning": 75, "critical": 90},
  "disk_free": {"warning": 20, "critical": 10},
  "trend": {"disk_days_until_full_critical": 7},
  "anomaly": {"z_warning": 2.5, "z_critical": 4.0} }
```

## JSON output schema (v1.0)

```jsonc
{
  "schema_version": "1.0",
  "hostname": "DEMO-SERVER-01",
  "collected_at": "2026-12-18T07:30:00+05:30",
  "status": "ACTION REQUIRED",        // | "NEEDS ATTENTION" | "HEALTHY"
  "metrics": { "cpu_percent": 93, "memory_percent": 71, "uptime_days": 112,
               "disks": [...], "services": [...] },
  "findings":  [{ "severity": "critical|warning|info", "area": "...",
                  "detail": "...", "action": "..." }],
  "trends":    [{ ...finding, "metric": "disk_free_percent:C:",
                  "slope_per_day": -2.5, "projection_days": 3.2 }],
  "anomalies": [{ ...finding, "metric": "cpu_percent", "z_score": 13.9,
                  "baseline_mean": 46.5, "baseline_stdev": 3.4 }],
  "history_snapshots": 5              // 0 when no history was used
}
```

## Optional LLM brief

Any OpenAI-compatible provider:

```bash
export LLM_API_KEY=<your key>
export LLM_BASE_URL=https://api.openai.com/v1   # default
export LLM_MODEL=gpt-4o-mini                    # default
python3 src/analyze.py trend sample/history --llm
```

## Tests

22 tests covering rules, config merging, trend slopes/projections,
recurring errors, anomaly detection, the JSON schema, the CLI, and the HTTP
API.  A GitHub Actions workflow for Python 3.11/3.12 is included at
`.github/workflows/tests.yml` (also copied to `docs/github-actions-tests.yml`
for manual setup if your token lacks the `workflows` permission).

```bash
python3 -m pytest tests/ -q
```

## Design decisions

- **Rules and statistics first, LLM last.** Severity, trends and anomalies
  must be reproducible and unit-testable; summarisation is where a model
  adds value. The tool is fully useful offline with no API key.
- **Rate of change beats a single reading.** 93% CPU for a minute is
  different from 93% after a week at 45%. Trends and z-scores encode that.
- **Thresholds as config.** Every environment tunes differently; the
  defaults are starting points from operational practice, not truth.
- **Zero dependencies.** Standard library only (including the HTTP server),
  so it runs anywhere Python does and the whole thing is auditable.
- **The JSON contract is the product.** PowerShell collects, Python
  analyses; either side can be replaced without touching the other.

## What I would build next

- Fleet collection over WinRM with one combined report, deduplicating the
  same root cause across machines.
- Seasonality-aware baselines (hour-of-day / day-of-week) so anomaly
  detection does not flag the Monday-morning logon storm.
- A local/small model option so health data never leaves the network.
- Guardrailed auto-remediation for the safest actions only (e.g. restarting
  a named service), always with a human approval step and an audit log.
