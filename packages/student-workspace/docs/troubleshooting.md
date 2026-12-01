# Troubleshooting

**"The other setup files are not next to Install.cmd".** `Install.cmd` was
opened from inside the ZIP. Right-click `Student-Tools-Setup.zip`, choose
Extract All, and run `Install.cmd` from the extracted folder.

**Setup says Python 3.14 or newer is needed.** Install Python 3.15 from
python.org (or answer yes to the winget offer), then run `Install.cmd` again.

**Setup says this Python has no tkinter.** Run the Python installer again,
choose Modify, and enable "tcl/tk and IDLE".

**Windows warns about an unverified publisher.** Files downloaded from the
internet show this once; choose Run if you downloaded the ZIP from the
student-workspace Releases page.

**Setup stopped.** Read the message on the last page and
`.student-workspace/install.log`. The installer in this checkout rolls back
the tools if the final workspace check reports an error. A stale check after a
successful install means a tool needs a refresh. Close any open dashboard or
running collection before retrying setup.

If the process was interrupted, any `tools/.previous-*` folders contain files
from the previous installation. Keep them while recovering the workspace.

**A tool's files are damaged and `tools\.venv` still works.** Run `Install.cmd`
again on the same folder, or run
`.\tools\.venv\Scripts\student-workspace.exe update . --reinstall` in PowerShell
from your workspace.

**The tools environment or its launcher is missing.** The 2026.11.1 installer
requires that launcher to make a backup before repair. Restore a saved backup
into a fresh workspace using [backup and recovery](recovery.md#backup-and-restore),
or use the repaired source installer with the current published packages.
From PowerShell in this source checkout, run:

```powershell
$workspace = Read-Host "Full path to the workspace to repair"
py -3.15 .\packages\student-workspace\src\student_workspace\installer.py $workspace
```

The source installer creates a temporary backup command, saves a full backup,
then rebuilds the tools environment.

**The app shows "This page needs that link to sign in".** The browser tab was
opened without the launch link, for example from a bookmark or after the app
stopped. If the launcher window is still open, open the `Open:` link it shows.
Otherwise double-click `Open Student Workspace.cmd` again.

**The launcher says "Student Workspace is not installed in this folder".** The
app in `tools\.venv` is missing. Run `Install.cmd` again on the same folder.

**"tools/NAME is a Git checkout".** That tool was installed for development;
update it with Git and pip instead of setup.

**The folder is inside a Git folder.** Setup and `student-workspace audit` warn
about this because private files could be committed by accident. Choose a folder
outside Git unless you intend it; an audit error means private files are
actually tracked.

**`student-workspace check` says `stale`.** A tool needs a refresh, for
example collection hasn't run recently or generated files need rebuilding; the
output names the tool and what to run. `error` is a problem to fix first. (For
scripts: exit code 0 is current, 2 stale, 1 error.)

**Updating from PowerShell instead of the wizard.** From the workspace folder,
`.\tools\.venv\Scripts\student-workspace.exe update .` installs the latest
release, or says you're already current. Like the wizard, it backs up first;
setup keeps the three most recent of these backups in
`.student-workspace\backups\`.
