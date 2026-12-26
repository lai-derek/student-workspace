# Troubleshooting

## Installation

Setup problems (Python, the wizard, updates) are covered in the
[Student Workspace troubleshooting notes](https://github.com/lai-derek/student-workspace/blob/main/packages/student-workspace/docs/troubleshooting.md).
Setup keeps a log in `.student-workspace/install.log`.

## Running and viewing results

**Opportunities shows an error instead of the board.** The message names what
failed; the rest of the app keeps working. Run the Student Workspace setup again
for this workspace if it says the tool has no section in the app.

**Your AI cannot read files or run commands.** Open the workspace as a project
in a tool with local file access and command execution. Opportunity review also
needs web access. You can still open Opportunities in the app and search collected leads
in All roles.

**`opdisc` is not recognized.** The app has no `opdisc` command on `PATH`. Use its Python: `& "$env:LOCALAPPDATA\Student Workspace\App\python\python.exe" -m opportunity_discovery.cli` (written `opdisc` below), or `python\python.exe` in the folder where you installed the app.

**All roles says no leads are collected yet.** Collection hasn't run in this workspace. Ask your AI to create your first board, or use **Check for new roles** in **Opportunities** (about 10 minutes the first time), then reload the page.

**For you is empty.** It needs imported review decisions. Check **All roles** for the current public queue. If All roles says its export is unavailable, use **Check for new roles** and check `.student-workspace\opportunity-discovery\output\source_health.json`.

**A scheduled run failed.** Check the newest `.student-workspace\opportunity-discovery\logs\run-YYYYMMDD.log` and `output\source_health.json` beside it. Result code `1` means every source the run tried failed and none is still current from a recent successful check (for example, no internet connection); `2` means a configuration or workflow error; `3` means another run is active. A partial source failure can still return `0`; check the health file for details.

**`another run appears active`.** Confirm no collection process is running before removing `.student-workspace\opportunity-discovery\data\run.lock`. A stale lock normally clears itself after a crashed process exits.

**`unrecognized arguments: --quiet` or `--json`.** Put these options before the command: `opdisc --quiet --workspace . run` or `opdisc --json --workspace . source-health`.

For a source whose format or rate limit has changed, see [adapter and source diagnostics](ADAPTERS.md).
