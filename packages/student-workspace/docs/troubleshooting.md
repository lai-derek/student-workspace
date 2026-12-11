# Troubleshooting

Commands on this page run in PowerShell from your workspace folder. They use the
app's own Python; with the app in its default place, set it once per window:

```powershell
$py = "$env:LOCALAPPDATA\Student Workspace\App\python\python.exe"
```

If you installed the app somewhere else, use `python\python.exe` in that folder.
`& $py -m student_workspace.cli` is the `student-workspace` command.

## Installing

**Windows says it protected your PC.** The installer isn't code-signed yet.
Choose **More info**, then **Run anyway**, if you downloaded it from this
project's Releases page.

**Setup says the folder needs administrator rights.** The app installs for your
account only. Choose a folder in your own profile, such as the suggested
`%LOCALAPPDATA%\Student Workspace\App`.

**Setup warns about OneDrive.** Syncing can change the program's files while it
runs or updates. Choose a folder OneDrive doesn't sync.

**Setup says something is still running from Student Workspace's folder.** A
daily opportunity collection or another part of the app is still working. Wait
for it to finish, then choose **Retry**. Setup never stops it in the middle.

**The app is damaged or won't start.** Run the installer again on the same
folder; it replaces the program and leaves your workspace alone.

## Opening the app

**The app says it couldn't open the workspace.** The page shows what failed and
where the full log is (`%LOCALAPPDATA%\Student Workspace\logs\server.log`). Use
**Workspace → Open workspace…** to choose the folder again, or run the installer
again if the message says the app's Python is missing.

**"This workspace was made by a version of Student Workspace before 0.6.0".** Workspaces from
earlier versions aren't supported. Create a new workspace and move your files
into it.

**"This workspace was updated by a newer version of Student Workspace".** Install that
version, or restore the backup the app offers: it was made before the newer
version changed the workspace. Changes made since then are lost, though a copy
of the current state is saved first.

**The folder is inside a Git folder.** The app warns because your private files
could be committed by accident. Choose a folder outside Git unless you mean it.

## Checking the workspace

Open **Workspace** in the app, or run:

```powershell
& $py -m student_workspace.cli check .
```

- **current:** everything is fine.
- **stale:** something needs a refresh, for example opportunities haven't been
  collected recently, or the workspace's data needs updating. The output names
  the tool and what to run.
- **error:** something needs fixing. The output says what.

Scripts can use the exit code: 0 current, 2 stale, 1 error.

**The command line says the workspace needs migrating.** The app updates the
workspace's data when it opens it. From PowerShell, run:

```powershell
& $py -m student_workspace.cli migrate .
```

It backs up the workspace to `.student-workspace\backups\` first (the three most
recent are kept) and restores that backup if the check finds a new error.
