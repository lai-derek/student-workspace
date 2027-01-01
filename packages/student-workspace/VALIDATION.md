# Validation: student-workspace (core)

Check results for changes to this package, as the owner asked for the 1.0.0 rehearsal fixes.
Cloud Linux results do not verify Windows behavior. Windows is the primary platform, and the
items under "Not verified" need a run on Windows before release.

## 2026-12-28: Claude and Gemini API keys (1.0.1)

Cloud Linux, Python 3.14, with stand-ins for Windows storage that aren't in the repository. No Chrome
or Edge, so the tests that open one didn't run here; CI runs them on Windows.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .` | Pass |
| `mypy` | 7 errors, the same as before the change: Windows-only modules on Linux |
| `python -m pytest` | Only failures 1.0.0 also has here, from the missing browser and fonts. `test_preparation.py` was stopped partway: each of its tests waits for that browser |
| `STUDENT_WORKSPACE_TEST_AI=<connection> python -m pytest`, suites without a browser | Pass on all four connections |

- The suites that script a model run on ChatGPT, OpenAI, Claude and Gemini. The fake Claude and Gemini
  refuse what their documentation says the real ones refuse, and check that each translated request asks
  what the app asked.
- A workspace, sign-in, key and model choice written the way 1.0.0 did are read unchanged.

**Not verified**

- Any live Claude or Gemini request: keys, model lists, replies, tool calls, web search, limits.
- Google's search suggestions in the installed app's window, light and dark.
- How well each service's small model does on automatic evaluation and Find.

## 2026-12-25: résumé tailoring

Native Windows 11, Python 3.14.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy` | Pass |
| `python -m pytest` | 1168 passed |
| `npx tsc --noEmit`, `npx vitest run` (frontend) | 332 passed |

- Résumé wording follows standard résumé form (accomplished X, measured by Y, by doing Z). The essay and
  answer guidance no longer reaches the résumé writer, its readers, the bullet editor or the résumé chat.
- Tailored with a real model for a hardware posting and an inference posting: the lead project and the
  skills changed places between them, and the page is filled.
- A line that breaks after a hyphen is no longer reported as text the PDF lost.
- A letter or answer that still holds a bracketed question for the student can't be attached or confirmed.
  Seen with a saved draft in the app.
- A complete run for a hardware posting with a real model: 90% of the page filled, the circuit project
  first, both written answers finished. The reviewers stopped at their round limit.
- A cover letter from a real model came out finished and signed, with no notes left in it.
- A pasted posting and a picture of one were read by a real model in 4 and 5 seconds, with the name,
  employer, place, deadline and type filled in.
- A saved street alone no longer answers a question that asks for the city, state and ZIP. Seen in a
  prepared application, where it had counted as complete.

## 2026-12-24 (final): polish from using the installed app

Native Windows 11, Python 3.14. The installed app was driven on a copy of a workspace and on a new,
empty one, at 1280 and 700 pixels wide.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy` | Pass |
| `python -m pytest` | 1095 collected, in parallel parts: all passed |
| `npx tsc --noEmit`, `npx vitest run` (frontend) | 277 passed |

- Search finds an application by company, and Home names the company.
- A given name saved with the family name in it fills a First name question without the family name.
- A name question whose description mentions a passport is filled, and no longer stops the browser fill.
- A form with a question the app never handles says so before the student confirms, with a button to
  read the form again. Checked in a browser on source code, on a copy of a workspace.
- A saved "no sponsorship" answers a sponsorship question that names H-1B as an example.
- A question about a saved detail offers it only when it is saved, and otherwise links to Profile.
- Sign in with ChatGPT opens OpenAI's page in the default browser from the installed app.
- Without AI, a new workspace ran a Find and prepared an application up to the steps that need AI.
  The page says once that AI isn't connected.
- With a real model, on source code from earlier the same day: preparation tailored a résumé and
  stopped at the site's human check, and the Assistant set a next step.

- Signing in with ChatGPT from the installed app returns to it and connects.
- A live hosted Greenhouse form is filled completely from source code: lists that load late, dropdowns
  that hide their typing box, a school search, a reformatted phone number, and saved private answers.
- Its submission was rehearsed with every send answered on this computer: the résumé upload and the
  application matched the confirmed package, and the receipt was recorded. Nothing reached the employer.

- Five live forms were read and filled from source code, with every save and submission answered on
  this computer: two on hosted Greenhouse, two on Ashby and one on Lever. Everything filled except
  the work authorization, citizenship and export control questions left to the student. A submission
  was rehearsed on both Greenhouse forms.
- A posting that was taken down says so.

**Not verified:** a real submission, whether Ashby's own server accepts the saves the app lets through,
and how a site's own check on the applicant treats the app's browser.

## 2026-12-24 (latest): the Assistant as a chat

Native Windows 11, Python 3.14.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy` | Pass |
| `python -m pytest -m "not live"` | 1038 collected, in parallel parts: all passed, after a test double was updated for the new streaming argument |
| `python -m pytest -m "not live"` (opportunity-discovery) | 965 passed, in parallel parts |
| `npx tsc --noEmit`, `npx vitest run` (frontend) | 269 passed |

With a real model, in the app's own pages, on a copy of a workspace:

- It answered questions about the workspace and general ones, updated two applications, saved a
  phone number, copied a résumé and changed its GPA, and asked before
  deleting the copy. From the floating chat it renamed "this application", and the page showed it.
- Find ran from the chat in about 2 minutes, down from 4, and showed its progress. Stop ended a
  running search in about a second.

## 2026-12-24 (later): fixes from installed-app testing

Native Windows 11, Python 3.14.

| Command | Result |
| --- | --- |
| `ruff format --check .`, `ruff check .`, `mypy` | Pass |
| `python -m pytest -m "not live"` | 1015 collected, in parallel parts: all passed except the 2 below |
| `npx tsc --noEmit`, `npx vitest run` (frontend) | 261 passed |
| `cargo test` (desktop) | 12 passed |

**Intermittent:** `test_a_security_check_on_step_two_pauses_and_recheck_resumes_there` and
`test_a_page_reload_midway_starts_again_from_the_page_the_site_shows` in `test_multistep_fill.py`
failed in two full runs, reporting "handoff" instead of "captcha". They pass alone, under load, and
in the same file order, on this code and the commit before it. The cause isn't known.

- **Outside links** open in the default browser from the installed app. The opener plugin's own
  click script had cancelled them; checked with real clicks against a local page.
- **Résumé assistant**, with a real model: a GPA change, a new job in place of an old entry, a web
  lookup, layout, order and contact edits, and undo of all of them. The GPA was in no request.
- **Saved details** fill a real Greenhouse form when it's read, including a GPA list and the city.
  Questions about a graduate or doctorate GPA are left to the student. Nothing was submitted.

## 2026-12-24: fixes from the 1.0.0 audit

Native Windows 11, Python 3.14, synthetic data only.

| Command | Result |
| --- | --- |
| `ruff format --check src tests`, `ruff check .`, `mypy` | Pass |
| `python -m pytest` | 982 passed, in parallel parts |

- **Private values in notes:** a labeled value is hidden in a list, quote, heading, table row or
  bold label, and a GPA in a sentence. Not recognized: a value on the line below its label, and a
  table with its labels in the top row. A posting's own line, such as "- Citizenship: ...", is
  hidden from the AI too.
- **No AI run starts** while the saved Personal details can't be opened.
- **Backups:** a damaged database is copied as it is; a file another program has locked is named
  and left out; a locked file of the app's own stops the backup. Restore refuses to replace a file
  it couldn't save first, and a rollback never removes one the backup had to leave out.
- **Forget Completely** refuses while the folder holds another application, damaged or not.
- **The change lock** is released by Windows when the app dies; tested by killing the process.
- **A damaged AI run record** is listed as unreadable and no longer hides the others.

## 2026-12-22 (later): Stage 2

Same environment, at the commit that added this section.

| Command | Result |
| --- | --- |
| `ruff format --check .` | 163 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` | The same 7 Windows-only errors |
| `python -m pytest` | 679 passed, 257 failed, 14 skipped |

The 257 failures are the same list as before. New tests in `tests/test_opportunity_evaluation.py`:
the skim, skills and follow-up calls are strict, sized for a reasoning model and redacted; the
review can name companies worth emailing.

## 2026-12-22: Stage 1, AI-led Find and the launch fix

Cloud Linux, Python 3.14, at the commit that added this section. Run from this folder.

| Command | Result |
| --- | --- |
| `ruff format --check .` | 163 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` | The same 7 Windows-only errors |
| `python -m pytest` | 677 passed, 257 failed, 14 skipped |

The 257 failures are the same list as before (the 255 Linux-only failures on 7bfff40 and the 2
Chrome-only tests in `tests/test_checkbox_groups.py`); none is new and none is in the changed
files. The 4 new skips are `tests/test_desktop_launch.py`, which runs only on Windows.

New or changed tests: `tests/test_desktop_launch.py` (the launch address opened as the shell
opens it gives the app; opened from a script in a `tauri.localhost` page gives 401; Chrome and
Edge) and `tests/test_opportunity_evaluation.py` (reading a request is one strict call and its answer
is cleaned; the review returns a verdict; a reasoning model gets `reasoning.effort` and the
larger budget, a model without reasoning gets the smaller budget and no effort setting).

### Not verified

- `tests/test_desktop_launch.py` on Windows: it runs in Windows CI (see the PR's checks).
- Whether the ChatGPT-plan connection accepts `reasoning.effort` and the larger
  `max_output_tokens`; only the fake provider was used. No live OpenAI call was made.

## 2026-12-21 (later): follow-ups on the same branch

Same environment, at the commit that added this section (after 1272d65).

| Command | Result |
| --- | --- |
| `ruff format --check .` | 162 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` | The same 7 Windows-only errors |
| `python -m pytest` | 675 passed, 257 failed, 10 skipped |

The 257 failures are the same list as above: the 255 that fail on 7bfff40 on Linux and the 2
Chrome-only tests in `tests/test_checkbox_groups.py`.

New tests: 3 in `tests/test_search.py` (a question in everyday words finds a note in other
words; the student's own words rank first; related words leave out the query's), and 5 in
`tests/test_assistant_chat.py` (adding a library project to make room and undoing it; single
library bullets joining their entry or bringing it into a new section; Undo keeping an added
item edited since; adding to a pinned version goes to a copy; no add into a hidden section).

Search, from the repository root: `python scripts/benchmark_search.py --data
scripts/search_benchmark_heldout.json`. Held-out reworded questions: right file first 1 of 24
(before 1), in the first five 9 of 24 (before 4); superseded first 1 of 4 (before 2); missing 3
of 8 returned something (before 3); old shown as current 0. Details in docs/benchmarks.md.

### Not verified (needs Windows)

- The Résumé Assistant adding a library entry against a real provider in the installed app.
- Search quality on a real workspace.

## 2026-12-21: 1.0.0 rehearsal fixes (branch `claude/1.0.0-rehearsal-fixes`)

Environment: cloud Linux, Python 3.14, packages installed in editable mode with `[dev]`.
Run from `packages/student-workspace/`.

| Command | Result |
| --- | --- |
| `ruff format --check .` | 160 files already formatted |
| `ruff check .` | All checks passed |
| `mypy` | 7 errors, all Windows-only attributes (`msvcrt`, `ctypes.WinDLL`) in `windows_protection.py`, `tools.py`, `credentials.py`; the same 7 as on 7bfff40 |
| `ruff format --check --config pyproject.toml ../../scripts`, `ruff check …` | Formatted; all checks passed |
| `python -m pytest` | 667 passed, 257 failed, 10 skipped |
| `python ../../scripts/check_nsis_template.py` (from the repository root) | NSIS template matches tauri-bundler 2.11.0 |

The 257 failures: 255 are exactly the list that fails on 7bfff40 on Linux (they need Windows
storage or the Edge and Chrome browser channels). The other 2 are new browser tests in
`tests/test_checkbox_groups.py` that need Chrome and stop at "Chromium distribution 'chrome' is
not found", like the existing browser tests. No test that passed on 7bfff40 fails now.

New tests: `tests/test_assistant_chat.py` (8, Résumé Assistant conversation), 5 Linux-runnable
tests in `tests/test_checkbox_groups.py` (select-all-that-apply groups),
`test_find_review_is_one_strict_call_with_redacted_evidence_and_feedback` in
`tests/test_opportunity_evaluation.py`.

### Not verified (needs Windows)

- The 2 browser tests in `tests/test_checkbox_groups.py`, with Chrome and with Edge.
- The Exa key saved through DPAPI in `%LOCALAPPDATA%\Student Workspace\AI` (the Linux tests
  use a stand-in store).
- An installed-app pass of the Résumé Assistant conversation against a real provider,
  including a pinned version being copied to a working version.
- Real employer forms with "select all that apply" groups.
