# AGENTS.md — instructions for future coding agents

Read this before changing anything in this repository.

## What this repository is

This repository contains the public deterministic collector and provider-neutral
tools for an explicitly selected private workspace. The collector collects,
normalizes, deduplicates, and exports broad public opportunity leads. Personal
screening, eligibility and the shared recommendations that Home and
Opportunities show run only against the selected private workspace. Applications
and drafting belong to the core.

It is a Student Workspace tool: the separate `student-workspace` package owns
workspace setup, shared state helpers, the source registry, backup/restore/audit,
the shared application record, agent requests and installation. This repository declares how it joins a
workspace in `student-workspace-tool.json` and implements its `setup` and `check`
hooks in `tool_setup.py`. In an installed workspace the collector's database,
exports and logs live in `.student-workspace/opportunity-discovery/`. Runtime
private state must remain below the selected workspace root and outside this
checkout; it never belongs in public exports or fixtures.

## Hard rules

1. **Keep applicant state private.** Applicant data and personal eligibility
   decisions are forbidden in this public repository, collector SQLite,
   fixtures, and public exports. Generic provider-neutral tools may read and
   write those values only within an explicitly selected external private
   workspace. No personal data may be committed, and this engine must not add
   a model/LLM/API dependency. This tool may invoke the core's bounded evaluator
   on a private shortlist after the collection completes. Personal screening,
   findings and recommendations stay in the private workspace.
2. **Generated live data must remain untracked.** `data/`, `output/`, `logs/`,
   SQLite files, fetched payloads, caches — never commit them. Run
   `opdisc audit` before publishing anything.
3. **Source failures must not become empty results or closures.** A failed
   check preserves the last successful state. A record missing from one failed
   or partial response is not "closed"; closure requires consecutive
   *successful* checks (`change_detection.closed_after_consecutive_successes`).
4. **New adapters require fixtures, provenance, source-health behavior, and
   tests.** No adapter may be added with only live-endpoint evidence.
   Adapters must distinguish a valid empty result from a failure.
5. **Architectural or scoring changes require validation.** Update fixtures,
   run the full suite, run `opdisc validate-sources`, and record results in
   the maintainer's private notes, not in this repository. Do not silently change identity, reconciliation, or
   scoring semantics — stable IDs must survive so downstream dismissals
   persist across runs.
6. **Automatic scheduled runs must not rewrite source rules, code, weights,
   or configuration.** The Task Scheduler task only runs the command line from
   the app's install, through `scripts/run.ps1`, for one workspace (i.e.,
   `python.exe -m opportunity_discovery.cli --workspace WORKSPACE run`). It is
   registered only when the student turns daily collection on. Registry edits
   are human/agent actions, reviewed, never automated. A successful run can
   invoke the configured private opportunity evaluator after exporting.
   Find, with its AI calls and web searches, runs only when the student starts
   it, with one exception: a saved search the student turned on for a weekly
   run (`saved_searches.py`) may run from that scheduled run or while the app is
   open, within its own web search limit and the daily AI limit. It only finds:
   it never saves, dismisses, applies or sends. Nothing broader runs on a
   schedule.
7. **No application submission or authenticated-source automation is allowed.**
   No logins, no CAPTCHA bypassing, no rate-limit abuse, no scraping of paid
   or account-gated boards, no submissions/messages/uploads anywhere.

## Non-negotiable design invariants

- Two-layer data contract: the collector, its SQLite and public exports record
  only what a *public source says*. Personal eligibility and priority are
  computed only against the private workspace and never written to them. See
  `docs/INTEGRATION_CONTRACT.md`.
- Missing information is `unknown`, never invented.
- All collected candidates stay in SQLite; filtering controls review/export
  lanes only, never destructive deletion of normalized history.
- Stable candidate identity: provider requisition ID > normalized official
  URL > org+req > exact composite. Never merge records on fuzzy title
  similarity.
- Exports are atomic (temp file + `os.replace`) and deterministic (stable
  ordering, stable hashes for identical state).
- Everything must work natively on Windows (pathlib only, no POSIX-only APIs,
  atomic replace via `os.replace`).
- Use `Path` for filesystem operations. For relative paths written to JSON,
  manifests, or command responses, use forward slashes
  (`path.relative_to(root).as_posix()`), not `str(path.relative_to(root))`.
- WSL/Linux tests do not verify native Windows behavior. Before calling a PR
  ready to merge, inspect all CI jobs, including Windows; fix failing checks
  or explicitly report that they remain unverified.

## Routine audit checklist for future agents

Measure, using the DB and exports (see `docs/AUDITING_AND_IMPROVEMENT.md` for
exact queries):

- Source success and degradation rates; sources that repeatedly fail or
  produce no novel value.
- Novel candidate yield per source and per cycle.
- Duplicate rate and false-merge samples (audit `duplicate_decisions`).
- Stale-source rate (sources with no new records for long windows that are
  still healthy).
- Generic filtering errors (review-queue misses/false includes sampled by
  hand).
- Packet size and run duration trends.
- Change-detection correctness (sample `changes` rows against live pages).

Routine audits **propose** changes (code, routing, registry entries) as
reviewable diffs. They do not silently self-modify production behavior.

## Where things live

- `src/opportunity_discovery/` — engine (adapters, pipeline, scoring, export,
  CLI). Start with `pipeline.py` and `scoring.py`.
- `src/opportunity_discovery/web.py` — Opportunities in the app, mounted by
  student-workspace behind its request checks. `adding.py` and `single.py` add
  a posting the student found; they never change public sources or the
  collection, and never fetch sites that need a sign-in.
- Application status lives in student-workspace's shared application record.
  The board reads it and never stores it.
- `src/opportunity_discovery/availability.py` — marks overlaps with the student's
  plans and applies confirmed exclusions when a feed is read. It never affects
  screening, collection, public exports or saved board decisions.
- `config/default.toml` — engine configuration (season, fetch politeness,
  scoring bonuses, export limits).
- `config/sources.toml` — the public source registry (human-editable).
- `schemas/` — JSON Schemas for every external artifact.
- `tests/fixtures/` — synthetic fixtures for every adapter and failure mode.
- `scripts/` — the scheduled-run wrapper, Task Scheduler registration, the
  synthetic demo workspace, and the bash development helper.
- `docs/workspace-section.md` — this tool's block in a workspace's generated
  `WORKSPACE.md`.
- `docs/` — architecture, data model, adapters, policies, operations.
