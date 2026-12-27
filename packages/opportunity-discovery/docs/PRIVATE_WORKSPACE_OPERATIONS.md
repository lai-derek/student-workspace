# Review and manage your workspace

Start with [profile and board setup](AI_SETUP.md) for the two AI prompts.
Use **Opportunities** in the app for everyday actions. The commands below cover
manual imports and what an agent does.

Commands below run from PowerShell in your workspace folder:

```powershell
$workspace = (Get-Location).Path
$py = "$env:LOCALAPPDATA\Student Workspace\App\python\python.exe"
$opdisc = { & $py -m opportunity_discovery.cli @args }
$sw = { & $py -m student_workspace.cli @args }
```

`$py` is the app's own Python; if you installed the app somewhere else, use
`python\python.exe` in that folder. Backups, restore, knowledge snapshots,
applications and agent requests belong to Student Workspace; see its
[recovery](../../student-workspace/docs/recovery.md) and
[applications](../../student-workspace/docs/applications.md) guides.

## Opportunities in the app

Open **Student Workspace** from the Start menu and choose **Opportunities**.

- **For you** shows imported review decisions that still need attention, with reasons and a next action.
- **Saved** is your active list: promoted items first, then those that still need research.
- **Waiting**, **Dismissed**, and **History** show your other board items. An item whose application is submitted or at interview is under Waiting; one whose application was rejected, withdrawn or archived is in History. An offer stays in view until you decide.
- **All roles** uses personal screening across the full collection when configured, with separate research labels. It otherwise searches the public review queue. **Add to your board** keeps a lead.

For you can be empty before your first review. If All roles says its export is unavailable, run the collector and check `output/source_health.json`.

Select an item to use **Done**, **Delete**, or **Restore**. Done means no further action is needed; Delete hides an unwanted item. You can add a reason to help your agent understand your preferences. Neither action removes the public lead from the collector, and neither changes an application: the application only shows a note.

**Forget Completely** first names everything it will remove: the board record and its history, the `opportunities/` folder, every application for the opportunity (found through its `application.json`, including submissions), the requests that belong only to them, and an older application folder named by the opportunity ID. It never removes a resume. Type `FORGET` to confirm. The lead can appear again. Earlier reports, knowledge, source files, and backups remain; this is not complete erasure of every copy.

## Add a posting

**Add a posting** takes a link, pasted text or an image. Everything added is marked
added by you, is saved only to your private board, and is screened like a
collected lead. A link to a supported job site (Greenhouse, Lever, Ashby,
SmartRecruiters, Workday) is read through that site's public API, the same way
collection reads it, so a later collection of the same posting is the same item.
Other public pages are read for what they state, under the same robots.txt and
rate-limit rules. Sites that need a sign-in (LinkedIn, Handshake, Glassdoor) are
never contacted; the app asks for the text or an image instead. Text and images
are saved first, in `opportunities/drafts/`, and then you fill in the name and
whatever else you know. Anything not filled in stays unknown. Adding never changes
the public sources, the collection or the shared source registry.

```powershell
& $opdisc add $workspace --link https://example.org/careers/job
& $opdisc add $workspace --text posting.txt --name "Research assistant" --organization "Example Lab"
```

## Screening before research

Your chosen AI prepares the private profile during onboarding. It uses
[opportunity-screening-profile.schema.json](../schemas/opportunity-screening-profile.schema.json),
saves the input outside the checkout, and imports it with:

```powershell
& $opdisc profile $workspace (Join-Path $workspace "screening-profile.json")
& $opdisc screen $workspace
& $opdisc screening $workspace --limit 25
```

`profile` validates and saves `.student-workspace/screening-profile.json`.
It never changes the public collector configuration. The profile contains major
aliases, interests, graduation month, enrollment status, year in the program,
and separately recorded unit-based class standing. Missing personal facts stay
null. The experience limit is optional; do not infer a limit of zero for students.
List `interest_keywords` in the user's own priority order, copied from
`knowledge/PROFILE.md`. Within the same stage preference, review reason and
screening state, the Feed lists leads matching an earlier interest first. The
order never changes screening state and never hides a lead, and the engine has
no built-in ranking of fields; deeper fit judgment stays with the user's AI.
Read existing material and settings before asking onboarding questions. Reuse
documented answers, ask about contradictions once, and distinguish optional
qualifications from requirements. Keep actual degree names in `majors`; use
`major_match_terms` for supported aliases and broad academic families, such as
engineering or STEM where appropriate. These are screening cues, not proof that
a different specifically named discipline qualifies. Company descriptions and
words such as "majority" are not major requirements. Explicit university years
can use `year_in_program`; ambiguous standing and future/rising years stay questions.
Completing a year, semester, course or credit requirement does not mean a degree
has been awarded. Reuse documented study progress; keep that question separate
from the completed-degree inventory.

Record `completed_degrees` separately from current `degree` enrollment: null
means the inventory is unknown, while `[]` explicitly records that no degrees
have been completed. Do not infer an empty inventory from missing résumé text.
Documented inventories use `high-school`, `associate`, `bachelors`, `masters`,
or `doctorate`. `citizenships` and `institution_regions` contain documented
two-letter country/region codes, such as `US` or `UK`; absence stays unknown.
Use `source_refs` for the supporting private material. `term_time_work` is null
until availability for school-term placements is known; true/false records the
answer. Citizenship alone never establishes security-clearance eligibility.

Set `opportunity_focus` to the user's chosen emphasis. In the app it's the
Underclassmen, Upperclassmen and Grads slider on Opportunities; it orders For you
and All roles, and Find follows it when a request doesn't say otherwise:

| Setting | First emphasis | Secondary leads |
| --- | --- | --- |
| `early-opportunities` | Exploratory programs and dedicated freshman/sophomore roles | Other programs, internships, and student research |
| `standard-internships` | Internships, co-ops and entry-level full-time jobs | Dedicated early-year roles, programs, and research |
| `new-grad` | Early-career and new-graduate jobs, and internships for graduate-degree students; explicit job cues with unknown employment type remain questions | Broader jobs and programs |

Null preserves a feed without a stage preference. The AI asks the user rather
than inferring this choice from their graduation date. The stage, shared
interests, major and place together order the list, so a program in the student's
field leads and an unrelated or overseas one comes later. Only the review queue
balances categories.
In early mode, exploratory programs receive broad consideration without an
exact major/interest keyword match. Known mismatches still mean low relevance;
unknown GPA, coursework, and class-year eligibility remain questions. Stage
preference is separate from screening status and official-page verification.
Academic-year cues must describe students; first-year employee benefits,
company anniversaries, and graduate-school years do not establish an early
undergraduate opportunity. A sophomore-or-higher minimum is secondary rather
than a dedicated early-year cue. A generic public "program" label alone does
not establish an exploratory program. If an older experienced-role label
conflicts with an internship title, screening asks about role level instead
of treating that label as a proven mismatch. Other explicit mismatches remain.

For geographic preferences, the user's AI researches and translates each city
into its surrounding metropolitan region by default. Use official regional
agencies and municipal/county membership lists, rather than guessing a few nearby
cities. Cities within one region should resolve to the same membership set:
San Francisco and Fremont both mean the nine-county Bay Area unless the user
requests a narrower scope. Los Angeles should cover its metro rather than its
city limits. Summarize included counties and any material boundary ambiguity;
do not require a separate answer for every municipality.

Save the result in private `location_regions`. Each region has a human-readable `label`, `match_terms`
(city, county, and regional names), and `context_terms` (state or country names
and abbreviations). For example, Greater Boston can include Boston, Cambridge,
and Somerville with Massachusetts/MA context. Include member cities, counties,
common district names and regional aliases; up to 500 terms per region are
supported. Store official research links in `source_urls`. `scope` defaults to
`metro`; set `city` only for a requested narrow scope and restrict aliases accordingly.
`allow_city_only` defaults to true, so a recognized city matches even if a board
omits its state. Explicit conflicting state/country context still prevents that
match. Set it to false for a region with ambiguous names that need context.
This is an explicit alias set, not geocoding or a distance calculation. An
unrecognized city stays a question; the AI can research and expand the aliases.
Do not apply one user's geographic settings to other installations.

Ask about `location_policy`: `prefer-local` (the backward-compatible default)
keeps other locations as questions; `local-only` filters explicit geographic
mismatches; `local-jobs-funded-programs` filters jobs and internships while
allowing short programs elsewhere with source-backed travel coverage. Short
means at most 14 days, established by event dates or an explicit program
duration. Housing alone is not travel coverage, and an internship's relocation
benefit does not bypass the region limit. Missing or conditional funding and
unresolved duration remain questions. Explicitly unfunded programs are low
relevance under this policy. All leads remain recoverable.
Explicit longer programs also fall outside this short-visit exception, even
when travel is funded.

The current deterministic exclusion recognizes explicit US states and common
country names outside the configured contexts. A city in the same state but absent from the metro
aliases, incomplete location text, or other unresolved geography stays a
question for the optional AI pass. The AI can expand aliases when supported;
the collector does not call an AI or infer geographic boundaries.

`screen` processes every record in manifest-verified `candidates.jsonl`,
including records outside the generic queue. It saves private findings in
`.student-workspace/screening.json`: worth investigating, needs clarification, or low
relevance, with evidence reasons and unresolved questions. It preserves
unchanged findings, removed records, and custom extensions. Changed candidate
facts, changed profile settings, or a new screening rules version invalidate
the relevant saved findings. It does not change the application board.

`screening` reads a recommended review batch for your agent; it makes
no AI calls and writes nothing. Each `review_selection` explains the next action:
official research, bounded source clarification, shared profile questions,
carried findings, or deferred lower-priority work. Clear matches and promising
clarification leads compete in the same batch. Early mode broadly retains
exploratory programs and dedicated early-year roles with unresolved facts.
Other clarification leads need relevant captured signals and at most two source
questions. Unknown personal credentials stay questions; they are grouped in
`profile_questions` so the agent can ask once and reuse documented answers.
This summary identifies requirement categories; it does not assert that the
user's knowledge files lack the answers. Read those files before asking.
After saving new personal evidence, use `--review-action clarify-profile` to
read the affected deferred leads in bounded batches and perform the needed
official eligibility review. Documented answers do not automatically verify a
posting or clear its screening question. Other next-action lanes can also be
selected with `--review-action`.
Academic-standing ambiguity still warrants checking the source's definition.
An unchanged semantic pass proceeds to official research rather than repeating
captured-text triage. An unchanged unresolved official check stays pending until
meaningful changes, a newly approaching deadline, or staleness warrants a recheck.
A fresh official check within the deadline window carries forward.

The default batch omits unchanged official checks, explicit mismatches, user-held
leads, opportunities outside the chosen stage, and weaker clarification backlog.
Source titles targeting experienced/program staff or graduate-only candidates
are deferred when they conflict with the profile. Inclusive BS/MS/PhD openings
remain candidates. These are recoverable review deferrals, not new eligibility
failures. All roles keeps its broader feed. Use
`--include-deferred` to read that feed from the CLI, or
`--state all --uncapped` to recover every collected lead. Selection changes
research order, not eligibility or stored screening status. Coverage reports
selected work separately from the full awaiting-investigation backlog; selected
counts precede employer caps. A deferred record is not a completed review.

Each private item includes `ai_evidence_packet`: quoted structured source
constraints, the bounded requirements text, unresolved questions, and documented
profile facts. It is input for the user's chosen AI, with no embedded model call.
Required and preferred constraints remain distinct. Disjoint graduation windows
are alternatives, degree enrollment and completion are separate, and stated
undergraduate exceptions remain questions instead of graduate-only exclusions.
Older records without structured facts use their captured language until a
successful collector refresh supplies the new facts.
Negated requirements stay optional, and explicit requirements for both degrees
stay separate from alternative degree options. Conflicting source contexts and
extraction limits remain visible questions. Partial or conditional travel funding
does not establish covered travel.

For smaller AI inputs, use `screening --compact`. This shares the
documented profile once per batch, preserves candidate hashes and source quotes,
and removes exact repeated constraint lines from the accompanying requirements
text. The default full view remains available. Compact output is read-only and
does not change the screening/review import contracts.

To check missed leads as well as selected ones, read an audit batch:

```powershell
& $opdisc screening $workspace --audit-sample --limit 30
```

This bypasses display caps and interleaves reproducible samples from selected,
deferred, and low-relevance records, labeled in `audit_group`. Compare each
sample's reason with its official requirements. This is a stratified diagnostic
sample, not a population error-rate estimate; do not extrapolate its proportions
to the entire collection. Use `--offset` to continue the same generation.

Use `--state needs-clarification`, `--lane research`,
`--search TEXT`, `--offset N`, or `--uncapped` as needed. The employer cap defaults
to three matching records across the displayed results; it never deletes a lead.
Preferred exploratory and early-year programs in early mode are exempt and do
not consume ordinary-role slots, so distinct programs from one employer remain
visible. Ordinary internships and jobs still use the cap.
The cap and research staleness window are configurable in the private profile.
All roles previews unsaved/outdated screening with an explicit label; a dashboard
read does not silently persist screening.
Suggested results also respect existing dismissed, completed, and waiting board
decisions. Use `--state all --uncapped` to recover every matching collected lead.

For semantic interpretation of a small batch, the AI may prepare a
[opportunity-screening-response.schema.json](../schemas/opportunity-screening-response.schema.json)
response and run:

```powershell
& $opdisc apply-screening $workspace (Join-Path $workspace "screening-response.json")
```

The response must match the current export generation, normalized profile hash,
and each candidate's facts hash from `screening`. It quotes captured
candidate fields, applies at most 100 decisions, preserves unresolved personal
GPA/coursework/authorization/experience/class-standing, completed-degree,
term-time availability, and clearance questions, and cannot
promote an explicit deterministic mismatch. This is screening, not official
research: it neither creates a board record nor marks a page as checked.
Each decision permits up to 128 bounded questions so source clauses can be
carried forward without dropping unanswered personal requirements.
Keep these passes small; normalizing shared preferences once is usually more
useful than asking an AI to read every lead.

Official-page findings still use `apply-review` below. Coverage counts
saved current screening, plausible screened leads, reported official checks,
and actionable leads awaiting investigation. A checked page can still require
investigation after a material source change, an approaching deadline (21 days),
an unresolved finding, or the configured staleness interval. Mere collection
timestamps do not invalidate a check. Imported findings and user decisions are
preserved until an explicit subsequent review or action changes them.
Unreviewed leads first seen or materially changed within seven days take
precedence over an unchanged backlog within each category. An approaching
deadline uses a 21-day window; neither window establishes official availability.

## Import an agent's review

The [board setup prompt](AI_SETUP.md#2-get-your-first-recommendations) asks your AI to
review and import its findings. For a manual import of a saved `review.json`,
run:

```powershell
& $opdisc apply-review $workspace (Join-Path $workspace "review.json")
```

A successful import makes the decisions available in the app. If the command rejects a response, correct the reported problem before retrying. If collection has generated new exports, ask the agent to refresh its response against them.

The 40-lead packet is a starting sample, not a complete review. Prefer a bounded
personal screening batch for later research. Public queues and new/changed-lead
packets remain available. Imported decisions record successful findings, not
everything an agent has read; unsaved reading does not count as checked coverage.

## Prepare an application

Select an opportunity and choose **Start application**. It creates a readable
folder such as `applications/example-hardware-intern-2027/` with its
`application.json`, copies the posting, sets the status to In progress, and opens
the application. **I already applied** records it as submitted on the date you
give. Each opportunity has at most one open application.

**Application preparation** on the board, or the application page, creates an
agent request in `requests/` for your agent. Open its `HANDOFF.md` with your
agent. The agent saves drafts in its `drafts/` and later versions in
`revisions/`. Review the result yourself before applying. Creating a request does
not invoke an agent or submit anything.

For CLI requests, use `opdisc request --help`; to check a finished request, run
`student-workspace apply check`. Reference files must exist under the workspace's
`sources/` or `knowledge/` folders.

## Try the fictional demo

Create a new temporary workspace:

```powershell
$demo = Join-Path $env:TEMP ("Opportunity-Demo-" + [guid]::NewGuid().ToString("N"))
& $py -B "$env:LOCALAPPDATA\Student Workspace\App\packages\opportunity-discovery\scripts\demo_workspace.py" $demo
& $sw serve $demo
```

The demo contains fictional leads, a profile, and an agent request with a fake
draft. It refuses an existing destination.

## CLI and file-format reference

Use `& $opdisc COMMAND --help` for arguments to a specific command. The [integration contract](INTEGRATION_CONTRACT.md) describes the review rules and formats.

- [Review responses](../schemas/opportunity-review.schema.json) must match the selected export generation. Older reviews cannot replace newer ones. Repeating the same accepted response is safe. Promotion requires the official evidence and eligibility checks described in the contract.
- [Feedback responses](../schemas/opportunity-feedback.schema.json) require a reason for Done/Delete and a `preference_signals` list, which can be empty. Older feedback cannot replace a later Done/Delete/restore action. Feedback learns named soft preferences, not collector configuration or hard filters.
- `board` and `history` provide filtered, paginated JSON for integrations. Per-opportunity history is incomplete for records created before board-action logging was added.
- `wait` and `resume` change waiting. Application status lives in the application's own `application.json`; `pipeline` sets it for the opportunity's application through the same functions as the app, and only with `--student-said`, the student's words that it happened. Pipeline values that older versions saved on the board are ignored.
- `purge` names everything Forget Completely would remove and removes it only with `--confirm FORGET`.
- Application results can use the [application response schema](https://github.com/lai-derek/student-workspace/blob/main/packages/student-workspace/schemas/application-response.schema.json). The profile and catalog are included as request references when present.
- `.student-workspace/checkpoint.json` records operation progress and recovery instructions. Files are replaced individually, not as one transaction; do not run concurrent workspace mutations.
