# Validation

## 0.3.5 in Student Workspace 0.5.1 (2026-12-07)

Native Windows Python 3.14.10 and 3.15.2 each passed all 108 cases from
`python -m unittest discover -s tests -v`. The workspace check loaded Academic
Planning on both a fresh install and an upgrade from the published 0.5.0 on each
interpreter.

## 0.3.5 in Student Workspace 0.5.0 Foundation (2026-12-06)

Native Windows Python 3.14.6 and 3.15.2 both passed
`python -m unittest discover -s tests -v` (108 tests each). The shared core suite
loaded the Academic Planning entry point in the same app as the other modules.
The fresh installer smoke checks verified the registration on both Python
versions. Live AI use through the installed module is unverified.


## 0.3.4 in Student Workspace 0.4.0 (checked 2026-12-01)

Only the dependency on student-workspace 0.4 changed. The unittest suite passed
on Python 3.14.10 and 3.15.2.

## 0.3.3 in Student Workspace 0.3.0 (checked 2026-12-01)

Only the dependency on student-workspace 0.3 changed. The unittest suite passed
on Python 3.14.10 and 3.15.2.

## 0.3.2 in Student Workspace 0.2.0 (checked 2026-12-01, native Windows 11, Python 3.14.10 and 3.15.2)

Setup no longer runs `init`: the tool creates no records until the student first
uses it. Before that, `check` reports "no academic records yet" and exits 0,
`context` says how to start, and `build` explains instead of failing on a missing
file. A workspace that has other academic records but no `academic.yaml` still
fails the check. `python -m unittest discover -s tests` passed on both versions, and
a fresh install from the local setup ZIP created no `knowledge/academics/` folder.

## 0.3.2 in progress: plans (checked 2026-11-29 and 2026-11-30, native Windows 11, Python 3.15.2 and 3.14.10)

Adds `knowledge/academics/plans.json`, the `save-plan` change and the context
interface. `python -m unittest discover -s tests`: 106 tests passed on both
versions on November 30 after the shared approval and context validation changes
(17 new since 0.3.1). Saving a plan changes no other record and does not make
built outputs stale. Cross-tool results are in Opportunity Discovery's
`tests/test_workspace_flow.py` and the core's VALIDATION.md.

Version 0.3.1, checked 2026-11-17 on native Windows 11 with Python 3.15.2.
0.3.1 adds `check --summary`, a one-line result that `student-workspace check`
shows instead of the JSON that agents read.

- `python -m unittest discover -s tests`: 89 tests passed.
- GitHub CI (0.3.0): Windows 3.14 and 3.15, Ubuntu 3.15 passed.
- Installed from the published 2026.11.0 release (0.3.0) alone, with
  Opportunity Discovery, and through the visible setup wizard: setup created the
  records, `INTAKE.md`, the skill pointers and the WORKSPACE.md section;
  `student-workspace check` exited 0; the README's `demo` command built all
  four files.
- Local 0.3.1 test release: `student-workspace check` shows one line ("0
  requirements, 0 planned courses; outputs not built yet"), and the tests check
  the line for stale outputs.
- The synthetic example in `examples/workspace/` was generated with `demo`
  (0.3.0; 0.3.1 changes no outputs).

Not verified yet: other operating systems and live MyUCLA operation (tests
never use a real browser session).
