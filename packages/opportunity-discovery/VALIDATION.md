# Validation: opportunity-discovery

Check results for changes to this package, as the owner asked for the 1.0.0 rehearsal fixes.
Cloud Linux results do not verify Windows behavior, and synthetic fixtures do not verify live
web search.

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
