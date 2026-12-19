# Interview guide — AI-Assisted Windows Operations Agent

For Piu's own preparation. The honest framing that works: "I built this to
combine my Wintel/PowerShell operations background with the AI I am studying
in my MTech. It is a portfolio project on sample data, and here is what it
taught me." Interviewers respect that far more than inflated claims.

## The 60-second story

"On-call engineers drown in raw signals — CPU graphs, event logs, service
states — and the skill is knowing what matters first. I built a tool with
three layers. A PowerShell collector snapshots a Windows server's health as
JSON. A Python analyzer scores findings by severity with deterministic,
config-driven rules and attaches a concrete next step to each. On top of a
history of snapshots it adds statistics: least-squares trend detection —
for example disk free space falling 2.5 points a day, projected full in
about three days — and z-score anomaly detection, so a CPU spike is judged
against that server's own baseline, not a global threshold. The LLM is an
optional final layer that turns the finished report into a short on-call
brief, with a prompt that forbids inventing facts. That mirrors how I think
AI should be used in operations: rules and statistics where correctness
matters, models where summarisation helps."

## Talking points (the advanced features)

- **Trend analysis:** least-squares slope per metric over timestamped
  snapshots. Disk slope converts directly into a days-until-full projection
  (`latest_free / |slope|`), which is the number an operator actually acts
  on. Memory rising steadily is the classic leak signature. Recurring
  event-log errors are counted across snapshots — same source/event ID in
  ≥3 snapshots is a root cause, not noise.
- **Anomaly detection:** z-score of the latest reading vs the mean and
  population standard deviation of its history; needs ≥4 baseline points
  and non-zero variance, flags at |z| ≥ 2.5 (warning) / ≥ 4 (critical).
  In the sample data, CPU 93% after four days around 42–51% is a 13.9σ
  anomaly — clearly an incident, not the server's norm.
- **Config-driven thresholds:** all cut-offs (rules, trend sensitivities,
  anomaly z limits) live in a JSON config deep-merged over defaults, so
  tuning per server role is data, not a code change.
- **Structured output:** a versioned JSON schema (v1.0) alongside Markdown,
  so other tools can consume findings/trends/anomalies programmatically.
- **HTTP API:** stdlib `http.server`, `GET /health`, `POST /analyze`,
  `POST /trend`, localhost by default, no auth (say so honestly).
- **Engineering hygiene:** 22 pytest tests, a GitHub Actions CI workflow for Python 3.11/3.12, zero runtime dependencies, backwards-compatible CLI.

## Questions you should be able to answer

1. **Why not let the LLM do the whole analysis?**
   Cost, latency, non-determinism, and hallucination risk. Severity scoring
   must be reproducible and testable; summarisation is where a model adds
   value. Also: health data may be sensitive, so the tool works fully
   offline by default.

2. **How did you choose the thresholds?**
   Starting points from operational practice (disk < 10% free is urgent
   because Windows update and logging fail soon after; a stopped
   expected-running service is always critical). They are config now, not
   constants — per-role tuning is the real-world work.

3. **Why linear regression for trends? What are its limits?**
   It is simple, explainable, and robust enough for short windows; the
   slope has a direct operational meaning (points/day, days until full).
   Limits: it assumes a constant rate, is sensitive to outliers and to
   step changes (a one-off cleanup looks like a trend), and says nothing
   about seasonality. Next steps would be robust regression or
   seasonality-aware baselines.

4. **Why z-scores for anomalies? When do they mislead?**
   They judge a server against its own history, which fixed thresholds
   cannot. They mislead when the baseline is short, non-stationary
   (gradual growth inflates the standard deviation), or seasonal — a
   Monday logon storm would flag every week. Mitigations: minimum history,
   variance floor, and eventually hour-of-week baselines.

5. **What would break first in production?**
   Collection at fleet scale: WinRM/remoting, credential handling,
   clock skew between machines, deduplicating one root cause across many
   servers, and storing history properly instead of a folder of JSON.
   The analysis layer would survive; the plumbing around it is the work.

6. **How do you stop the LLM inventing problems?**
   It only sees the finished, rule-scored report — never raw data — and the
   system prompt says to name the most urgent action first and not add
   facts. The deterministic report remains the source of truth.

7. **Why no dependencies / no web framework?**
   The tool should run on any jump host with Python. Stdlib-only keeps it
   auditable and removes supply-chain risk; `http.server` is enough for a
   localhost API, and I would reach for a framework only with auth,
   concurrency, or routing needs beyond three endpoints.

8. **What did you learn?**
   Structuring operational knowledge as explicit rules forced me to write
   down judgement I normally apply implicitly. Adding trends taught me that
   rate of change is usually the real signal. And designing the JSON
   contract between PowerShell and Python taught me to treat the interface,
   not either language, as the product.

## Things to actually do before interviews

- Run it yourself: `python3 src/analyze.py trend sample/history`, then edit
  the sample history values and predict the trend/anomaly output before
  running.
- Read `analyze_trends` and `detect_anomalies` in `src/analyze.py` until
  you can explain the slope and z-score maths on a whiteboard.
- Add one rule or trend of your own (e.g. pagefile usage, pending reboot,
  service flapping across snapshots) with a test — then it is genuinely
  your code too, and you can say so.
