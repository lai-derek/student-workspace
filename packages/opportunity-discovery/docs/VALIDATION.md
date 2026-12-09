# Validation

## 0.3.3 in Student Workspace 0.5.1 (2026-12-07)

| Check | Windows Python 3.14.10 | Windows Python 3.15.2 |
| --- | --- | --- |
| Deterministic pytest suite with coverage | 628 passed, 84% | 628 passed, 84% |
| Ruff format, Ruff lint and mypy | Passed | Passed |
| `opdisc audit .` | 0 errors, 0 warnings | 0 errors, 0 warnings |
| `opdisc validate-config` and `opdisc validate-sources` | 274 configured sources, 1 validated synthetic source | 274 configured sources, 1 validated synthetic source |

The core's fake Responses tests cover collection from the app and the Assistant,
profile confirmation, screening, ID-only official checks, robots rules,
cross-host redirects, sign-in and CAPTCHA pages, hidden text, fetch failures,
recommendations, undo and a provider usage limit. Source validation fetched a synthetic local feed. The live run through the owner's ChatGPT connection is
pending.

## 0.3.2 in Student Workspace 0.5.0 Foundation (2026-12-06)

Native Windows Python 3.14.6 and 3.15.2 both passed Ruff format and lint, mypy,
and the deterministic pytest suite (628 passed, 88% coverage on each).
`opdisc audit .` reported zero errors and zero warnings on both interpreters.
The synthetic single-posting fixture checked that the assistant reader separates
hidden text and preserves the employer domain. The shared core tests exercised
the installed entry point and confirmed-link flow. A public source probe
(`opdisc validate-sources --source-id prog-nasa-internships`) passed against a
fresh disposable install. The probe was limited to that source.


## 0.3.1 in Student Workspace 0.4.0 (checked 2026-12-01, native Windows 11, Python 3.14.10 and 3.15.2)

Only the dependency on student-workspace 0.4 changed. `pytest -m "not live"`
passed on both versions with 88% coverage; Ruff, mypy and `opdisc audit .` passed.

## 0.3.0 in Student Workspace 0.3.0 (checked 2026-12-01, native Windows 11, Python 3.14.10 and 3.15.2)

Opportunities moves into the app (`web.py`, served by student-workspace behind
its request checks) and the old dashboard is removed after a parity check (see the
core's VALIDATION.md). Application status is read from the shared application
record; pipeline values on the board are ignored. Students can add postings
(`adding.py`, `single.py`).

- `pytest -m "not live"` passed on both versions with 88% coverage; Ruff, mypy and
  `opdisc audit .` passed. New: `test_web.py` (every dashboard view and action
  through the app), `test_adding.py` (links to the five supported job sites from
  synthetic fixtures, public pages, sign-in and error pages, login-only sites never
  contacted, private addresses refused, text and image originals saved first,
  matching the collection by ID and by link, screening and review of added
  postings, the collection never changed).
- The Greenhouse, Lever, Ashby and SmartRecruiters single-posting reads reuse the
  adapters' own record builders; the Lever and Ashby builders moved into methods
  without changing their output (the adapter tests are unchanged and pass).
- An added link gets the ID the collector gives the same posting
  (`test_a_link_gets_the_id_the_collector_gives_the_same_posting`). A posting the
  collector later finds under another ID with the same link keeps the added ID.
- Scoring, identity, routing and collection are unchanged; `opdisc validate-sources`
  was not rerun because no adapter's collection behavior changed.

## 0.2.3 in progress: plans and exclusions (checked 2026-11-29 and 2026-11-30, native Windows 11, Python 3.15.2 and 3.14.10)

Feeds mark opportunities that overlap saved plans; a confirmed rule leaves out
roles dated entirely inside its window. Scoring, identity, screening results,
profile hashes, collection and public exports are unchanged.

- November 30: 578 tests passed with `-m "not live"` and 88% coverage on both
  Python versions. Ruff, mypy and `opdisc audit .` passed on both versions.
  `opdisc validate-config` passed with 274 sources.
- Four regression cases cover roles that span an exclusion window, roles that
  cross into its term, overlapping approximate terms, and a named term under
  a one-day exclusion. They remain visible with an overlap warning.
- The contract audit also tested a known start with an unknown end under a
  one-day exclusion, rejection of a list as a recommendation term, and the
  cross-tool approval flow. A start-only role remains visible.
- A real collection of 34,257 candidates, read-only: 2,346 state usable dates; one
  pass over all of them takes about 0.2 s. It showed that "Summer/Fall 2032" style
  titles were read as fall only, and that a collected season can come from a
  deadline or cohort. Both are fixed and tested: only a title or event date can
  leave a role out.
- Prior November 29 `opdisc validate-sources` (live): 237 validated, 5 empty,
  25 quarantined, 7 failed. The exclusion fix changes only private feed display.

Version 0.2.2, checked 2026-11-17 on native Windows 11 with Python 3.15.2.
Earlier validation history is in the Git history of this file.

## What changed in 0.2.2

- Daily collection is off unless the user checks it in setup.
- Before the first collection the dashboard says how to start one instead of
  showing a file error, and `opdisc check` no longer mentions a daily task.
- `opdisc run` prints its summary without one log line per HTTP request.
- A repeat run that only retries sources which failed last time no longer
  exits 1 while other sources are still current; the summary line says how
  many are still current.
- Dashboard labels show spaces instead of underscores ("Research Needed").

0.2.1 corrected the version that `opdisc --version` and the collector's
User-Agent report.

## What changed in 0.2

- **Student Workspace.** Workspace setup, backup and application handoffs moved
  to [Student Workspace](https://github.com/lai-derek/student-workspace), which
  installs this tool. Collector data now lives in the workspace under
  `.student-workspace/opportunity-discovery/`.
- **Speed and storage.** Duplicate lookups use an index on `canonical_url`
  (migration 0007). Description extraction is cached for unchanged text
  (0008). Cached responses are compressed (0009). Each distinct observation is
  stored once (0010).
- **`opdisc prune --apply`** no longer fails with `KeyError`, and it keeps run
  rows that history still references.
- **Routing.**
  - On Greenhouse, Lever, Ashby, SmartRecruiters and Workday boards, job type
    comes from the title and the board's own job type.
  - The student route excludes non-internship roles that require two or more
    years of experience.
  - In sectioned community lists, rows in a "Program" or "Scholarship" table
    are programs.
  - Titles naming both degree levels ("Bachelor's/Master's") aren't
    graduate-only.
  - "Summer Analyst" titles count as internships.
  - Stored classifications the current rules no longer support reset to
    `unknown`.
  - The personal feed orders leads by the user's own interest order.

## Checks

| Check | Result |
| --- | --- |
| `python -m pytest -m "not live"` | 498 passed |
| GitHub CI (0.2.1) | Windows 3.14 and 3.15, Ubuntu 3.15 passed |
| Live collection in a disposable workspace (0.2.1 from the published release, 2026-11-17) | 244 of 249 sources succeeded, 5 failed; 22,196 source records, 5,423 leads in the review queue; 647 s; Explore served the queue |
| Repeat collection (0.2.2, same workspace) | retried the 5 failing sources; exit 0 with "244 others still current, not due yet"; printed only the summary line (0.2.1 exited 1 here) |
| `ruff check`, `ruff format --check`, `mypy` | clean |
| `opdisc audit .` | 0 errors, 0 warnings |
| Upgrade of a copy of a real collector database (31,561 opportunities, 90,669 observations) | migrations and backfills 8.9 s; 500/500 sampled observations read back identical; file 1,060 MB -> 663 MB after `VACUUM` |
| Replay of `greenhouse-spacex` (2,905 records) from cached responses | 224.8 s before; 27.6 s first run after upgrade; 4.7 s unchanged second run |
| Extraction cache | cached and uncached extraction identical for four large boards |
| Routing against 240 hand-labeled leads | estimated student-route precision 0.98 (0.91 before); recall of labeled student opportunities 0.99 (unchanged); non-student leads waiting for research ~10,600 -> ~4,200. Two labeled misses remain, and two incoming-freshman programs listed in a Program table are new false includes. Table labels were simulated from stored text |
| Stable IDs | identity keys and merge rules unchanged |
| Student Workspace install (this tool alone, and with Academic Planning; published 2026.11.0 and a local 0.2.2 test release, including the visible wizard) | setup created collector storage, `Open Dashboard.cmd` and the WORKSPACE.md section; no scheduled task unless chosen; `student-workspace check` exited 0; dashboard Home and Explore served, with the "no leads collected yet" message before the first collection |
| Screening inside a parent Git folder | allowed when nothing private is tracked; refused when private state is tracked |
| Live `validate-sources` in a disposable workspace (2026-11-12, before the speed and routing changes) | 240 validated, 4 valid-empty, 5 failed (4 HTTP 404, 1 response over the size cap), 25 quarantined |

After upgrading, the first collection re-extracts everything once to fill the
cache. The database file shrinks only after a manual `VACUUM`.

Not verified yet: the daily Task Scheduler registration (the command is
unit-tested).
