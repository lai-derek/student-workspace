# Student Workspace

A private folder on your computer where a local app, a few tools and AI work
with your own material: resumes, transcripts, notes and applications. Student
Workspace sets up the folder, installs and updates the tools, keeps track of the
documents you save, makes backups, and helps you write and fill in applications.
AI is optional: connect your ChatGPT account or an OpenAI API key in the app, or
open the folder in your own agent (Claude Code or Codex). Without either, the
tools still work.

It installs as one app with:

- [AI in the app](#ai-in-the-app): read postings, tailor resumes, draft answers and fill in application forms, with every change shown to you first.
- [Application Studio](#application-studio): build, tailor and download resumes.
- [Applications](packages/student-workspace/docs/applications.md): one record per application, with its status, deadline, posting, resume, drafts, reviews and a copy of what you sent.
- [Opportunity Discovery](packages/opportunity-discovery): collect and rank internships, research positions, programs and events, and add postings you find.
- [Academic Planning](packages/academic-planning): UCLA course plans and section schedules.
- [Context, plans and search](packages/student-workspace/docs/context.md): your agent finds your notes and keeps your plans in one place.

Each part creates records only when you first use it.

## Install (Windows)

You need Python 3.14 or newer (3.15 recommended). If setup can't find Python,
it offers to install it with winget. For AI, you need a ChatGPT account or an
OpenAI API key, or your own agent that can read files and run commands. Filling
in application forms uses Google Chrome, or Microsoft Edge if Chrome isn't
installed.

1. Download [Student-Tools-Setup.zip](https://github.com/lai-derek/student-workspace/releases/latest/download/Student-Tools-Setup.zip) and extract it (right-click, Extract All).
2. In the extracted folder, double-click `Install.cmd`.
3. In the wizard, choose a folder (default `Documents\Student Workspace`). Daily
   collection of opportunities stays off unless you check it. Select **Open
   folder** on the last page to find your workspace.

Your files stay in that folder. The installed code goes in its `tools/`
subfolder.

Releases through 2026.11.1 were numbered by date. Version 0.4.0 and later are
newer than all of them.

## Use

Double-click **Open Student Workspace.cmd** to open the app in your browser.
To use your own agent instead, open the workspace folder in it and ask it to
help you draft an application, "find internships for me" or "plan winter". The
generated `WORKSPACE.md` tells the agent how the folder and tools work.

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

### AI in the app

Open **Assistant** and select **Sign in with ChatGPT**, which uses your ChatGPT
plan, or enter an OpenAI API key. Nothing goes to OpenAI until you connect and
start a run. A run may send your request, the posting, application questions,
résumé content, relevant notes and drafts. The Assistant page lists exactly
what before you connect. Sign-in tokens are stored outside the workspace,
encrypted for your Windows account.

- **Personal details.** Enter your phone, address, date of birth, student ID and
  similar values under **Workspace > Personal details**, and choose which may go
  into applications. They're encrypted for your Windows account. The AI sees
  placeholders such as `{{phone}}`, and the app fills in the real values. The
  app never asks for or stores SSNs, ID or bank numbers, passwords or medical
  details.
- **Read a posting.** Paste a posting, add a screenshot or give a public link. The
  assistant pulls out the details, the steps the posting asks of you, and
  warnings about unusual requests such as fees, ID scans, moving to messaging
  apps or a link that doesn't match the employer.
- **Your confirmation.** Changes wait for you to confirm them. If you check **Apply low-stakes
  changes automatically**, notes and new drafts are saved without asking. You
  can review every run and undo it.
- **Prepare application.** From an application's page, select **Prepare
  application**. Scan the application form, tailor your résumé from a pinned
  starting point, and draft the answers. Then edit them and confirm the package.
  The AI that drafts answers never sees the website. If a form needs a sign-in,
  sign in yourself in the app's browser window.
- **Filling and submitting.** **Open and fill form** fills the form in Chrome (or
  Edge, in a profile only the app uses) and compares every field with the package
  you confirmed. On Greenhouse job forms, **Submit confirmed package** sends it
  when the comparison matches. On other sites, the app hands you the browser:
  you click Submit and then confirm that the site accepted your application.
  You solve CAPTCHAs and check agreement boxes yourself. You also answer
  T-shirt size, travel, demographic questions and anyone else's contact details.
  When a form asks for an SSN or similar, the app gives you a copy sheet to
  fill in and submit yourself.

Every submission is recorded on the application page with what was sent.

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
[release notes](docs/releases), [updates plan](docs/app-updates-plan.md), [decisions](docs/decisions.md).

## Repository layout

One app and one version, made of separate Python packages:

- `packages/student-workspace/`: the core (setup, workspace state, backups, the application record, submissions and reviews, agent requests, the in-app assistant and form filling, Application Studio, the local app, shared skills) and the setup wizard in `installer/`.
- `frontend/`: the app's interface (React), built into the core package for releases.
- `packages/opportunity-discovery/`, `packages/academic-planning/`: the tools.
- `scripts/build_release.py`: builds one tested release of all packages.

MIT license; see [LICENSE](LICENSE).
