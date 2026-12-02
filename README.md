# Student Workspace

A private folder on your computer where your AI agent (Claude Code or Codex) and
a few local tools work with your own material: resumes, transcripts, notes and
applications. Student Workspace sets up the folder, installs and updates the
tools, keeps track of the documents you save, makes backups, and gives your
agent instructions for writing applications. You bring the AI agent; the tools
run locally.

It installs as one app with:

- [Application Studio](#application-studio): build, tailor and download resumes.
- [Applications](packages/student-workspace/docs/applications.md): one record per application, with its status, deadline, posting, resume, drafts, reviews and a copy of what you sent.
- [Opportunity Discovery](packages/opportunity-discovery): collect and rank internships, research positions, programs and events, and add postings you find.
- [Academic Planning](packages/academic-planning): UCLA course plans and section schedules.
- [Context, plans and search](packages/student-workspace/docs/context.md): your agent finds your notes and keeps your plans in one place.

Each part creates records only when you first use it.

## Install (Windows)

You need Python 3.14 or newer (3.15 recommended). If setup can't find Python,
it offers to install it with winget. Bring an agent that can read files and run
commands for application drafts and planning.

1. Download [Student-Tools-Setup.zip](https://github.com/lai-derek/student-workspace/releases/latest/download/Student-Tools-Setup.zip) and extract it (right-click, Extract All).
2. In the extracted folder, double-click `Install.cmd`.
3. In the wizard, choose a folder (default `Documents\Student Workspace`). Daily
   collection of opportunities stays off unless you check it. Select **Open
   folder** on the last page to find your workspace.

Your files stay in that folder. The installed code goes in its `tools/`
subfolder.

Student Workspace now uses its own version number, starting with 0.4.0.
Releases through 2026.11.1 were numbered by date; 0.4.0 is newer than all of them.

## Use

Open the workspace folder in your AI agent and ask it to help you draft an
application, "find internships for me" or "plan winter". The generated
`WORKSPACE.md` tells the agent how the folder and tools work. Double-click
**Open Student Workspace.cmd** to open the app in your browser.

To check the setup from PowerShell in the workspace folder:

```powershell
.\tools\.venv\Scripts\student-workspace.exe check .
```

It prints `workspace check: current` when all is well. Otherwise it names the
tool that needs attention and what to do.

### Applications and opportunities

**Opportunities** has your board: recommendations, saved items, Explore for the
whole collection, and **Add a posting** for one you found yourself. **Start
application** creates the application's folder and record; it then appears in
**Applications** with its status, deadline, next action and posting. The
application page also shows its drafts with a preview, reviews of your agent's
wording and documents, and **Record submission**, which keeps an unchanging copy
of what you sent. See
[applications, submissions and reviews](packages/student-workspace/docs/applications.md).

### Application Studio

In **Resumes**, select **New resume**. Start with a blank resume, import a
Jake-style LaTeX file, or choose **Copy an existing resume** under **Start
from**. A resume has its own name and doesn't belong to an application; an
application links to one version of it, and one version can serve several. In
the editor, select **Pin as a starting point** to put that version at the top of
the copy picker. Double-click bullets in the preview to edit them. **Download
PDF** and **Download .typ** save the file wherever you choose. **Screening
checks** checks PDF readability and the terms of a posting your resume covers.

To ask your own agent for alternatives, use **Agent handoff**. Give it the
saved `HANDOFF.md`, then refresh the request list and select **Review wording**.
Nothing is saved until you choose Use or Keep for a suggestion.

## Update

Download the latest `Student-Tools-Setup.zip` again and run `Install.cmd` on
the same folder. Setup backs up the workspace first, updates every part
(including any you didn't have) and restores the previous tools if the final
check reports an error. A part that is new to your workspace starts with no
records and daily collection off. Run the workspace check above after an
update. See [troubleshooting](packages/student-workspace/docs/troubleshooting.md)
if the tools environment is missing or setup reports a problem.

## Run from source

With Python 3.15 and Node.js 24 installed, open PowerShell in the repository:

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e packages/student-workspace -e packages/opportunity-discovery -e packages/academic-planning
npm.cmd ci --prefix frontend
npm.cmd run build --prefix frontend
$demo = Join-Path $env:TEMP ("student-workspace-demo-" + [guid]::NewGuid())
.\.venv\Scripts\student-workspace.exe init $demo
foreach ($tool in "academic-planning", "opportunity-discovery") {
    .\.venv\Scripts\student-workspace.exe register $demo (Resolve-Path "packages/$tool").Path
}
.\.venv\Scripts\student-workspace.exe serve $demo
```

Keep the PowerShell window open while using the app.

More: [backup and recovery](packages/student-workspace/docs/recovery.md),
[application drafts](packages/student-workspace/docs/applications.md),
[troubleshooting](packages/student-workspace/docs/troubleshooting.md) (including updating from PowerShell),
[validation](packages/student-workspace/VALIDATION.md),
[updates plan](docs/app-updates-plan.md), [decisions](docs/decisions.md).

## Repository layout

One app and one version, made of separate Python packages:

- `packages/student-workspace/`: the core (setup, workspace state, backups, the application record, submissions and reviews, agent requests, Application Studio, the local app, shared skills) and the setup wizard in `installer/`.
- `packages/opportunity-discovery/`, `packages/academic-planning/`: the tools.
- `scripts/build_release.py`: builds one tested release of all packages.

MIT license; see [LICENSE](LICENSE).
