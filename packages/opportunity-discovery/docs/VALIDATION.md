# Validation

## 0.3.3 in Student Workspace 0.5.1: official-page fallback chain (2026-12-08)

Official-page checks now read supported job sites (Greenhouse, Lever, Ashby,
SmartRecruiters, Workday) through the collector's public endpoints first. For a
company page with `gh_jid` or `ashby_jid`, the board comes from the source that
collected the lead. Redirects may stay on the recorded link's registrable domain
by the Public Suffix List (`publicsuffixlist`, a new dependency). Whether a page
shows the posting is left to the tool-less reader (see the review follow-up
below). Failed checks return the collected
excerpt, marked as unconfirmed. The redirect guard now runs before a redirect's
host is resolved. Collection, identity, scoring and adapters are unchanged.

| Check | Windows Python 3.14.10 | Windows Python 3.15.2 |
| --- | --- | --- |
| Deterministic pytest suite with coverage | 644 passed, 86% | 644 passed, 86% |
| Ruff format, Ruff lint and mypy | Passed | Passed |
| `opdisc audit .` | 0 errors, 0 warnings | 0 errors, 0 warnings |
| Core checks (one core test fixture changed) | Not run | Ruff, mypy, 527 passed |

`tests/test_official.py` (synthetic fixtures in `tests/fixtures/official/`)
covers these cases:

- a `boards.greenhouse.io` 301 to `job-boards`;
- a subdomain move on one company domain;
- a cross-site redirect blocked before it is requested, with the domain in the message;
- `acme.github.io` to `other.github.io` blocked;
- a same-site redirect to sign-in blocked;
- a redirect to another page on the same site read for the reader to judge;
- an Ashby script-only page read through Ashby's endpoint;
- a company `gh_jid` shell read through the collected source's board, and not read that way without it;
- a job-site failure falling back to the page;
- failed checks giving the excerpt, the link and the paste option;
- a link that redaction would change being left out;
- job-site answers with fields of unexpected types read without an error.

Live, in a disposable workspace outside the repository (2026-12-08, Python 3.15.2):

- `opdisc run --force`: 240 of 249 sources succeeded and 22,020 leads were
  collected; 19,479 have a description excerpt.
- `opdisc validate-sources`: 234 validated, 6 valid-empty, 25 quarantined and
  9 failed. All 9 failures are HTTP 404s for whole boards (4 Ashby, 3 Greenhouse,
  2 Lever). The same sources failed in collection; their registry entries need
  review separately.
- Sample of two random active leads for each of the eight largest hosts (89.4%
  of leads), checked with the previous `fetch_page` and then with `check_lead`:

| Host (share) | Before | After |
| --- | --- | --- |
| boards.greenhouse.io (39.2%) | 2 failed: redirects to another domain | 2 passed through the job site |
| job-boards.greenhouse.io (26.4%) | 2 passed | 2 passed through the job site |
| jobs.ashbyhq.com (11.7%) | 2 failed: no visible text | 2 passed through the job site |
| jobs.lever.co (8.0%) | 2 passed | 2 passed through the job site |
| careers.datadoghq.com, www.coinbase.com, careers.airbnb.com (3.8%) | 6 passed | 6 passed through the job site, using the collected source's board |
| www.jumptrading.com (0.3%) | 2 passed with an 887-character shell that did not show the title | 2 passed through the job site, using the collected source's board |

On the same leads, the page route alone (no job-site read) passed 12 of 16.
Both `boards.greenhouse.io` leads followed the redirect to `job-boards`. Both
Jump leads were reported as "couldn't confirm" because the shell did not show
the title. Both Ashby leads still failed with no visible text. The sample is
small and was taken on one day.

Review follow-up (2026-12-09): a code review found the title match rejected
leads whose collected titles never appear verbatim on the page (sitemap titles
built from URL slugs, shortened list titles, RSS titles with an employer
prefix), and the redirect test reported "may be closed" when a site moved the
posting ID into the query string. Both heuristics were removed: the reader's
`supports_current_opportunity` and `availability` already make those calls.
The Jump shell above would now go to the reader instead of failing; it is read
through the job site first in any case. `posting_html` now skips job-site fields
of unexpected types instead of raising, and the app ends a run that hits an
unexpected error (core `web/agent_api.py`), so it can still be undone.

| Check after the follow-up | Windows Python 3.14.10 | Windows Python 3.15.2 |
| --- | --- | --- |
| Deterministic pytest suite with coverage | 646 passed, 86% | 646 passed, 86% |
| Ruff format, Ruff lint and mypy | Passed | Passed |
| `opdisc audit .` | 0 errors, 0 warnings | 0 errors, 0 warnings |
| Core checks (see the core VALIDATION.md) | Ruff, mypy, 528 passed | Ruff, mypy, 528 passed |

The live sample was not repeated after the follow-up; every lead in it was read
through the job site, which the follow-up did not change.

Live run of the 0.5.1 Assistant tasks (2026-12-09, Windows Python 3.14.10). The
owner's ChatGPT usage was exhausted, so the run went through a personal
development connection that sends the app's model calls to the installed Claude
Code CLI (model `sonnet`). That connection is not part of this change and is
unmerged; it needed one fix during the run (the model called the app's functions
as Claude Code tools instead of returning them). Everything else was this
branch's code, on a disposable synthetic workspace with the 2026-12-08
collection (22,021 leads):

- **Set up my opportunity profile** (66 s) imported the inbox résumé and proposed
  the screening profile with evidence, plus two knowledge-file edits for review.
  It left citizenship, GPA and opportunity type blank. Confirming the profile
  worked.
- **Refresh recommendations** (3 min 51 s) checked 10 leads on official pages:
  8 were read through the job site, and 2 failed with no visible text and
  returned the collected excerpt marked unconfirmed, with the paste option. It
  saved 2 picks and 6 deferrals with eligibility conclusions.
- **Undo run** removed all 16 changes; the board and findings were empty again.

The run review labelled both picks "AI opportunity deferral": their pages did not
state whether the posting was open, so the board held them for research, and the
label followed the board state. `pick_label` now names the change by the
Assistant's decision ("AI opportunity pick, needs research" in that case);
`tests/test_assistant_records.py` covers the three cases, and the core's
refresh test checks the labels. The Sign in with ChatGPT connection was not run
live; this change does not touch it.

| Check after the pick label | Windows Python 3.14.10 | Windows Python 3.15.2 |
| --- | --- | --- |
| Deterministic pytest suite with coverage | 649 passed, 86% | 649 passed, 86% |
| Ruff format, Ruff lint and mypy | Passed | Passed |
| `opdisc audit .` | 0 errors, 0 warnings | 0 errors, 0 warnings |
| Core checks (see the core VALIDATION.md) | Ruff, mypy, 528 passed | Ruff, mypy, 528 passed |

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
