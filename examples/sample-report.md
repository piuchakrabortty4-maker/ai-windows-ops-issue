# Server health: DEMO-SERVER-01

- Collected: 2026-12-18T07:30:00+05:30
- Status: **ACTION REQUIRED**
- CPU: 93%  |  Memory: 71%  |  Uptime: 112 days

## Findings

### [CRITICAL] CPU: CPU at 93%
Suggested next step: Identify the top process; check for a runaway job or a stuck update before restarting anything.

### [CRITICAL] Disk: Drive C: has 8% free
Suggested next step: Clear temp/update caches and old logs first; then find the largest folders before extending the volume.

### [CRITICAL] Service: Spooler is Stopped, expected Running
Suggested next step: Check the service's event-log entries around the stop time; restart only after noting the failure reason.

### [INFO] Event log: 2 error(s) in the collection window
Suggested next step: Skim for new sources; a familiar recurring error is lower priority than a first-time one.

### [INFO] Patching: Uptime is 112 days
Suggested next step: Confirm patching/reboot policy for this server; long uptime often means missed security updates.

