# AI-Assisted Windows Operations Agent

A small tool that turns a Windows server health snapshot into a prioritised
incident summary: what is wrong, how bad it is, and what to do first.

It bridges two worlds I work between — Windows/Wintel operations automation
(PowerShell) and applied AI. The design choice that matters: **the default
path needs no AI at all.** Deterministic rules score severity and suggest
remediation, so the report is fast, free, and testable. An LLM brief is an
optional layer on top for a plain-English on-call summary — never a
dependency, and it is instructed not to invent facts beyond the report.

> Status: a personal learning/portfolio project, built to practise combining
> operations automation with LLM tooling. Sample data is included; it has
> not run against production servers.

## How it works

```
Get-ServerHealth.ps1          analyze.py                 (optional)
Windows server  ──JSON──▶  rule-based scoring  ──▶  Markdown report
CPU, memory, disks,        critical > warning        + LLM on-call brief
services, event errors,    > info, each finding      (--llm, any
uptime                     with a next step           OpenAI-compatible API)
```

1. **Collect** — `scripts/Get-ServerHealth.ps1` gathers CPU, memory, disk
   free space, watched-service state, recent System-log errors, and uptime
   into one JSON snapshot.
2. **Score** — `src/analyze.py` applies thresholds (e.g. CPU ≥ 90% or a
   stopped expected-running service is critical; disk < 20% free is a
   warning) and attaches a concrete next step to every finding, written the
   way an experienced operator would phrase it.
3. **Brief (optional)** — with `--llm`, the finished report is sent to an
   OpenAI-compatible endpoint for a five-sentence summary that leads with
   the most urgent action.

## Try it

No Windows machine or API key needed — sample data is included:

```bash
python3 src/analyze.py sample/health.json
python3 src/analyze.py sample/health.json --json
```

On a Windows server:

```powershell
.\scripts\Get-ServerHealth.ps1 -OutFile health.json
python src\analyze.py health.json
```

Optional LLM brief (any OpenAI-compatible provider):

```bash
export LLM_API_KEY=...            # required only for --llm
export LLM_BASE_URL=https://api.openai.com/v1   # default
export LLM_MODEL=gpt-4o-mini                    # default
python3 src/analyze.py sample/health.json --llm
```

## Tests

```bash
python3 -m pytest tests/ -q
```

## What I would build next

- Trend awareness: compare against the previous snapshot so "CPU 93%" becomes
  "CPU 93%, up from 40% an hour ago" — rate of change beats a single reading.
- A local/small model option so health data never leaves the network.
- Scheduled collection across a server fleet with one combined report,
  deduplicating the same root cause across machines.
- Guardrailed auto-remediation for the safest actions only (e.g. restarting
  a named service), always with a human approval step and an audit log.
