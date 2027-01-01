# Validation: opportunity-discovery

Check results for changes to this package, as the owner asked for the 1.0.0 rehearsal fixes.
Cloud Linux results do not verify Windows behavior, and synthetic fixtures do not verify live
web search.

## 2026-12-28: Claude and Gemini API keys (1.0.1)

Cloud Linux, Python 3.14.

| Command | Result |
| --- | --- |
| `ruff format --check`, `ruff check` | Pass |
| `mypy` | 1 error, the same as before the change: `os.startfile` on Linux |
| `python -m pytest`, `opdisc audit .` | Pass; 0 errors, 0 warnings |

Find uses a fake model in these tests; no live OpenAI, Claude, Gemini or Exa call was made.

## 2026-12-25: the stage slider

Native Windows 11, Python 3.14.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy` | Pass |
| `python -m pytest` | 1041 passed |

- For you says which interests a role matches, and spreads one employer's many roles through the list.
- For you ranks by the order the student lists their interests in, and puts another college's own
  scholarships lower. On the same copy, electrical engineering roles led all three stages.
- When the last few days hold under five roles, Home and For you go back 7 days, then 30.
- A pay range that repeats its unit, such as "$50/hr - $70/hr", keeps both ends. 56 roles in one
  collection showed only the lower one.
- Underclassmen, Upperclassmen and Grads order For you and All roles. On a copy of a workspace with
  19,342 roles, changing it took about 6 seconds while AI work ran.
- The internship list on GitHub reads places separately and its "advanced degree" mark as a requirement,
  checked against the live list.

- A search for "California" takes in "Costa Mesa, CA" and "San Francisco". Before, only postings that
  spelled out the state counted: on that copy, 17,171 of 19,342 roles were dropped as outside it.
- Equal roles no longer reach the AI in alphabetical order, and one employer can't fill the list.
- Find followed the stage with a real model: one request returned early-career roles for Grads and
  internships for Underclassmen, from several employers each. One run of each; no web search.
- A run keeps its best 600 roles: a state-wide one went from 56 MB to 14 MB.
- A full check on a copy (242 sources, 7 minutes) replaced squashed board names ("Bostondynamics") with
  the employer's own on all but 48 of 4,910 roles.
- Only newly found, opened or reopened roles count as new. Before, that check's reworded postings filled
  "the last 3 days": 361 roles, against 83 now.
- One Find with web search on added roles from three companies not in the collection, with links and
  dates, in 290 seconds. Starting an application from its first match prepared the form: 6 questions
  were left for the student.
- Reopening the app shows the last finished Find again. Before, it was lost at every launch, because
  the browser's memory belongs to an address that changes each time.
- For you puts an interest named in the title first, and lowers postings over a month old or, for
  underclassmen, ones asking for juniors or seniors.
- All roles uses the For you order. Before, it rotated through categories: law insight days in London came
  ahead of hardware internships near the student. Its search matches words in any order.
- A search for companies in Outreach (one run with web search, 123 seconds) listed companies to email
  first, then those with a role.

## 2026-12-24 (final): posting dates and plainer lists

Native Windows 11, Python 3.14.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy` | Pass |
| `python -m pytest` | 973 passed |

- In one live Find, the posting check took 5 seconds, dated 31 of 60 roles and found 3 closed.
- List entries made of labelled fields show only what the role is, checked in the installed app.

## 2026-12-24 (later): fixes from installed-app testing

Native Windows 11, Python 3.14.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy` | Pass |
| `python -m pytest -m "not live"` | 973 passed |

- Find reads roles of the requested type first, up to 60, and nothing pads the list with other types.
- A follow-up changes the picks, and the reply shown is the one about the new picks.
- Checked once with a real model on saved results: an internship request returned only internships,
  and "more software ones" moved software roles up. Quality on other requests isn't measured.

## 2026-12-24: fixes from the 1.0.0 audit

Native Windows 11, Python 3.14. A fake AI and synthetic pages; no live search.

| Command | Result |
| --- | --- |
| `ruff format --check src tests`, `ruff check src tests`, `mypy` | Pass |
| `python -m pytest -m "not live"` | 960 passed, in parallel parts |
| `opdisc audit .` | 0 errors, 0 warnings |

New tests in `tests/test_find_recovery.py`:

- a weekly run searches with what the request says instead of stopping at a question;
- the open app and the scheduled run never run the same saved search at once, or one after the other;
- a follow-up the app was closed on is ended with its results kept, and another can be asked;
- Cancel never marks a finished search as running;
- a damaged saved search is listed, can be removed, and doesn't stop the others;
- Find, its follow-ups and weekly runs count as work in progress when the app closes.

## 2026-12-23: posting pages, from live Finds on Windows

Native Windows 11, Python 3.14. Unlike the entries below, these came from live OpenAI and Exa
runs in the installed app; the tests use synthetic companies in the layouts those runs returned.

| Command | Result |
| --- | --- |
| `ruff format --check src tests`, `ruff check src tests`, `mypy` | Pass |
| `python -m pytest -m "not live"` | 949 passed |
| `opdisc audit .` | 0 errors, 0 warnings |

- **One posting's page is one role** (`posting_page.py`): its title, employer, place, pay, date
  and qualifications. Before, a heading repeated in capitals made a second role, and a posting
  the search landed on never had its qualifications read.
- **Somebody else's site** (an investor's job board, a school's career page, a job search site)
  is named as where the role is listed. It is never the employer, the employer's website or
  "Opening on the employer's site".
- **Whose site it is** comes from comparing the site with the employer, so a job site nobody
  listed is still recognized, and a job site's list page is never one company's roles.
- **Dates** in short form ("Posted 19d ago"), **headings** such as "Qualifications You Must
  Have", and a board's one-word **name** for a company are read as the posting writes them.
- **Skills** count an earlier result's own roles while it's open.
- Tests in both packages no longer reach this computer's saved AI connection or search key.

## 2026-12-23 (later): PR 44 review, titles and employers

The owner's review of PR 44 found two more problems in `web_search.py`. Cloud Linux, Python
3.14, at the commit that added this section; synthetic pages only, no live Exa call.

| Command | Result |
| --- | --- |
| `ruff format --check src tests scripts/demo_workspace.py scripts/measure_find_review.py` | 147 files already formatted |
| `ruff check` (same paths) | All checks passed |
| `mypy` | The same 1 Windows-only error |
| `python -m pytest -m "not live"` | 880 passed, 2 skipped (was 859) |
| `opdisc audit .` | 255 publication-candidate files, 0 errors, 0 warnings |

- **Titles that start with a one-word role.** `role_title()` rejected "Intern, Hardware
  Engineering", "Intern - Avionics", "Internship, Electrical Engineering (Summer 2027)", "Engineer,
  Propulsion" and "Co-op, Test Engineering". Now only a bare label with nothing after it is
  rejected. Tests: each title, the bare labels, and a careers page through `roles_on()`.
- **Places, terms, job types and page names as the employer.** `branded()` and `_name_from()`
  skip a segment such as "Los Angeles, CA", "Summer 2027", "Remote", "Full-time", "About Us" or
  "Contact" and use the real employer if one remains, else the website's name, or unknown on a
  board. "Acme, Inc." is still an employer. `company_facts()` now takes the page's own JobPosting
  employer over the search title's name, and a posting page named by both its browser title and
  its heading is one role with the structured title and employer. Tests: eight title cases on a
  company site and on a board, the posting's employer over a bad search title, one role per
  posting page with its requisition and location kept, and a Find card end to end.

The 21 new tests in `tests/test_posting_names.py`: 16 failed before the fix.

## 2026-12-23: Find rehearsal follow-up (branch `claude/1.0.0-find-rehearsal-follow-up`)

Fixes for four Find defects from the owner's Windows rehearsal of PR 43, branched from its head
`f08a31f`. Cloud Linux, Python 3.14, at the commit that added this section. Synthetic pages and
a fake model only; no live OpenAI or Exa call was made.

| Command | Result |
| --- | --- |
| `ruff format --check src tests scripts/demo_workspace.py scripts/measure_find_review.py` | 147 files already formatted |
| `ruff check` (same paths) | All checks passed |
| `mypy` | The same 1 Windows-only error |
| `python -m pytest -m "not live"` | 859 passed, 2 skipped (was 842) |
| `opdisc audit .` | 255 publication-candidate files, 0 errors, 0 warnings |

What each fix changed and the check that covers it:

- **A. Card title and employer.** A card took its employer from the hiring board's domain
  ("Greenhouse"), from the first part of a "Role - Employer" title, or from a browser title
  ("Job Application for … at …"), and could take a one-word label ("Intern") as the role. The
  title and employer now come from the posting itself: a single schema.org JobPosting on the
  page, an application frame, or an "at Employer" title part. A board is kept as the source
  (`board`), never the employer, and each employer on a board is its own company. When the
  posting names no employer the card says so. New `tests/test_posting_names.py` (14): a board
  posting's title and employer, two employers on one board kept apart, the saved idea agrees with
  the card, a generic label beside the real title, an unknown employer with its board, title
  splitting cases, one-word labels, JobPosting data trusted only when single and not naming a
  board, pages that disagree leave the employer unknown, and board keys. Two older tests in
  `tests/test_web_search.py` encoded the wrong employer and were corrected.
- **C. Saved search title.** A search the student doesn't name is shown by its whole request, not
  its first 80 characters. Records saved before this are read, never rewritten: a stored name
  that is the request cut at 80 characters shows the whole request; any other name is kept as the
  student's. New tests in `tests/test_find_stage2.py`: save and reload the rehearsal's example
  request with weekly runs still off; an earlier cut-off record, a custom label, and a rename.
- **D. Earlier results count.** A follow-up that chooses again or searches more now records the
  round's result count, result ids in order, what was left out and duplicates combined, before it
  changes them. New test in `tests/test_find_stage2.py`: a search that adds a company, a
  re-review over the same results, an answer that adds no round, all read back after a reload.

B (the status bar) is a frontend change; see `frontend/VALIDATION.md`.

Runs stored before this keep the cards they were built with; a new Find shows the corrected ones.
Saved records and application data aren't changed.

### Not verified

- Titles and employers on live boards and company sites through Exa; the fixtures cover the
  shapes seen in the rehearsal (Greenhouse, application frames, "Role - Employer" titles).
- Repeating the rehearsal's hardware internship query and its follow-ups on Windows.

## 2026-12-22 (later): Stage 2, built without the owner's Stage 1 search notes

Cloud Linux, Python 3.14, at the commit that added this section. Fake model and fake search
only; no live OpenAI or Exa call was made.

| Command | Result |
| --- | --- |
| `ruff format --check src tests scripts/demo_workspace.py scripts/measure_find_review.py` | 146 files already formatted |
| `ruff check` (same paths) | All checks passed |
| `mypy` | The same 1 Windows-only error |
| `python -m pytest -m "not live"` | 842 passed, 2 skipped (was 820) |
| `opdisc audit .` | 254 publication-candidate files, 0 errors, 0 warnings |
| `python scripts/measure_find_review.py` | 300 roles: one pass 51,200 chars, two passes 75,335 chars; 100 roles: 51,200 and 50,917 (see docs/benchmarks.md) |

New tests: `tests/test_find_stage2.py` (19): the skim sees short rows only and the read gets its
picks first, unknown and repeated ids ignored; 30 roles or fewer skip the skim; a failed skim or
a reviewer without one keeps one pass; the skim sees at most 300; companies worth emailing come
only from companies without a listed role, at most three, never a role; follow-ups answered from
the results, choosing again with the earlier result kept, searching more with a private search
left out, saying so without AI, one at a time; the choices summary guides the review only with
enough history, never holds notes, and can be corrected and cleared; a saved search runs weekly
only when turned on, with its own web limit, shows only new roles, respects the daily AI limit,
and never saves, dismisses or applies. `tests/test_skill_names.py` (3): only skills in the
posting's own words are kept and names merged; counts use the AI's names and fall back to the
fixed list; recent searches count each role once.

### Not verified

- Any of this with a live model or live Exa: the skim's picks, follow-up answers, company picks
  and skill names on real postings, and how long two passes take.
- A weekly run from the Windows Task Scheduler (`run.ps1`) on a real machine.

## 2026-12-22: Stage 1, AI-led Find

Cloud Linux, Python 3.14, at the commit that added this section. Fake model and fake search
only; no live OpenAI or Exa call was made.

| Command | Result |
| --- | --- |
| `ruff format --check src tests scripts/demo_workspace.py` | 139 files already formatted |
| `ruff check src tests scripts/demo_workspace.py` | All checks passed |
| `mypy` | The same 1 Windows-only error |
| `python -m pytest -m "not live"` | 820 passed, 2 skipped |
| `opdisc audit .` | 247 publication-candidate files, 0 errors, 0 warnings |

New tests: `tests/test_find_ai.py` (13): the AI's reading and other wants reach both calls
but never Exa, and one Find makes two calls but counts once; a search with private details is
left out and the rest are sent; the name, contact details and private notes reach neither AI
call; a chip set by hand wins and stays, and only edited chips search again; "anywhere in
California" is searched, in Find and the Assistant, and a question is never asked twice;
exploration results and roles without a keyword reach the review (the pool's reserved places
and source turns); the "recommends nothing" fallback; Find without AI, without a key and at the
limit; no request is sent before the notice; Cancel stops the wait and keeps what was found.
`tests/test_posting_dates.py` (5 tests, 15 cases): board dates trusted only from Ashby and
SmartRecruiters, a web posting's date only when it states one, a month without a year, age and
its weight, fit and recency ordered together. In `tests/test_find_flow.py`: broad places are
searched, places in another state or country aren't California metros, California places keep
their metro, the validator keeps the four rules and nothing more, and a failed retry keeps the
valid picks of the first answer. In `tests/test_finder_web.py`: dismissing with and without a
reason, old dismissals still load, an unknown reason is refused with 422.

### Not verified

- The AI reading real requests and writing useful searches, and the review's picks on real
  postings: these need the owner's live run.
- Live Exa results for AI-written searches.

## 2026-12-21 (later): unchanged refresh

Same environment, at 9a10bf2 and later (no further discovery changes).

| Command | Result |
| --- | --- |
| `ruff format --check src tests scripts/demo_workspace.py` | 135 files already formatted |
| `ruff check src tests scripts/demo_workspace.py` | All checks passed |
| `mypy` | The same 1 Windows-only error |
| `python -m pytest -m "not live"` | 769 passed, 2 skipped |
| `opdisc audit .` | 243 publication-candidate files, 0 errors, 0 warnings |

New test: `test_an_unchanged_refresh_skips_work_and_any_changed_input_screens_again` in
`tests/test_screening.py` (a changed `screening.json`, profile or collection screens again, and
a damaged `screening.json` is still refused).

`scripts/benchmark_discovery.py`, 5,000 postings, refresh with nothing changed: 148.69 ms before,
7.54 ms after (1,000: 2.17 ms; 10,000: 14.39 ms). Other workloads unchanged. Details in
docs/benchmarks.md.

### Not verified

- The refresh timings on native Windows.

## 2026-12-21: 1.0.0 rehearsal fixes (branch `claude/1.0.0-rehearsal-fixes`)

Environment: cloud Linux, Python 3.14, packages installed in editable mode with `[dev]`.
Run from `packages/opportunity-discovery/`.

| Command | Result |
| --- | --- |
| `ruff format --check src tests scripts/demo_workspace.py` | 135 files already formatted |
| `ruff check src tests scripts/demo_workspace.py` | All checks passed |
| `mypy` | 1 error: `os.startfile` in `outreach.py`, Windows-only; the same as on 7bfff40 |
| `python -m pytest -m "not live"` | 768 passed, 2 skipped (7bfff40: 758 passed) |
| `opdisc audit .` | 242 publication-candidate files, 0 errors, 0 warnings |

`opdisc validate-sources` was not run: it calls live sites, and no change here touches the
source registry or adapters.

New tests in `tests/test_find_flow.py` (10), including the regression for the rehearsal's
"GTM Engineer, New Grad" result: a synthetic careers page with "Hardware Engineering Intern",
"GTM Engineer, New Grad" and "Senior Firmware Engineer", searched as a beginner internship
with hardware interests. The new-grad role is never among the matches, with or without AI,
and each web role keeps its own stated location. `tests/test_finder_web.py` and
`tests/test_web_search.py` were updated for the removed preflight and the default of using web
search when a key is set up.

### Not verified

- Live Exa search and the AI review against a real provider: only recorded synthetic
  responses and a fake reviewer were used.
- The quality of the review's picks on real postings.
- Saving the Exa key in Settings on Windows (DPAPI).
