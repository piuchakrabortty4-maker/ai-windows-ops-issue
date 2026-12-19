# Server health: DEMO-SERVER-01

- Collected: 2026-12-18T07:30:00+05:30
- Status: **ACTION REQUIRED**
- CPU: 93%  |  Memory: 71%  |  Uptime: 112 days

## Findings

### [CRITICAL] CPU: CPU at 93%
Suggested next step: Identify the top process; check for a runaway job or a stuck update before restarting anything.

### [CRITICAL] Disk: Drive C: has 8.0% free
Suggested next step: Clear temp/update caches and old logs first; then find the largest folders before extending the volume.

### [CRITICAL] Service: Spooler is Stopped, expected Running
Suggested next step: Check the service's event-log entries around the stop time; restart only after noting the failure reason.

### [INFO] Event log: 2 error(s) in the collection window
Suggested next step: Skim for new sources; a familiar recurring error is lower priority than a first-time one.

### [INFO] Patching: Uptime is 112 days
Suggested next step: Confirm patching/reboot policy for this server; long uptime often means missed security updates.

## Trends

### [CRITICAL] Disk trend: Drive C: free space falling 2.5 pts/day (18% -> 8% over 4 days); projected full in ~3.2 days at the current rate
Suggested next step: Find what is growing (logs, temp, update cache, data) and fix the growth source or extend the volume before the projection date.

### [WARNING] Disk trend: Drive D: free space falling 1.5 pts/day (52% -> 46% over 4 days); projected full in ~30.7 days at the current rate
Suggested next step: Find what is growing (logs, temp, update cache, data) and fix the growth source or extend the volume before the projection date.

### [WARNING] Memory trend: Memory use rising 3.3 pts/day (58% -> 71%)
Suggested next step: A steady climb suggests a leak: track private bytes of the top processes across restarts before adding RAM.

### [WARNING] CPU trend: CPU use rising 10.8 pts/day (42% -> 93%)
Suggested next step: Correlate the climb with new workloads, scheduled jobs, or a process that is gradually doing more work.

### [WARNING] Event log trend: Error disk / event 51 recurred in 5 of 5 snapshots (5 occurrences)
Suggested next step: Recurring errors are a root cause, not noise: investigate this source first instead of clearing individual events.

## Anomalies

### [CRITICAL] Anomaly: CPU at 93% is 13.9 standard deviations above its history baseline (mean 46.5%, sd 3.4, n=4)
Suggested next step: Confirm whether something changed (deployment, workload, failure) at the time this metric left its normal range.

