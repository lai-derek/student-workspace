# Troubleshooting

Commands on this page run in PowerShell from your workspace folder.

## Setup

**"The other setup files are not next to Install.cmd".** `Install.cmd` was
opened from inside the ZIP. Right-click `Student-Tools-Setup.zip`, choose
**Extract All**, and run `Install.cmd` from the extracted folder.

**Windows warns about an unverified publisher.** Downloaded files show this
once. Choose **Run** if you downloaded the ZIP from this project's Releases page.

**Setup says Python 3.14 or newer is needed.** Answer yes to the offer to
install it, or install Python 3.15 from python.org. Then run `Install.cmd` again.

**Setup says this Python has no tkinter.** Run the Python installer again,
choose **Modify**, and turn on "tcl/tk and IDLE".

**Setup stopped.** Read the message on the wizard's last page and the log in
`.student-workspace\install.log`. If the update caused a problem, setup has
already put the previous version back. Close the app's window and any running
opportunity collection, then run `Install.cmd` again.

If setup was interrupted, keep any `tools\.previous-*` folders until the
workspace works again: they hold the previous installation.

**The folder is inside a Git folder.** Setup warns because your private files
could be committed by accident. Choose a folder outside Git unless you mean it.

**"tools/NAME is a Git checkout".** That tool was installed for development.
Update it with Git and pip instead of setup.

## Opening the app

**The app shows "This page needs that link to sign in".** The tab was opened
without the launch link, for example from a bookmark or after the app stopped.
Double-click `Open Student Workspace.cmd` again, or open the `Open:` link shown
in its window if that window is still open.

**The launcher says "Student Workspace is not installed in this folder".** Run
`Install.cmd` again on the same folder.

## Checking the workspace

Open **Workspace** in the app, or run:

```powershell
.\tools\.venv\Scripts\student-workspace.exe check .
```

- **current:** everything is fine.
- **stale:** a tool needs a refresh, for example opportunities haven't been
  collected recently. The output names the tool and what to run.
- **error:** something needs fixing. The output says what.

Scripts can use the exit code: 0 current, 2 stale, 1 error.

**A tool's files are damaged.** Run `Install.cmd` again on the same folder, or:

```powershell
.\tools\.venv\Scripts\student-workspace.exe update . --reinstall
```

If `tools\.venv` itself is missing, use `Install.cmd`. Setup saves a full
backup before rebuilding it.

## Updating from PowerShell

```powershell
.\tools\.venv\Scripts\student-workspace.exe update .
```

This installs the latest version, or says you're already up to date. It backs
up your workspace first; the three most recent of these backups are kept in
`.student-workspace\backups\`. If you're updating from 2026.11.1, run it twice:
the first run updates only the parts you already had.

Versions numbered by date, such as 2026.11.1, are older than 0.4.0.
