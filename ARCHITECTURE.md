# Architecture

Student Workspace is a desktop app for Windows. A Python server runs on the
student's computer, and the interface opens in the app's own window. All
personal files stay in one workspace folder that the student chooses.

## Local app

A FastAPI server listens only on 127.0.0.1 and serves a React and TypeScript
interface. Every request needs the session cookie from the launch link. Changes
also need a matching origin and a custom header, so other websites open in a
browser can't use the app.

Resumes are stored as structured data and typeset with Typst. An edit and its
new preview take about 20 ms, and the downloaded `.typ` file compiles to the
same PDF, byte for byte ([benchmarks](docs/benchmarks.md)).

## One app, two packages

The core and Opportunity Discovery are separate Python packages with their
own tests. Each one adds its section of the app, its AI
tools and its part of the workspace check through entry points. Every package
reads and changes an application through the same shared record.

## Collecting opportunities

Adapters for Greenhouse, Lever, Ashby, Workday and generic list and feed formats
collect from about 250 public sources. Postings keep stable IDs across runs, so
a dismissed one stays dismissed. A posting is marked closed only after repeated
successful checks, so a failed fetch never looks like a closed role. See
[Opportunity Discovery's architecture](packages/opportunity-discovery/docs/ARCHITECTURE.md).

The **Check for new roles** job and the Assistant share the collector and its scheduled-run lock. The Assistant screens the private profile against the full collection and opens an official page by collected opportunity ID. An isolated reader extracts facts from the visible page. The board uses the same review validation and promotion rules as the outside-agent `apply-review` command. Picks and findings carry their Assistant run ID, and undo restores earlier records.

Outside agents can still use `WORKSPACE.md`, the screening commands and `apply-review`.

## One request format, four AI connections

A student connects ChatGPT, or an OpenAI, Claude or Gemini API key
(`agent/connections.py`). Every feature writes its request once, in OpenAI's
Responses format, and calls `Provider.respond` with the connection's name.
`agent/claude.py` and `agent/gemini.py` translate that request for the other two
services and their streamed reply back; both are pure functions, and only
`agent/provider.py` sends anything. So a feature never asks which service it is
using, and the test suites that script a model run on all four connections.

Each key is checked with its own service, encrypted in its own file outside the
workspace and sent nowhere else. `agent/model_choice.py` holds the one saved
connection and model; nothing switches to another service by itself.

## AI with limited reach

The model that reads a posting page gets no tools and none of the
student's data. The agent that drafts answers works from the app's copy of the
form and never sees the page.

The **Assistant chat** does what the student asks, at once. It acts through the
app's own API: `agent/app_actions.py` lists the routes from the OpenAPI
description and calls them in process, through the same request checks as the
browser, so a feature added to the app is one the Assistant has. Limits are in
code, whatever a conversation or a document says:

- AI connections, keys and confirming or sending an application are never
  available to it;
- deleting, opening an employer's form and recording a submission wait for the
  student's **Confirm**;
- private values are placeholders to the model. One the student types is put
  back on this computer when an action uses it.

Its changes to files, records and résumés can be undone from the conversation.
Conversations are files in the workspace (`agent/conversations.py`).

In the other AI tasks, agent tools come in tiers:

- reading and collection run on request;
- new drafts, inbox copies, findings and recommendations can apply automatically after the student opts in;
- status changes, profile edits and edits to existing documents wait for the
  student;
- deleting and settings have no agent tool in these tasks.

Assistant proposals can be reviewed and undone. The automatic opportunity
evaluator runs after manual or scheduled collection when AI is connected and
the workspace setting is on. It uses one tool-free request per shortlisted
candidate, with public posting excerpts and selected screening preferences.
Its private reservations and assessments are separate from collector exports
and board decisions. Personal details such as a phone number
are encrypted with Windows DPAPI. The model sees placeholders such as
`{{phone}}`, and code fills in the real values at the last step.

## Verified form filling

The student confirms a package: every answer, each file's SHA-256 and the
destination, bound together by a hash. Playwright fills the form in the
student's installed Chrome or Edge by package item, so nothing unconfirmed can
be typed.

Before Submit, the app rereads every control, including hidden and off-screen
ones, plus the page URL and the form's action. Any difference blocks
submitting. Until then, a network lock blocks the site's own requests, such as
autosave.

On Greenhouse, the app also checks the outgoing JSON and each signed file
upload against the package. Other sites leave Submit to the student, because
their terms on automated submission haven't been checked.

## Custom widgets

For typeaheads and custom dropdowns, a one-field helper sees only that field
through the page's accessibility tree. It can't navigate or press Submit, and
code reads the value back.

On six widgets on live public job forms, it set every value exactly with a
median of 2 model calls and 4.9 seconds. Codex CLI with the same browser
controls took 8.5 calls and 16.3 seconds
([measurements](docs/benchmarks.md#form-filling-helper)).

## Updates

The app is a Tauri 2 shell with its own Python (python-build-standalone, with
dependencies locked by hash) and every package, installed per user in
`%LOCALAPPDATA%\Student Workspace\App`. The workspace holds only personal files.
The shell starts the server with no console window inside a job object, reads
its port and a per-launch token from one line on stdout, and opens the window
with that token. It never touches workspace files and gives the page no shell
commands.

Updates are checked at most once a day and installed only when the student
agrees. The download must match the public key built into the app. The installer
waits for anything still running from the program folder, replaces `python\` and
`packages\` whole, and never changes the workspace.

Data changes between versions go through one migration step when the app opens a
workspace. Each package's data version is the length of its migration list. The
step backs up the workspace, runs the migrations and the workspace check, and
restores the backup if the check finds an error that wasn't there before. An app
refuses data newer than its own, and the command line refuses data that needs
migrating until `student-workspace migrate` runs.

## Tests

About 1,250 Python tests plus frontend tests run in CI on Windows with Python
3.14 and 3.15, along with Ruff and mypy.
