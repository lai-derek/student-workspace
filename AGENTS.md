# AGENTS.md: instructions for coding agents

Read this before changing anything in this repository.

## What this repository is

Student Workspace, one app made of separate packages. The core package is the
backbone of a private student workspace: workspace setup and data migrations, workspace state, the shared source
registry, knowledge snapshots, backup/restore/audit, a workspace-wide check,
tool registration, application handoffs, and the shared application-writing
skills, the shared application record and agent requests. The app always includes
the core and both tools, with its own Python, in a Tauri desktop shell (`desktop/`). The tools
(opportunity-discovery, academic-planning) depend on the core and join a workspace
through their `student-workspace-tool.json`. The hard rules below apply to the core; each tool's own rules add to them.

## Hard rules

1. **AI is optional and off until connected.** The core works without a model.
   AI runs when the student starts it, except for bounded automatic opportunity
   evaluation after successful collection when a provider is connected. That
   feature defaults on and is configurable per workspace. There is no telemetry. Before
   connecting, show what a run may send: the posting, résumé, relevant workspace
   knowledge and drafts. Keep never-held and semi-sensitive values out of model
   requests. Add a dependency only when a feature needs it.
2. **No personal data in this repository.** Skills, fixtures and examples are
   synthetic or generic. Private state lives only in a user-selected workspace.
3. **App updates never touch the workspace.**
   - The app, with its own Python and every package, is installed per user. The
     default is `%LOCALAPPDATA%\Student Workspace\App`.
   - Installing, updating, repairing or uninstalling changes only the program
     folder. Uninstalling never deletes a workspace, sign-in or settings.
   - Workspace data changes between versions only through the core's migration
     step: it backs up the workspace first; it restores the backup if the
     workspace check finds an error that wasn't there before; errors that already
     existed are reported, not rolled back.
   - Migrations are never deleted.
   - An app never opens a workspace whose data is newer than its own.
4. **The desktop shell stays thin.**
   - The Tauri shell does four things: starts the bundled Python server; shows
     it in one window; keeps one instance; installs updates the student
     approves, after checking their signature.
   - It never reads or writes workspace files and gives the page no shell
     commands.
   - Workspace logic lives only in Python, so the app and the command line
     behave the same.
   - Nothing stores the program's path. References outside the app are repaired
     on launch.
5. **Never overwrite user-owned files.** Outside-agent conventions are optional:
   WORKSPACE.md blocks, skill pointers, manifest `instructions` and `skills`,
   and handoffs under `requests/`. Preserve existing WORKSPACE.md blocks and
   personal text. Save reviewed document edits as new revisions. The CLI ships
   with the app, and WORKSPACE.md gives the command.
6. **Windows is the primary platform.** Use `pathlib`, `os.replace` for atomic
   writes, and forward slashes in any path written to JSON. WSL/Linux results
   do not verify Windows behavior.
7. **Application submission requires the student's confirmation of the exact
   package.** Only the submission feature may send that confirmed package. No
   other sending, uploading or submitting for the student. The browser
   compares all controls and the destination before submitting. The agent's
   Submit action takes the confirmed package ID and works only on checked
   systems.
8. **Shared information lives in shared records.** An application is one
   `application.json`, read and changed only through `applications.py`, by the
   app, the command line and every tool alike. A resume is independent: an
   application links to a version and never contains or controls it. Changes to
   an opportunity never change its application. A recorded submission is never
   edited, and accepting a review suggestion never changes the original.
9. **The local app listens only on 127.0.0.1**, and every request passes the
   checks in `web/security.py`: Host, session cookie, and for writes the Origin
   plus the `X-Student-Workspace` header. Don't add routes that bypass them.
   The window opens the app with a per-launch token the shell passes privately.
10. **Never hold personal secrets in student records.** Do not ask for or store
    national IDs, identity document numbers or scans, payment details, login
    credentials, immigration document numbers, tax documents, medical or
    disability data, background-check consents, or criminal-history details.
    There is no override. Provider authentication material is handled only by
    the provider connection, outside the workspace.

## Where things live

One repository and one app version (the core package's), separate packages. Each
package keeps its own `pyproject.toml`, tests, internal version and
`student-workspace-tool.json`, read from the app's `packages\<name>\`. A tool's setup creates no
personal records until first use. A package reaches another only through that
package's public functions, never its files or data. `packages/opportunity-discovery/`
has its own `AGENTS.md` with rules for that tool.

- `packages/student-workspace/` (the core):
  - `src/student_workspace/`: `state.py` (shared helpers), `workspace.py` (init),
    `sources.py` (registry), `context.py` (overview, topics, what tools publish),
    `changes.py` (propose/confirm/undo), `search.py` (local search index), `tools.py` (registration, WORKSPACE.md blocks,
    pointers), `recovery.py`, `check.py`, `applications.py` (the shared
    application record), `agent_requests.py` (`requests/`),
    `application_files.py` (the application page's files and suggested next
    action), `submissions.py` (what was sent), `document_review.py` (changes,
    checks and agent comments), `application_checks.py`, `migration.py` (data
    versions and the migration step), `workspace_data.py` (the core's data
    version), `cli.py`, `studio/` (the resume drive; `review.py` reviews agent
    wording).
  - `src/student_workspace/web/`: the local app (`serve` command): `app.py`
    (routes), `security.py` (request checks), `serve.py` (startup and the
    desktop app's handshake), `tool_routes.py` (each tool's section, mounted
    behind the same checks).
  - `schemas/`, `skills/`, `docs/`, `tests/`.
- `packages/opportunity-discovery/`, `packages/academic-planning/`: the tools.
- `desktop/`: the Tauri shell (`src/`), its status page (`ui/`), the locked
  payload dependencies (`requirements.lock`) and the installer's NSIS template
  and hooks (`nsis/`).
- `scripts/build_release.py`: builds the Python payload and `Setup.exe`; its
  docstring has the steps. `scripts/check_nsis_template.py` flags upstream
  template changes.
- `.github/workflows/ci.yml`: one CI run for all packages and the shell.
  `release.yml` builds a version tag into a draft release.

## Values that never change

Changing any of these strands installed copies:

- Product name: `Student Workspace`
- Bundle ID: `io.github.lai-derek.student-workspace`
- Updater address: `https://github.com/lai-derek/student-workspace/releases/latest/download/latest.json`
- Updater public key: rotated only by an update signed with the old key
- App data folder: `%LOCALAPPDATA%\Student Workspace\`

Before proposing a change, run each affected package's checks from its folder
(the core: `python -m pytest`, `ruff check .`, `ruff format --check .`, `mypy`;
the tools and `desktop/`: as in `ci.yml`), and record results in the maintainer's private
notes, not in this repository. Plans and working notes stay out of this repository.
