# Validation: student-workspace (core)

Check results for changes to this package, as the owner asked for the 1.0.0 rehearsal fixes.
Cloud Linux results do not verify Windows behavior. Windows is the primary platform, and the
items under "Not verified" need a run on Windows before release.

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
