# Interview guide — AI-Assisted Windows Operations Agent

For Piu's own preparation. The honest framing that works: "I built this to
combine my Wintel/PowerShell operations background with the AI I am studying
in my MTech. It is a portfolio project on sample data, and here is what it
taught me." Interviewers respect that far more than inflated claims.

## The 60-second story

"On-call engineers drown in raw signals — CPU graphs, event logs, service
states — and the skill is knowing what matters first. I built a tool with
two layers: a PowerShell collector that snapshots a Windows server's health
as JSON, and a Python analyzer that scores findings by severity and attaches
a concrete next step to each. The key design decision was that the core is
deterministic rules, not an LLM, so it is fast, free, and unit-testable. The
LLM is an optional layer that turns the finished report into a short on-call
brief, with a prompt that forbids inventing facts. That mirrors how I think
AI should be used in operations: rules where correctness matters, models
where summarisation helps."

## Questions you should be able to answer

1. **Why not let the LLM do the whole analysis?**
   Cost, latency, non-determinism, and hallucination risk. Severity scoring
   must be reproducible and testable; summarisation is where a model adds
   value. Also: health data may be sensitive, so the tool works fully
   offline by default.

2. **How did you choose the thresholds?**
   Starting points from operational practice (disk < 10% free is urgent
   because Windows update and logging fail soon after; a stopped
   expected-running service is always critical). They are constants in one
   place, easy to tune per server role — that tuning is the real-world work.

3. **What would break first in production?**
   Single-snapshot blindness: 93% CPU for one minute is different from 93%
   for an hour. Next step is trend comparison. Also collection at fleet
   scale needs WinRM/remoting, credential handling, and deduplication.

4. **How do you stop the LLM inventing problems?**
   It only sees the finished, rule-scored report — never raw data — and the
   system prompt says to name the most urgent action first and not add
   facts. The deterministic report remains the source of truth.

5. **What did you learn?**
   Structuring operational knowledge as explicit rules forced me to write
   down judgement I normally apply implicitly. And designing the JSON
   contract between PowerShell and Python taught me to treat the interface,
   not either language, as the product.

## Things to actually do before interviews

- Run it yourself: `python3 src/analyze.py sample/health.json`, then edit
  the sample values and predict the output before running.
- Read `score_health` in `src/analyze.py` until you can explain every rule.
- Add one rule of your own (e.g. pagefile usage, pending reboot) with a
  test — then it is genuinely your code too, and you can say so.
