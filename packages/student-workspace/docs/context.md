# Context, plans and search

Students can ask their agent what they planned, find notes, or discuss a
change in ordinary chat. The commands below are for the agent and for testing.
Run them from PowerShell in your workspace folder.

## Set up

```powershell
$workspace = (Get-Location).Path
$sw = { & "$env:LOCALAPPDATA\Student Workspace\App\python\python.exe" -m student_workspace.cli @args }
```

`$sw` runs the app's command line with the app's own Python. If you installed
the app somewhere else, use `python\python.exe` in that folder.

To try them without your own workspace, follow
[run from source](../../../docs/development.md#run-from-source), then set `$workspace` to
the demo folder and `$sw` to `{ & .\.venv\Scripts\python.exe -m student_workspace.cli @args }`.
Open the demo folder in your agent to try the chat workflow.

## Look things up

```powershell
& $sw context $workspace
& $sw context $workspace "academic-planning/record"
& $sw find $workspace "academic goals"
```

Use `& $sw --json context $workspace` for machine-readable output.

Topics come from two places: records that tools publish, and Markdown notes
below `knowledge/` whose frontmatter has an `id` and a `title`. A note may add
`aliases`, `summary`, `type`, `status` and `superseded_by`. Any student can add a
topic this way; no schema changes.

`find` searches supported files in the workspace, including unregistered
notes. It reads text formats such as Markdown, YAML, JSON, CSV, HTML, TeX and
Typst up to 2 MB, and PDF and Word (`.docx`) files up to 25 MB. It indexes
the first 2 million extracted characters per file. Image-only PDFs need OCR
before their contents are searchable. Search skips hidden folders,
caches, backups and earlier builds in `artifacts/`. If files exceed the size
limits or text extraction fails, the output gives the total and names up to
five examples. Results carry labels that describe how to use them.

| Label | Meaning |
| --- | --- |
| `current-record` | a record a tool or topic note owns; this decides what is current |
| `registered-source` | preserved evidence; a note says if it changed or was superseded |
| `note` | a draft, message or working note |
| `historical-note` | archived, or marked superseded; explains the past |

Labels come from the registry, the records and frontmatter. Prose that says it is
out of date is not understood. The index in `.student-workspace/cache/` checks
file contents at every search and re-extracts text when a file changes. It
removes cached text when files disappear and can be deleted at any time.
Backups skip it. Search matches words, so try the
terms you expect to appear in the files.

## Change a record

These are command templates. Replace the uppercase placeholders with the tool,
change type, payload file, or change ID. Pass the student's actual confirmation
text after they reply with **Yes** or **Confirm**. If the student changes the
scope, propose the revised change and ask again.

```powershell
& $sw change propose $workspace TOOL KIND FILE.json
& $sw change confirm $workspace CHANGE_ID --reply "CONFIRMATION TEXT"
& $sw change cancel $workspace CHANGE_ID
& $sw change undo $workspace CHANGE_ID
& $sw change list $workspace
& $sw autosave $workspace on  # use off to disable
```

`propose` saves nothing unless the change is a tentative plan and the student
turned automatic saving on. Everything else waits for `confirm`, which applies
exactly what was proposed, and only if that record has not changed since. `undo`
restores that one record and leaves the rest of the file alone; it refuses if the
record changed again later.

The code cannot tell who typed a reply. Agents must run `confirm` only after the
student answers. The context overview and change list warn about damaged change
records and continue showing readable records.

| Tool | Kind | Fields |
| --- | --- | --- |
| `academic-planning` | `save-plan` | `id`, `title`, `kind` (study-abroad, leave, internship, research, courses, other), `status` (tentative, committed, cancelled), `statement` (the student's words), and `term` or `start` and `end`; optional `aliases`, `source_refs`, `notes` |
| `opportunity-discovery` | `exclude-window` | `id`, `title`, `statement`, and `term` or `start` and `end`; optional `engagement_types` |
| `opportunity-discovery` | `remove-exclusion` | `id` |

A plan marks opportunities that overlap it. A confirmed `exclude-window` leaves
out a role if its full event dates fit entirely within the rule or its title
names only the rule's term. A role with a known start date and unknown end stays
visible. A role with only a term in its title stays visible under an exact-date rule.

## For tool authors

A tool declares an entry point in the `student_workspace.context` group, named
like the tool, that loads a module with:

- `INTERFACE_VERSION = 1`
- `records(root)`, returning `{"records": [...], "superseded": [...]}`. A record
  has `id`, `title`, `kind` and `path`, and optionally `status`, `summary`,
  `aliases`, `evidence` and `details`. A superseded entry has `path`, `scope` and `by`.
- optionally `CHANGE_KINDS` and `prepare_change(root, kind, payload)`, returning a
  `student_workspace.changes.PreparedChange` for one record in a JSON record file
  inside the tool's `owned_paths`.

Optionally, the module also has `opportunity_facts(root, ids)`, returning what the
tool knows now about the opportunities applications link to:
`{id: {"title", "organization", "link", "deadline", "posting_text", "posting_kind", "notes"}}`.
Applications read it to show a deadline, notes such as "marked Done on the board"
and a changed posting; it never changes an application.

A tool adds its own section to the app with an entry point in the
`student_workspace.web` group, named like the tool, that loads a module with
`INTERFACE_VERSION = 1` and `router(root)` returning a FastAPI `APIRouter`. Its
routes are served below `/api/tools/<tool>/`, behind the app's request checks. A
tool that fails to load shows the error in its own section.

The core adds its own records: each application is a record of kind `application`
whose path is its `application.json`. The overview lists the open ones.

Only tools registered in the workspace are asked. Tools read each other's records
through `student_workspace.context.tool_records`. Its `unavailable` list must be
reported, so an unreadable tool never looks like one with no plans.
