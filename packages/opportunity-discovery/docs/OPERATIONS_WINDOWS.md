# Collection on Windows

Opportunity Discovery is part of the Student Workspace app: install it with
`Student-Workspace_<version>_x64-setup.exe` from the
[latest release](https://github.com/lai-derek/student-workspace/releases/latest).
The app updates itself and never changes your workspace while doing so.

Collector data lives in your workspace, not in the app's folder:

| Path | Contents |
| --- | --- |
| `.student-workspace/opportunity-discovery/data/` | SQLite database and fetch cache |
| `.student-workspace/opportunity-discovery/output/` | exports, `source_health.json`, `run_summary.json` |
| `.student-workspace/opportunity-discovery/logs/` | scheduled-run logs |

The collector configuration (`config/default.toml`) and source registry
(`config/sources.toml`) belong to the app, in
`packages\opportunity-discovery\` in its install folder, and are replaced on
update. Propose source changes to the repository instead of editing the
installed copy.

## Run collection

Use **Check for new roles** in **Opportunities**. **Pause** keeps the sources already
checked, and **Resume collection** checks only the rest. A collection paused for
more than 24 hours starts over. From PowerShell in the workspace folder, with
the app in its default place:

```powershell
$py = "$env:LOCALAPPDATA\Student Workspace\App\python\python.exe"
& $py -m opportunity_discovery.cli --workspace . run
```

The first run checks every source and takes about 10 minutes; later runs reuse
cached responses and are faster. It ends with a one-line summary of sources
checked and leads found. A source that succeeded recently isn't checked again
until it's due, so running collection twice in a row mostly retries sources
that failed last time.

## Daily collection

Turn on **Collect new opportunities daily at 7:30** in **Workspace** in the app
(it's off until you do). It adds a Task Scheduler task that runs only
`scripts\run.ps1` for that workspace, with the app's own Python: collection, not
AI review, and it never changes code, source rules or configuration. Turning it
off removes the task, and uninstalling the app removes it too.

The task is named `Student Workspace - Opportunity Discovery`; turning it on for
another workspace replaces it, so one computer collects for one workspace at a
time. If the app moves to another folder, it updates the task the next time it
opens that workspace.

`& $py -m opportunity_discovery.cli check .` (also part of
`student-workspace check`) reports collection as stale after three days without
a new export. For failed runs, check the newest `logs\run-YYYYMMDD.log` and
`output\source_health.json` under `.student-workspace\opportunity-discovery\`. Some sources can
fail while a run still succeeds; their earlier results are retained. See
[Troubleshooting](TROUBLESHOOTING.md) for common errors and
[Private workspace operations](PRIVATE_WORKSPACE_OPERATIONS.md) for review commands.
