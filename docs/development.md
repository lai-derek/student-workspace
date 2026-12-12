# Development

## Run from source

With Python 3.15 and Node.js 24 installed, open PowerShell in the repository:

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e packages/student-workspace -e packages/opportunity-discovery -e packages/academic-planning
npm.cmd ci --prefix frontend
npm.cmd run build --prefix frontend
$demo = Join-Path $env:TEMP ("student-workspace-demo-" + [guid]::NewGuid())
.\.venv\Scripts\student-workspace.exe init $demo
.\.venv\Scripts\student-workspace.exe serve $demo
```

This creates an empty demo workspace in your temp folder and opens the app in
your browser. `init` registers the three packages; from a source checkout, their
files (manifests, skills, docs, schemas, config) come from `packages/`. Keep the
PowerShell window open while you use it.

`STUDENT_WORKSPACE_PACKAGES` (folders separated by `;`) adds places to look for
a package's files before the app's own. Tests set it to a temporary folder;
students never need it.

## Run the desktop shell

The shell in `desktop/` needs Rust (stable, MSVC) and the Visual Studio C++
build tools. A development build uses the Python you name instead of a bundled
one:

```powershell
cd desktop
npm.cmd ci
$env:STUDENT_WORKSPACE_PYTHON = (Resolve-Path ..\.venv\Scripts\python.exe).Path
npx.cmd tauri dev
```

Release builds ignore `STUDENT_WORKSPACE_PYTHON` and use `python\python.exe`
next to the program. The shell keeps its settings, logs and WebView2 data in
`%LOCALAPPDATA%\Student Workspace\`; the server's log for the last launch is
`logs\server.log` there.

Checks: `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings` and
`cargo test` in `desktop/`, and `python scripts/check_nsis_template.py`.

## Build Setup.exe

`python scripts/build_release.py --payload-only` builds the bundled Python with
every package into `build/payload/` and runs its smoke test.
`python scripts/build_release.py --release VERSION` also builds and signs
`Setup.exe`; its docstring lists what it needs. A version tag runs the same build
in [release.yml](../.github/workflows/release.yml), which creates a draft release.

Dependencies of the bundled Python are locked with hashes in
`desktop/requirements.lock`. After changing a package's dependencies, regenerate
it with the command in its header.

### The updater signing key

Installed apps accept an update only if it's signed with the private key whose
public key is built into them. Losing the private key means installed copies can
no longer update themselves, so keep a second copy offline. To create it once:

```powershell
cd desktop
npx.cmd tauri signer generate -w "$env:USERPROFILE\.tauri\student-workspace.key"
```

Choose a strong password when asked. Then:

1. Replace the placeholder `plugins.updater.pubkey` in `desktop/tauri.conf.json`
   with the contents of `student-workspace.key.pub` and commit it. The public
   key isn't secret. Builds refuse to make a release while the placeholder is
   there.
2. In the repository's **Settings → Secrets and variables → Actions**, add
   `TAURI_SIGNING_PRIVATE_KEY` (the contents of `student-workspace.key`) and
   `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` (its password), or from PowerShell:
   `gh secret set TAURI_SIGNING_PRIVATE_KEY --body (Get-Content -Raw "$env:USERPROFILE\.tauri\student-workspace.key")`
   and `gh secret set TAURI_SIGNING_PRIVATE_KEY_PASSWORD`.
3. Copy both key files to offline storage. Never commit the private key.

The public key changes only through an update signed with the old key.

## Data versions

Each package's data version is the length of its migration list (the
`student_workspace.data` entry point). Add a migration to the end of the list and
never delete one. After a release whose data version changed, add a synthetic
workspace made by that release to
`packages/student-workspace/tests/fixtures/data-versions/`; the tests migrate
every one of them to the current version.

## Repository layout

One app with one version, made of separate Python packages:

- `packages/student-workspace/`: the core. It covers workspace setup and data
  migrations, workspace state, backups, applications, submissions and reviews,
  the in-app assistant and form filling, resumes, the local app and the shared
  skills.
- `packages/opportunity-discovery/`, `packages/academic-planning/`: the tools.
- `frontend/`: the app's interface (React), built into the core package for
  releases.
- `desktop/`: the Tauri shell, the locked payload dependencies and the
  installer's NSIS template and hooks.
- `scripts/build_release.py`: builds the payload and `Setup.exe`. What's new in
  each release is in [releases](releases).

Coding agents and contributors: read [AGENTS.md](../AGENTS.md) first. Checks are
in [.github/workflows/ci.yml](../.github/workflows/ci.yml).

## Design notes

- [Architecture](../ARCHITECTURE.md).
- [Decisions](decisions.md).
- [Workspace context](../packages/student-workspace/docs/context.md): commands
  for agents and the interface for tool authors.
