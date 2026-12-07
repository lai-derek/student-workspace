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
foreach ($tool in "academic-planning", "opportunity-discovery") {
    .\.venv\Scripts\student-workspace.exe register $demo (Resolve-Path "packages/$tool").Path
}
.\.venv\Scripts\student-workspace.exe serve $demo
```

This creates an empty demo workspace in your temp folder and opens the app.
Keep the PowerShell window open while you use it.

## Repository layout

One app with one version, made of separate Python packages:

- `packages/student-workspace/`: the core. It covers setup and updates, workspace
  state, backups, applications, submissions and reviews, the in-app assistant
  and form filling, resumes, the local app and the shared skills. The setup
  wizard is in `installer/`.
- `packages/opportunity-discovery/`, `packages/academic-planning/`: the tools.
- `frontend/`: the app's interface (React), built into the core package for
  releases.
- `scripts/build_release.py`: builds a release of all packages; its docstring
  has the publishing steps. What's new in each release is in
  [releases](releases).

Coding agents and contributors: read [AGENTS.md](../AGENTS.md) first. Checks are
in [.github/workflows/ci.yml](../.github/workflows/ci.yml), and results are
recorded in each package's `VALIDATION.md`
([core](../packages/student-workspace/VALIDATION.md)).

## Design notes

- [Architecture](../ARCHITECTURE.md).
- [Updates plan](app-updates-plan.md) and [decisions](decisions.md).
- [Workspace context](../packages/student-workspace/docs/context.md): commands
  for agents and the interface for tool authors.
