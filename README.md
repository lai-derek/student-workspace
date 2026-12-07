# Student Workspace

A Windows app that helps students find internships and apply to them. It
collects postings from about 250 public job boards and program pages, keeps
resumes and applications in one private folder, and uses AI to tailor resumes,
draft answers and fill in application forms. Before anything is submitted, it
checks every field on the live form against the answers the student approved.
It also plans UCLA courses.

Your files stay on your computer. AI is optional: sign in with ChatGPT or use an
OpenAI API key in the app, or open the folder in your own AI agent, such as
Claude Code or Codex.

## Install

1. Download [Student-Tools-Setup.zip](https://github.com/lai-derek/student-workspace/releases/latest/download/Student-Tools-Setup.zip)
   and extract it (right-click, **Extract All**).
2. In the extracted folder, double-click `Install.cmd`. If Windows warns about
   the file, choose **Run**.
3. Choose a folder for your workspace (default `Documents\Student Workspace`)
   and finish the wizard.

**Requirements:** Windows and Python 3.14 or newer. If Python is missing, setup
offers to install it. Filling in application forms uses Google Chrome, or
Microsoft Edge if Chrome isn't installed.

## Use it

Double-click **Open Student Workspace.cmd** in your workspace folder. The app
opens in your browser.

- **Opportunities:** internships, research positions, programs and events,
  with the ones your AI agent recommends first (see
  [Use your own agent](#use-your-own-agent)). Use **Add a posting** for one you
  found yourself, and **Start application** to begin applying.
- **Applications:** each application's status, deadline, posting, resume,
  drafts and a copy of what you sent.
- **Resumes:** start a resume from scratch, from a Jake-style LaTeX file or
  from a copy, edit it in the preview and download a PDF. **Pin as a starting
  point** marks the versions the AI tailors from.
- **Assistant:** connect AI and ask it to read a posting, suggest resume
  wording or review a document.
- **Workspace:** your personal details for applications, and a check that
  everything is installed correctly.

### Apply with AI

1. In **Assistant**, select **Sign in with ChatGPT** or enter an OpenAI API key.
2. On an application's page, select **Prepare application**. Scan the
   application form at the application's saved link, tailor your resume from a
   pinned starting point and draft the answers.
3. Read and edit the answers, since the AI can be wrong, then confirm them.
4. Select **Open and fill form**. The app fills the form in its own browser
   window and checks every field against what you confirmed.
5. On Greenhouse job forms, select **Submit confirmed package**. On other sites,
   click Submit yourself, then confirm in the app that the site accepted it.

You sign in to sites, solve CAPTCHAs and check agreement boxes yourself. The app
also leaves personal questions such as T-shirt size, travel and demographics to
you. If a form asks for a Social Security number or similar, the app gives you a
copy sheet and you submit on your own.

### Use your own agent

Opportunity recommendations and course planning use your own AI agent. The app
collects and scores postings; your agent builds your profile, checks the
promising ones on their official pages and picks what to recommend. Open the
workspace folder in Claude Code or Codex and ask, for example, "find internships
for me" or "plan winter". The workspace's `WORKSPACE.md` tells the agent how the
folder works. To start with opportunities, follow
[set up your profile and first recommendations](packages/opportunity-discovery/docs/AI_SETUP.md).

## How it works

- **Local app.** A Python (FastAPI) server listens only on 127.0.0.1 and serves a
  React and TypeScript interface. Every request needs the session cookie from
  the launch link, and changes also need a matching origin and a custom header,
  so other websites open in the same browser can't use the app. Resumes are
  stored as structured data and typeset with Typst: an edit and its new preview
  take about 20 ms, and the downloaded `.typ` file compiles to the same PDF, byte
  for byte.
- **One app, three packages.** The core, Opportunity Discovery and Academic
  Planning are separate Python packages with their own tests. Each one adds its
  section of the app, its AI tools and its part of the workspace check through
  entry points. Every package reads and changes an application through the same
  shared record.
- **Collecting opportunities.** Adapters for Greenhouse, Lever, Ashby, Workday and
  generic list and feed formats collect from the sources. Postings keep stable
  IDs across runs, so a dismissed one stays dismissed. A posting is marked closed
  only after repeated successful checks, so a failed fetch never looks like a
  closed role.
- **AI with limited reach.** The model that reads a posting or web page gets no
  tools and none of the student's data. The agent that drafts answers works from
  the app's copy of the form and never sees the page. Agent tools come in tiers:
  reading and new drafts can apply automatically after the student opts in;
  status changes, profile edits and edits to existing documents wait for the
  student; deleting and settings have no agent tool at all. Every run can be
  reviewed and undone.
- **Verified form filling.** The student confirms a package: every answer, each
  file's SHA-256 and the destination, bound together by a hash. Playwright fills
  the form in the student's installed Chrome or Edge by package item, so nothing
  unconfirmed can be typed. Before Submit, the app rereads every control,
  including hidden and off-screen ones, plus the page URL and the form's action.
  Any difference blocks submitting. Until then, a network lock blocks the site's
  own requests, such as autosave. On Greenhouse, the app also checks the outgoing
  JSON and each signed file upload against the package. Other sites leave Submit
  to the student, because their terms on automated submission haven't been
  checked.
- **Custom widgets.** For typeaheads and custom dropdowns, a one-field helper sees
  only that field through the page's accessibility tree, can't navigate or press
  Submit, and code reads the value back. On six widgets on live public job forms,
  it set every value exactly with a median of 2 model calls and 4.9 seconds.
  Codex CLI with the same browser controls took 8.5 calls and 16.3 seconds
  ([measurements](docs/benchmarks.md#form-filling-helper)).
- **Safe updates.** The installer uses only Python's standard library. It checks
  each package against the SHA-256 in the release manifest, backs up the
  workspace, and runs the workspace check before and after. It rolls back only
  for problems the update introduced.
- **Tests.** About 1,250 Python tests plus frontend tests run in CI on Windows
  with Python 3.14 and 3.15, along with Ruff and mypy.

## Privacy

Your files stay in your workspace folder, and the app has no analytics. Nothing
goes to OpenAI until you connect AI and start a run. A run may send your request,
the posting, application questions, resume content, relevant notes and drafts;
the **Assistant** page lists this before you connect.

Personal details such as your phone number and address are encrypted for your
Windows account. The AI sees placeholders such as `{{phone}}`, and the app fills
in the real values. The app doesn't store Social Security, ID or bank numbers,
passwords, or medical information.

Backups are ordinary ZIP files with your private files in them. See
[backup and recovery](packages/student-workspace/docs/recovery.md).

## Update

Download the latest `Student-Tools-Setup.zip` and run `Install.cmd` on the same
folder. Setup backs up your workspace first and puts the previous version back
if the update fails.

## Help

- [Applications guide](packages/student-workspace/docs/applications.md):
  submissions, reviews and agent requests.
- [Troubleshooting](packages/student-workspace/docs/troubleshooting.md).
- [Backup and recovery](packages/student-workspace/docs/recovery.md).
- [Opportunity Discovery](packages/opportunity-discovery) and
  [Academic Planning](packages/academic-planning).

## Development

[Development](docs/development.md) covers running from source, the repository
layout and design notes. Code is [MIT licensed](LICENSE).
