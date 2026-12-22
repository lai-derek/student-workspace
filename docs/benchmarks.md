# Application Studio benchmarks

`scripts/benchmark_studio.py` measures how long structural edits take without
AI and whether the downloaded Typst source reproduces the downloaded PDF. Run it from the
repository with the core package installed:

```powershell
python scripts/benchmark_studio.py --edits 300 --output report.md
python scripts/benchmark_studio.py --tex path\to\resume.tex   # your own Jake's-style resume
```

It starts the real server on 127.0.0.1 in a throwaway workspace, imports a
resume, and sends requests over HTTP the way the browser does. Each "edit" below
is the change request plus the preview the interface loads afterwards.

## Results, 2026-12-01 (downloads)

Windows 11, Intel Core Ultra 5 335, Typst 0.15.2, the synthetic test resume
(4 entries, 4 bullets), with the download path that replaced export. Memory was
not measured (psutil wasn't installed).

| | Python 3.14.10 | Python 3.15.2 |
| --- | --- | --- |
| 15 structural edits | 0 AI turns, 303 ms in total | 0 AI turns, 304 ms in total |
| One edit, median (change + new preview) | 20.6 ms | 21.4 ms |
| Downloaded .typ compiles to the downloaded PDF | yes, byte for byte | yes, byte for byte |
| Parse check | ok | ok |
| 300 edits in a row: median / p95 / max | 20.6 / 22.7 / 118.5 ms | 20.3 / 21.8 / 86.4 ms |
| Download (.pdf + .typ) | 70 ms | 64 ms |
| Verify (compile the downloaded .typ and compare) | 51 ms | 49 ms |
| Import the LaTeX resume | 63 ms | 53 ms |
| First preview (includes loading fonts) | 1,460 ms | 107 ms |

The downloaded PDF is 32.5 KB and the .typ 9.0 KB. A changed .typ fails the
comparison, so the check isn't vacuous.

## Results, 2026-11-22

These came from the export path that downloads later replaced: the export and
verify rows below wrote files and recompiled them from disk. The other timings
are unaffected by that change but weren't measured again, except as above.

Windows 11, Intel Core Ultra 5 335, Python 3.15.2, Typst 0.15.2.

| | Synthetic test resume (4 entries, 4 bullets) | A real one-page resume (7 entries, 12 bullets) |
| --- | --- | --- |
| 15 structural edits | 0 AI turns, 298 ms in total | 0 AI turns, 371 ms in total |
| One edit, median (change + new preview) | 20.7 ms | 26.6 ms |
| Exported PDF reproduced from its source | yes, byte for byte | yes, byte for byte |
| Parse check | ok | ok |
| 300 edits in a row: median / p95 / max | 22.0 / 24.3 / 108.7 ms | 26.7 / 30.4 / 118.7 ms |
| Server memory across those 300 edits | 110.2 → 110.5 MB | 121.2 → 121.6 MB |

The real resume is the one from the AI-assisted editing session that motivated the studio.
Only its counts and timings are recorded here. It imported from LaTeX with
every word intact (442 words before and after), and its edits were the kinds
that each took an AI turn in that session: moving and hiding bullets, rewording,
picking a variant, and tightening spacing to fit the page.

### Where the time goes (real resume)

| Operation | Time |
| --- | --- |
| Typst compile after an edit, median / p95 (Jake-style; Classic and Modern within 1 ms) | 8.4 / 10.2 ms |
| Typst first compile of a template | 53–67 ms |
| Change request (save to SQLite, return the updated resume) | 10–14 ms |
| Preview request (compile, find bullet positions, send the PDF) | 14–16 ms |
| Import the LaTeX resume | 89 ms |
| Export (.typ + .pdf), the old export path | 114 ms |
| Verify an export (recompile from disk and compare), the old export path | 61 ms |
| Screening checks (parse check + keyword coverage) | 56 ms |

A preview response is about 61 KB (the PDF plus bullet positions); the exported
PDF was 45 KB.

### Measured separately

- Starting `student-workspace serve` until it prints its link: about 960 ms,
  mostly loading Python packages. The first preview after that took 71–75 ms in
  two runs.
- In the browser, the first preview after opening the studio showed 1.7 s while
  the page was still loading its scripts and pdf.js; every later edit showed
  about 18 ms there.
- The occasional slow edit (max about 110 ms of 300) did not grow over the run.

Results come from one computer. Typst against LaTeX is in
[decisions.md](decisions.md#2026-11-20-the-resume-studio-typesets-with-typst-not-latex).

# Search benchmark

Measured 2026-11-29 on Windows 11. The implementation uses keyword search. The
synthetic test met the original threshold for adding semantic results. A later
pilot on private notes led to deferring that choice until a blind workspace test
can confirm the gain.

## Private workspace pilot

The index covered 697 files and 8,721 passages. Target notes came from a narrower
pool of 98 Markdown notes in five folders. A seeded draw selected 24 notes and
22 were used. Three questions accepted either of two files. For each question,
the author wrote an everyday version and a wording closer to the notes before
running the rankings. Each cell shows the number of questions with an accepted
file in the first five and first ten results.

| Search | Everyday question | Reworded |
| --- | --- | --- |
| Keyword | 3 / 6 | 19 / 22 |
| Keyword blended with potion-base-8M | 4 / 6 | 20 / 21 |
| Keyword blended with potion-base-32M | 4 / 7 | 18 / 21 |
| Keyword blended with bge-small-en-v1.5 | 8 / 9 | 22 / 22 |
| Semantic only: 8M, 32M, bge-small | 3 / 5, 5 / 6, 6 / 9 | not recorded |

The author had seen excerpts before writing both versions. This can affect the
relative ranking of the methods as well as the rewording result. Treat 19 of 22
as a best case for wording informed by the answer notes. The test does not
estimate how often an agent will find the right note without seeing it first.
The notes and questions are private.

## Synthetic held-out test

The [development set](../scripts/search_benchmark.json) was used to choose
settings. The [held-out set](../scripts/search_benchmark_heldout.json) was
locked before scoring, with SHA-256
`d7110b99aac38a7cf11c9d6e5f0fca9fdcb435c9b9ab70dac4c45fad73eaa9a9`.
The original rule picked potion-base-8M. It would qualify by finding at least
four more paraphrase answers within the same ten-file budget and keeping every
exact or supersession answer found in the first five keyword results. The
tested design kept up to five keyword results first and appended up to five
distinct semantic matches.

| Search within a ten-file budget | Paraphrases, out of 24 |
| --- | --- |
| Up to ten keyword results | 4 |
| Up to five keyword results plus potion-base-8M | 17 |
| Up to five keyword results plus potion-base-32M | 20 |
| Up to five keyword results plus potion-retrieval-32M | 18 |
| Up to five keyword results plus bge-small-en-v1.5 | 23 |

potion-base-8M passed the rule, retaining all eight exact answers and all three
supersession answers present in the first five keyword results. The other
models were comparison runs. With the same held-out data, keyword search
returned evidence for three of eight questions with no answer. The semantic
results returned something for all eight, and the observed similarity scores
did not give a threshold that separated correct matches from these queries.

The private-note pilot tested blended rankings and had a different answer
pool and result budget. Its results motivated keeping keyword search for
this release. They do not invalidate the synthetic threshold or measure the
same five-plus-five design.

## Reproducing the public comparison

These commands run the public synthetic keyword tests and the optional
FastEmbed blend. The embedding interpreter needs FastEmbed and access to
download or load the model. The locked five-plus-five run used a separate
experimental harness with Model2Vec for the potion models. The commands below
do not reproduce that harness or the private workspace pilot.

```powershell
python scripts/benchmark_search.py
python scripts/benchmark_search.py --data scripts/search_benchmark_heldout.json
python scripts/benchmark_search.py --data scripts/search_benchmark_heldout.json --embed-python path\to\python.exe
```

In the private pilot, one keyword index build took about six seconds. The
FastEmbed transformer run used a separate interpreter and took about 11
minutes to embed the corpus. The static-model indexing timing was not verified.

# Form-filling helper

Measured 2026-12-06 on native Windows. The one-field helper set one custom
widget at a time on live public job forms, in a new Chrome profile, with
synthetic values. It used Sign in with ChatGPT and `gpt-6.2-sol` at low
reasoning effort. Codex CLI 0.174.0 used the same model and the same restricted
browser controls through a temporary MCP server. There was one attempt per cell.
Timing starts after the field loaded. "Exact" means code read back the selected
value, or the chosen file's name, and it matched.

| Form | Widget | Accessibility tree | Cropped screenshot | Codex CLI |
| --- | --- | --- | --- | --- |
| Headlands (Greenhouse) | School typeahead | exact, 3 calls, 5.96 s | exact, 3, 7.37 s | exact, 12, 21.97 s |
| Headlands (Greenhouse) | Résumé upload | exact, 1, 1.66 s | exact, 1, 2.60 s | exact, 6, 11.12 s |
| Cloudflare (Greenhouse) | Location typeahead | exact, 3, 6.50 s | exact, 3, 6.64 s | exact, 12, 19.96 s |
| Study.com (Greenhouse) | Degree dropdown | exact, 2, 4.80 s | exact, 2, 3.89 s | exact, 8, 15.09 s |
| Zyte (Workable) | English level dropdown | exact, 2, 5.01 s | stopped, 1, 1.51 s | exact, 9, 17.55 s |
| Zyte (Workable) | Résumé upload | exact, 1, 1.64 s | exact, 1, 1.84 s | exact, 6, 10.91 s |

| Approach | Exact | Median calls | Median seconds |
| --- | ---: | ---: | ---: |
| Accessibility tree | 6/6 | 2 | 4.90 |
| Cropped screenshot | 5/6 | 1.5 | 3.25 |
| Codex CLI | 6/6 | 8.5 | 16.32 |

The app uses the accessibility tree first and a cropped screenshot when labels
are incomplete. Nothing was submitted: the browser blocked every request except
the page load, and the harness refused navigation and Submit in 18 checks. Two
Lever forms showed CAPTCHAs and were skipped. The measuring harness ran outside
this repository and is not included.

# Opportunity Discovery benchmarks (0.20)

`packages/opportunity-discovery/scripts/benchmark_discovery.py` times deterministic screening,
the local search and skill counting on generated postings. Everything comes from a fixed seed
(20261220) and the synthetic demo screening profile in the test fixtures; no network, model
or private data is involved, and building the fixtures is never timed. Run it from
`packages/opportunity-discovery` with the packages installed:

```powershell
python scripts/benchmark_discovery.py --sizes 1000 5000 10000 --output discovery.json
python scripts/benchmark_discovery.py --sizes 5000 --profile-run screen_cold
```

What it measures is local CPU time inside one Python process: not server or browser
latency, and not a cold process start (each "new collection" run uses a new workspace in a
process whose imports are already loaded). Cold screening runs are 5 per size (3 at 10,000);
warm search and skill runs are 30, so p95 is given only for those.

## Screening: hash once, compile once

Problem: refreshing a collection that hadn't changed still took 143 ms at 5,000 postings,
and screening a new one 812 ms. Profiling showed the profile being hashed again for every
posting, each posting hashed twice, and regular expressions looked up in Python's pattern
cache on every call in the two hottest helpers (interest matching and requirement
modality), about a fifth of the cold time.

Change: `screen_collection` hashes the profile once and each posting once and passes both
on; interest patterns and the requirement-modality and sentence-splitting patterns are
compiled once. Same patterns, flags and order.

Quality check: on the 5,000-posting set, every screening record (state, lane, reasons,
questions, focus, hashes), the local search order and the skill counts were compared
field by field with the unchanged code: all identical. The full Opportunity Discovery
suite passed (744 passed, 2 skipped).

Results, 2026-12-20. Cloud Linux x86_64, Python 3.14.6, synthetic postings. Before is
b95fe16; after is the commit that added this section. Medians in milliseconds.

| Postings | Workload | Before | After | Runs |
| --- | --- | --- | --- | --- |
| 1,000 | Screen a new collection | 164.69 | 132.04 | 5 |
| 1,000 | Refresh, nothing changed | 27.24 | 20.4 | 5 |
| 1,000 | Refresh, 1% of postings changed | 35.25 | 26.99 | 5 |
| 1,000 | Refresh after a profile change | 182.85 | 142.99 | 5 |
| 1,000 | Local search (warm) | 20.12 / p95 20.74 | 19.01 / p95 19.33 | 30 |
| 1,000 | Skill counts over all roles (warm) | 39.83 / p95 42.28 | 38.08 / p95 41.25 | 30 |
| 5,000 | Screen a new collection | 812.47 | 652.67 | 5 |
| 5,000 | Refresh, nothing changed | 143.01 | 105.22 | 5 |
| 5,000 | Refresh, 1% of postings changed | 177.44 | 135.56 | 5 |
| 5,000 | Refresh after a profile change | 917.11 | 714.58 | 5 |
| 5,000 | Local search (warm) | 104.85 / p95 106.82 | 104.85 / p95 107.49 | 30 |
| 5,000 | Skill counts over all roles (warm) | 200.94 / p95 237.37 | 202.34 / p95 236.09 | 30 |
| 10,000 | Screen a new collection | 1626.82 | 1382.11 | 3 |
| 10,000 | Refresh, nothing changed | 301.71 | 219.13 | 3 |
| 10,000 | Refresh, 1% of postings changed | 353.86 | 284.0 | 3 |
| 10,000 | Refresh after a profile change | 1843.55 | 1486.15 | 3 |
| 10,000 | Local search (warm) | 214.31 / p95 246.72 | 212.84 / p95 247.43 | 30 |
| 10,000 | Skill counts over all roles (warm) | 401.93 / p95 457.35 | 399.05 / p95 448.03 | 30 |
Hashing alone (the first change) took the 5,000-posting refresh from 143 to 109 ms and the
new collection from 812 to 767 ms; compiling the patterns accounts for the rest of the
new-collection gain. Search and skill counting were not changed, and their small
differences are run-to-run noise.

Limitations: these are cloud timings, not native Windows ones, and the postings are
generated, with six requirement texts repeated. Real collections have more varied text,
so absolute times will differ; the hashing saving does not depend on the text. The
directional goals for 5,000 roles (new screening under 500 ms, warm under 25 ms) are not
met here: a refresh with nothing changed still reads and validates the whole screening
file (about 105 ms). That was left alone, because skipping the validation would trade
safety for speed.

### Refresh with nothing changed (2026-12-21)

A refresh now first hashes the exact bytes the last full screening read: the export
manifest, its candidates file (also checked against the manifest's own hash), the board,
the screening profile, `screening.json`, and the screening code itself, together with
`SCREENING_VERSION`. When every hash matches what the last full screening validated and
wrote (kept in `screening-check.json`), the refresh returns the same counts without
parsing or re-validating anything. Any changed byte, including a hand edit to
`screening.json`, runs the full screening and its validation as before, so validation
safety is unchanged.

Same machine and command; before is 4dd4ad8, medians in milliseconds.

| Postings | Workload | Before | After |
| --- | --- | --- | --- |
| 1,000 | Refresh, nothing changed | not measured | 2.17 |
| 5,000 | Refresh, nothing changed | 148.69 | 7.54 |
| 5,000 | Screen a new collection | 1011.94 | 900.87 |
| 5,000 | Refresh, 1% of postings changed | 208.11 | 209.62 |
| 5,000 | Refresh after a profile change | 1046.11 | 989.75 |
| 10,000 | Refresh, nothing changed | not measured | 14.39 |

This run's 5,000-posting "before" (149 ms) is slower than the 105 ms recorded above, which
is run-to-run and machine variation on shared cloud hardware. The 25 ms goal for an
unchanged refresh is met here; it is not yet measured on native Windows. The other
workloads were not changed.

## Local evidence search (held-out set)

`python scripts/benchmark_search.py --data scripts/search_benchmark_heldout.json` on the same
machine, keyword search (SQLite FTS5, BM25) only. The embedding comparison needs a model
download and was not run.

| Queries | Count | Right file first | Right file in first 5 | Old shown as current |
| --- | --- | --- | --- | --- |
| exact | 8 | 8 | 8 | 0 |
| paraphrase | 24 | 1 | 4 | 0 |
| superseded | 4 | 2 | 3 | 0 |
| missing (should find nothing) | 8 | - | 3 returned something | 0 |

Keyword search finds exact wording and never presents a superseded note as current, but it
misses most paraphrases and returns something for 3 of 8 questions it can't answer.

### With related-word expansion (2026-12-21)

Keyword search now widens a question with related everyday words from a small local
thesaurus (`student_workspace/search_terms.py`), so "how much will it cost?" also finds a
note about fees and tuition. Passages that contain all of the student's own words still
rank first. It runs on this computer, needs no model or download, and sends nothing
anywhere.

| Queries | Count | First, before | First, after | First 5, before | First 5, after |
| --- | --- | --- | --- | --- | --- |
| exact | 8 | 8 | 8 | 8 | 8 |
| paraphrase | 24 | 1 | 1 | 4 | 9 |
| superseded | 4 | 2 | 1 | 3 | 3 |
| missing (should find nothing) | 8 | 3 returned something | 3 returned something | - | - |

Old shown as current stayed at 0. The held-out set was run once after the change and its
questions were not read, so the thesaurus was not fitted to it. On the development set
(`scripts/search_benchmark.json`), which was used to choose the word groups and so
overstates the gain, paraphrases found first went from 4 to 13 of 16 and in the first five
from 6 to 14.

Paraphrase recall is still well short of good: the right file comes first for only 1 of
24 held-out paraphrases. One superseded question lost its first-place answer. Closing the
rest of the gap likely needs the optional embedding search, which was not run here.

## Find's review: one pass against two (2026-12-22)

`packages/opportunity-discovery/scripts/measure_find_review.py` builds the exact payloads
Find's review would send for synthetic roles with requirements of a typical posting's length,
with no network and no model, and prints their size. Tokens are estimated as characters / 4.
Cloud Linux:

| Roles found | One pass (Stage 1) | Two passes (Stage 2) |
| --- | --- | --- |
| 100 | 1 call, reads 40: 51,200 chars (about 12,800 tokens) | 2 calls, skims 100 and reads 30: 50,917 chars (about 12,700 tokens) |
| 300 | 1 call, reads 40: 51,200 chars (about 12,800 tokens) | 2 calls, skims 300 and reads 30: 75,335 chars (about 18,800 tokens) |

The app's own work is about 1 ms either way. Two passes send about the same at 100 roles and
about half again as much at 300, in exchange for every role being seen. The extra call adds
one model round trip; how long that takes, and the output tokens, depend on the model and
weren't measured (no live calls). The skim sends a row per role (`find_review.SKIM_COLUMNS`)
instead of an object, which halved its size.
