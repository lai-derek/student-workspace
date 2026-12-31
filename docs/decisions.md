# Decisions

One entry per decision that shapes the product or the code: the problem, the
options considered, the choice, why, and how we'll know whether it worked.
Newest first. Entries are not edited after the fact; when a decision changes,
add a new entry that replaces it and link the two.

---

## 2026-12-28: Claude and Gemini keys, translated from one request format

**Problem.** The app worked with OpenAI only: a ChatGPT sign-in or an API key
([2026-12-06](#2026-12-06-sign-in-with-chatgpt-first)). Students who have a Claude or Gemini key should
get the same app, feature for feature.

**Options.** (1) Each service's own SDK, with a branch in every feature. (2) The OpenAI-compatible
addresses that Anthropic and Google offer. (3) Keep the Responses format inside the app and translate
at the edge.

**Choice.** (3). About fifteen features already spoke that one format through one method, so none of
them changed. Anthropic calls its compatible address a way to test models, not for production, and it
ignores strict tool schemas, which the app's tools rely on. The SDKs would add packages to the bundled Python
for what is one streamed request each. Gemini goes through `generateContent`, which Google calls legacy
but says it will keep supporting with new models; it needs no stored state on Google's side.

What a service can't do the same way is evened out in one place (`agent/translation.py`):

- Neither takes every schema. One that is refused is described in the instructions instead, the answer is
  checked against it here, and one that doesn't fit is asked for once more.
- Thinking counts toward Claude's and Gemini's output limits, so a small limit is raised to 16,000 tokens.
- Gemini signs its tool calls. When the privacy filter changed one, the signature no longer matches, and
  Google's documented stand-in goes back instead.
- Gemini doesn't read GIF, so one becomes a PNG first.

With no saved model, the app suggests Sol for OpenAI, the newest Sonnet for Claude and the newest Flash
for Gemini. Automatic evaluation uses each service's small model. It used to take ChatGPT whenever that
was connected; it now uses the connection the student chose, and never another one, because that would
send their data to a service they didn't pick.

**Consequence.** Requests to Gemini say `store: false`, since new paid projects log requests otherwise. A
free Gemini key lets Google use what is sent, so the key's field says so. Google asks apps to show its
search suggestions with an answer that searched the web; they appear under the reply in a frame that
can't run anything.

**How we'll know.** The AI test suites pass on all four connections in CI, against fake services that
refuse what the documentation says the real ones refuse. No live Claude or Gemini request has been made.

[Claude Messages API](https://platform.claude.com/docs/en/api/messages/create) ·
[Claude structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) ·
[Gemini generateContent](https://ai.google.dev/api/generate-content) ·
[Gemini API terms](https://ai.google.dev/gemini-api/terms)

---

## 2026-12-26: The AI says what a form's page is; the code checks it

**Problem.** The scout (2026-12-16) recognised Apply, Next, Submit and an application's own fields by
their usual words, and asked a model only when no word matched. Each site that worded things its own
way needed another rule: a résumé upload that only compares it with the job, a newsletter beside the
form, a closed job that shows other openings.

**Options.** (1) Keep adding rules. (2) Ask the model about every page and check its answer in code.
(3) Let the model drive the browser freely.

**Choice.** (2). With AI connected, one call per page returns what the page is, which fields aren't
the application's, and which control opens, continues or submits it. If that leads nowhere, the page
gets a few seconds to finish loading and the model a second look, with a picture. The code accepts
only what is on the page, never drops a field of the application's own form, and never presses what
the model or its name calls a submit. The network boundary and the comparison with the confirmed
package are unchanged, so a wrong answer can cost a scan, not send anything. The word rules stay for
use without AI.

**Consequence.** Two to three seconds and one model call per page of a form. The calls carry the
names of fields as well as controls; after the résumé or a placeholder is in, still no page text or
picture. The application browser knows the submit button by the name the scan read, so the student's
click on "Hand it in" counts.

**How we'll know.** Forms on sites the app has never seen are read without a change to the code.

---

## 2026-12-25: On Ashby, saving a confirmed answer comes before Submit

**Problem.** Ashby's page saves each answer and file to its server as it is given, and its Submit
sends only the form's ID. The application browser stopped those saves until the student clicked
Submit, so a form it filled looked complete and would have arrived empty.

**Options.** (1) Leave Ashby forms to the student. (2) Hold the saves and replay them when the
student clicks Submit. (3) Let the saves of a confirmed package leave as the form is filled.

**Choice.** (3), as already done for sites that save each step. The package says so beside
Confirm. Only confirmed answers, files with the confirmed SHA-256, and what the student types by
hand may leave; the final Submit stays with the student. Replaying (2) depends on more of the
site's own code and would leave the student waiting after Submit with nothing they could check.

**Consequence.** Opening the form saves the student's answers with the employer's job site before
they click Submit. Rule 6 in `AGENTS.md` names the exception.

**How we'll know.** A student sends an Ashby application the app filled, and the employer's
confirmation lists every answer.

---

## 2026-12-24: Show what needs the student, and let AI's work go on without them

**Problem.** Pages listed everything the app knew: each step, check, file and setting. Preparing
an application stopped at the first thing a person had to do, asked for details Profile already
held, and drafts that read more than six times failed.

**Options.** (1) Add settings to hide parts. (2) Fold what's finished or rarely used, and stop
only the step that needs the student.

**Choice.** (2). A page starts with what needs the student and one main button. Less common
actions sit behind "⋯" or a folded section, and names say what happens ("Confirm: this is what I
want to send"). A sign-in or human check holds up only the form. Saved details fill in whenever
they're known. The Workspace page is removed, with its parts in Settings and Profile. Reading
limits are high enough that they stop only a loop, and the last turn has to answer.

**Consequence.** Some details take one more click. A model that reads a lot costs more per draft.

**How we'll know.** The owner prepares and sends an application without asking what a control does.

---

## 2026-12-24: The Assistant is a chat that acts, through the app's own API

**Problem.** The Assistant page was a form that started runs. The chat on it could only read and
propose, with a dozen tools of its own, so most requests ended in "you can do that in the app".
The owner's idea of the app is that AI can do anything the student can, asked in plain words.

**Options.** (1) Add a tool for each thing the student can do. (2) Let the model act through the
app's own API, with limits in code. (3) Give it files and a shell.

**Choice.** (2). The API already describes every action and validates it, so new features come
with it and no second set of tools has to keep up. What the student asks for is done at once and
shown, instead of waiting for a review: asking for it was the decision. Deleting, opening an
employer's form and recording a submission wait for Confirm. Connections, keys and confirming or
sending an application are never available. Conversations are kept in the workspace, where they
were kept for the session only before, so they can be continued.

**Consequence.** The chat reads postings and web pages and can also act. An instruction hidden in
one is limited by the rules above, not by keeping the reader apart from the tools, as the other AI
tasks still do. The owner accepts what's left: more limits would cost more in usefulness than the
unlikely harm they prevent.

**How we'll know.** Everyday requests, such as changing a résumé, updating an application or
finding roles, are finished in the chat without opening another page.

---

## 2026-12-22: Weekly saved searches may run Find without the student starting it

**Problem.** The owner wants a search to keep looking every week. Until now Find, with its AI
calls and web searches, ran only when the student started it; only collection and Home's
evaluation ran on a schedule.

**Options.** (1) A reminder to run the search by hand. (2) A weekly run the student turns on per
search, fully automatic once on. (3) A schedule for every saved search.

**Choice.** (2), as the owner chose. Off by default; each search has its own web search limit
(30 calls unless changed) and counts once toward the daily AI limit. It runs from the scheduled
collection run and, while the app is open, from an hourly check; no new scheduled task is
registered. It shows only roles it hadn't found before and never saves, dismisses, applies or
sends. The discovery `AGENTS.md` (hard rule 6) now allows exactly this and nothing broader.

**How we'll know.** In the owner's Windows pass, a search turned on runs within the week, its
result lists only new roles, and turning it off stops the next run.

---

## 2026-12-22: Find reads more, talks back and learns from choices

**Problem.** Stage 1's review read at most 40 roles, so most of a large search never reached
the AI; the student couldn't ask about a result; companies with no posting were buried under
All results; skill counts used a fixed list of about 15 skills for one search; and the student's
own choices never informed the next search.

**Options.** For reading more: a larger single read (too many tokens), or two passes. For
skills: a longer fixed list, or names read by AI and checked by the app. For choices: hidden
learning, or a summary the student can see.

**Choice.** Two passes: the AI skims a row per role for up to 300 and reads the 30 it picks;
Stage 1's single pass stays as the fallback. Follow-ups answer from the results, choose again or
search more within a Find's limits, and keep earlier results. The review may name up to three
companies with no matching role as worth emailing, never as openings. Skill names come from the
AI only when the quoted words are in the posting and not negated, are merged, and count across
30 days with each role once. A summary of saves, dismissals with reasons and applications (90
days, no notes) guides the review once there are three choices, never as a filter, and the
student can correct or clear it. Each of these counts once toward the daily AI limit.

**How we'll know.** The owner repeats the five searches and compares them with Stage 1: better
matches for the stated wants, sensible follow-up answers, and no company shown as an opening.

---

## 2026-12-22: Find is led by the AI; the app keeps four rules

Replaces part of "2026-12-21: Find is one flow; the AI recommends, the app holds the facts".

**Problem.** In rehearsal, Find read requests with fixed patterns, so wants like "small hardware
teams" or "hands-on" were dropped, searches came from templates, and the validator overruled
the AI's judgment: it refused picks whose wording differed from the computed facts, kept
exploration results out of the matches, treated label words (entry level, associate) as type
conflicts, and filtered locally by keyword before the AI saw anything. The review often had too
little budget to finish with a reasoning model, and a whole-state place asked a question
instead of searching.

**Options.** (1) Add more patterns and rules. (2) Let the AI read the request, write the
searches and choose from a wider pool, and keep only rules a wrong answer would make harmful.
(3) Let the AI do everything, including what's gathered.

**Choice.** (2). One call reads the request into fields (plus "other wants") and writes up to 8
searches, each checked by the private-details filter; one call reviews up to 40 roles, with
places kept for exploration and unmatched roles and sources taking turns. The app holds four
rules: a pick was gathered in this run, appears once, isn't closed, and for an internship or
co-op request isn't clearly new-grad, senior or experienced as a match. The rules this replaces:
fact-wording checks on pay, place and status; exploration-only placement; entry-level as a type
conflict; the keyword cutoff before review (roles without a keyword match now reach the review,
up to 150); and the broad-place question. Reasoning models get a larger output budget (24,000
tokens for the review, 8,000 for reading) and 180 seconds; a retry happens only when the answer
is unreadable or no pick passes. One Find counts once toward the daily limit. Without AI the
app's patterns and templates still run, with a line saying so.

Alongside: posting dates are shown only when the posting states them or the board reports them
reliably (Ashby, SmartRecruiters), and recency joins fit in the app's own order; California
metros match only their metro, remote roles and the matching region words, never another
state; dismiss reasons are stored but don't yet change later searches.

**How we'll know.** In the owner's Windows pass, the five sample requests in the PR return
matches that reflect their stated wants, no internship match is a new-grad or senior role, and
the review finishes without hitting its budget.

## 2026-12-21: The Résumé Assistant can add library items, never new wording

**Problem.** Asked to "make room for another project", the assistant could only hide or reword
what the version already had, so it could not bring in a project from the student's library.

**Options.** (1) Let the model write new bullets for an entry it adds. (2) Add a library entry or
bullet exactly as written in the library. (3) Keep adds as suggestions the student applies.

**Choice.** (2). An `add` edit names a library entry (it comes with all its library bullets) or
one library bullet (its entry comes too when missing); the model's text is ignored. The entry
goes into a visible section of its kind, or a new section when the version has none of that
kind; a hidden section of that kind refuses the add with a reason. Adds apply at once with the
turn's Undo, which takes the items out unless the student edited them since. Pinned and
submitted versions are copied first. The model sees the library's other entries (kind, title,
subtitle, dates, tech, bullets), never an entry's private note or contribution.

**How we'll know.** In rehearsal, "make room for another project" brings in a library project
and Undo leaves the version as it was.

---

## 2026-12-21: An unchanged refresh skips work only when its inputs are byte-identical

**Problem.** A refresh of 5,000 postings with nothing changed took about 105–149 ms, against a
25 ms goal, because it parsed and validated the whole screening file every time. The 1.0
candidate left this alone rather than skip validation.

**Options.** (1) Skip validation on refresh. (2) Cache parsed state in memory. (3) Hash the exact
inputs and skip only when every one matches what the last full screening validated and wrote.

**Choice.** (3). The key covers the export manifest, its candidates file (also checked against
the manifest's hash), the board, the screening profile, `screening.json`, the screening code
and `SCREENING_VERSION`; it is kept in `screening-check.json`. Any changed byte, including a
hand edit, runs the full screening and its validation, so nothing unvalidated is trusted.

**How we'll know.** The benchmark's unchanged refresh stays under 25 ms on Windows, and the
screening tests that change one input still screen again.

---

## 2026-12-21: Keyword search adds related everyday words; no embedding model

**Problem.** Keyword search found the right file in the first five for only 4 of 24 held-out
reworded questions, and first for 1.

**Options.** (1) Ship the optional embedding search (model download, a second interpreter).
(2) A small local thesaurus of student-life words that widens the query. (3) Leave it.

**Choice.** (2), keeping the 2026-11-29 decision not to add an embedding dependency. Passages
with all of the student's own words still rank first; related words only widen the second
tier. Nothing leaves the computer and no model is called. Held-out first five went from 4 to 9
of 24; first place stayed at 1, and one superseded question lost first place. A second change,
ranking the widened tier by how many of the question's ideas a passage covers, made the
development set worse and was dropped without being run on the held-out set.

**How we'll know.** Reworded questions in rehearsal find the note in the first five; if first
place stays weak, the embedding comparison is the next step.

---

## 2026-12-21: Find is one flow; the AI recommends, the app holds the facts

**Problem.** The Windows rehearsal showed two Find surfaces that disagreed: Opportunities could
use web search but had no AI, and the Assistant's Find task had AI but no web search. A
"beginner internship I fit the profile for" request left Interests empty and returned a "GTM
Engineer, New Grad" role, because every role on a found careers page became a candidate with
no type and the company's location.

**Options.** (1) Stricter filters on what's gathered. (2) Let the AI decide everything. (3) Give
every candidate facts the app computes from the role's own title, posting and stated place
(type, field, metro area, pay, opening, supporting experience), let one AI review make the
recommendation, and enforce only a few hard rules with a validator.

**Choice.** (3). Facts are inputs, never filters; everything found stays under All results.
The validator keeps closed listings out, keeps another role type out of the matches (it may
appear under "also worth a look", labeled), keeps exploration results out of the matches,
limits `uses` to the role's experience, and refuses pay, place and status that differ from the
facts. One retry, then only offending picks are dropped. Without AI, matches are the results
whose facts agree with every part of the request; a term the posting doesn't state is allowed,
a type or place it doesn't state is not. Candidate gathering is one function (`gather`), so the
1.1 search loop replaces only that step.

**How we'll know.** No new-grad or senior role appears among internship matches in the
owner's Windows pass, and the regression test with a synthetic careers page stays green.

## 2026-12-21: Find shares Home's AI setting and daily limit

**Problem.** Find's review needs a budget, and two separate limits would mean different
things on different screens.

**Choice.** Find reuses the evaluation provider, model choice, privacy filter, fingerprints,
the Workspace → Settings switch and daily cap. One Find review counts as one call toward the
cap. When the cap is used up, Find falls back to the no-AI result with a visible warning that
AI isn't available right now, so the review and "also worth a look" won't work (the owner's
choice). Find's per-role assessments are kept beside Home's ledger and read by Home, so both
show the same assessment for the same posting and profile.

## 2026-12-21: The web search key lives in Settings; no per-run preflight

**Problem.** The only way to set the Exa key was an environment variable and a restart, and
every Find with web search showed its exact queries and limits for approval first.

**Choice.** Settings → Web search stores the key with the AI connection's DPAPI storage, outside
the workspace, and explains once what web search sends and its limits. `EXA_API_KEY` still
overrides it. Find then sends with no approval step; the outbound privacy check on every
request, the budget and Cancel stay, and the progress line shows each query as it's sent.

## 2026-12-21: The Résumé Assistant applies edits at once, with Undo

**Problem.** Propose-then-accept made a conversation about a résumé slow, one suggestion at a
time.

**Choice.** Each turn's edits apply to a working version immediately after passing the same
checks a reviewed suggestion passes; refused edits are listed with the reason. Undo reverses a
turn or the whole conversation. Pinned versions and versions linked to recorded submissions are
copied first, and locked wording, the base résumé and the library are never changed.

## 2026-12-21: Check results for the 1.0.0 rehearsal fixes are recorded in VALIDATION.md

**Problem.** AGENTS.md says check results go in the maintainer's private notes, not the
repository. The owner asked for this work's results in each affected package's VALIDATION.md.

**Choice.** The owner's instruction applies to this work: `VALIDATION.md` in the core, Opportunity
Discovery, the frontend and the desktop shell record the commands run and their results, and
say plainly that Linux results don't verify Windows behavior. AGENTS.md is unchanged.

---

## 2026-12-20: Project ideas only when asked; skills are counted, not suggested

**Problem.** Every search result asked "Could I build that skill into a project?" and the
Find task offered a project for every gap. That nudged students toward projects they
hadn't chosen and mixed planning into finding.

**Options.** (1) Keep the prompt on each result. (2) Remove project ideas entirely.
(3) Count recurring skills locally, let the student track the ones they choose, and keep
the idea generator behind an explicit Assistant request.

**Choice.** (3). Counts come with their denominator and exclusions, never claim to
describe the market, and use no AI. A tracked skill never counts as experience or changes
ranking. Earlier saved ideas stay visible.

**How we'll know.** Students track skills and open their source roles; no idea is created
without a request.

## 2026-12-20: Public GitHub documentation as approved evidence, not as proof of authorship

**Problem.** Students' best evidence is often in their project READMEs and benchmarks,
but a repository can't show who did the work, and a timing for one component is easy to
overstate in a résumé.

**Options.** (1) Clone and analyze repositories. (2) Sign in to GitHub and read commits.
(3) Read a few public Markdown files the student chooses, pinned to a commit, and require
the student's approval of each claim.

**Choice.** (3). No sign-in, cloning or code execution; fixed GitHub endpoints only;
deterministic extraction that marks results as measured, simulated, targeted or
experimental and keeps caveats. Tailoring sees only approved claims, without links.
Rejected: AI extraction by default (it can blur a target into a result) and inferring
credit from commits.

**How we'll know.** Tailored bullets that use project evidence keep their caveats, and
changed documents are caught by refresh before a claim is reused.

## 2026-12-20: Cross-employer answer reuse deferred

**Problem.** Students answer similar questions for different employers. Offering an
earlier answer could carry one employer's specifics, private details or an attestation
into another application.

**Choice.** Not in 1.0. Application fields aren't classified reliably enough to separate
a general answer from an employer-specific one. Common facts (name, city, links) are
still reused as before, and nothing else moves between applications.

## 2026-12-17: The app replays the scout's route and stops before Submit

**Problem.** The scout maps forms that take an Apply click or several steps,
but the app could only fill a form that was one page at the saved link. The
student had to copy every answer into the rest by hand.

**Options.** (1) Keep the copy sheet for those forms. (2) Let an AI agent drive
the browser with the student's answers. (3) Replay the saved route with fixed
code, comparing each step with the confirmed package.

**Choice.** Replay (3). The route is part of the package the student confirms.
The app presses a control only when exactly one matches the map, fills only
confirmed answers and files, compares the step, and then goes on. It stops at
the first difference. The final Submit click stays the student's; only hosted
Greenhouse forms are submitted from the app.

Some sites save each step when Next is clicked, which sends answers before the
student submits. The app goes on there only if the confirmed package said so,
and releases one request per Next: to the form's own origin, holding only
confirmed values and the site's own unchanged hidden values. Otherwise the
student takes over.

**Why.** Fixed code can be checked against the package at every step; a model
choosing clicks with private answers on the page can't be. Stopping costs the
student a few clicks, while sending something unconfirmed can't be undone.

**Costs.** Sites that add values of their own to a save will often hand over.
A CAPTCHA that needs the network after filling can't be completed in this
browser. A site that hides answers in an ordinary-looking address is not caught.

**How we'll know.** Real applications reach the last step without a hand-over
the student finds needless, and no site receives a value that wasn't confirmed.

## 2026-12-16: A scout maps the real application form, behind a network boundary

**Problem.** Preparation read the fields of the one page a role's saved link
loads. Most links are listings: the form is behind an Apply control, in a new
tab, a panel, an iframe on another site, or several steps, so the scan failed
and preparation drafted without knowing what the form asks.

**Options.** (1) Ask the student to paste the form's own link. (2) Click
through the form with the student's real answers, which sends data to a site
before the student confirms anything. (3) A scout that browses from the link to
the form and maps every step, without answering or submitting.

**Choice.** The scout (3). It opens the link in the app's own browser, scrolls
the page, reads and saves the listing's details where the record has none of the
student's own, finds the Apply control (accessibility-tree rules first, then a
model's reading of the control names and last a picture), follows it wherever the
form appears, prefers "apply manually" to "apply with LinkedIn", turns away
non-essential cookies, and maps each step: fields, choices, required marks,
limits, uploads, consent boxes, the control used to reach the step and the
control that would submit. To move to the next step it types obviously fake,
well-formed placeholder values and presses Next. The map is saved with the
application (`form_map`), and preparation drafts from it. It sees only the
listing and the student's public material: the starting résumé PDF and the
LinkedIn, GitHub and portfolio links in their profile. Model calls carry control
names and page text only, never values, and none after anything is typed or the
résumé is uploaded. At most 40 model calls per run; then it pauses and asks to
continue. A sign-in, account, CAPTCHA or code pauses preparation with the browser
left open ("Needs you to sign in"); Continue resumes where the scout stopped. It
never types a password.

The network boundary on the scout's browser (`ScoutGate`) stops every request
that could write to a site: any non-GET, and any GET that carries a placeholder
in its address. The one exception is an upload of the starting résumé PDF, exact
bytes, with no placeholder in the request, which the student allows (and some
sites need to autofill). The scout never clicks a control that submits, sends or
finishes. If advancing needs a blocked request, it stops there and records
`saves_each_step`; the rest of that form is read after the student confirms the
package. Placeholders are never read back into the map. Fields a site filled in
from the résumé are recorded by label only.

**Reason.** The student confirms a package that matches what the form asks, and
nothing is sent before they do. Hard rule 6 is reworded to describe exactly what
the scout may upload and why placeholders can't leave the browser.

**Costs.** The scout uses the app's browser profile, so it opens a window while it
works and shares sign-ins with the application browser. Forms behind a sign-in the
student doesn't make, and sites that save each step, are mapped only as far as
they go. The app can't yet fill a form that took clicks or several steps to reach;
the package says so (multi-step filling comes later).

**How we'll know.** Listings with Apply in the same tab, a new tab, a panel and a
cross-origin iframe, a cookie banner, a LinkedIn choice, a three-step wizard, an
Ashby-style two-tab page with résumé autofill, a sign-in wall and the call limit
all end at a saved map or a pause the student can continue. No request that writes
to a test site arrives, other than the résumé upload. Single-page forms, including
Greenhouse's, give the same fields as before.

---

## 2026-12-16: Courses leaves the public app

**Problem.** Courses adds a separate advising workflow to an app focused on
finding opportunities and preparing applications.

**Choice.** Remove Courses and its package from the public app. Education,
GPA and coursework remain available in the profile and résumé. Keep the
academic code privately. As
[the December 10 decision](#2026-12-10-a-version-that-drops-a-package-unregisters-it-first)
requires, a core data migration unregisters Courses from each workspace after
the usual backup. It also removes the generated Courses block from
`WORKSPACE.md` and the Courses skill pointers that still match what the app
generated. Personal text, pointers the student edited and every Courses record
stay where they are, as the student's own files. Unexpected missing packages
still prompt the student to repair the app.

**Reason.** Agents in an older workspace would otherwise keep following
instructions for a command the app no longer has. Going through the migration
step gives the change a backup and a rollback, like any other data change.

**Costs.** Every workspace from an earlier version gets one migration, and its
backup, on first launch. An app older than 0.9.3 no longer opens a migrated
workspace.

**How we'll know.** The bundle contains only the core and Opportunity
Discovery. A 0.9.2 workspace that used Courses opens after one migration, passes
its check with its Courses records in place, and no longer mentions Courses in
its generated instructions. Later launches change nothing.

---

## 2026-12-16: The assistant edits one selected bullet in place

**Problem.** Improving one résumé bullet meant saving a section request,
handing `HANDOFF.md` to an outside agent, refreshing, and reviewing variants.
The wording rarely used the project's own files, and nothing showed which
passage supported it.

**Choice.** Replaces the "Ask the AI" part of
[Editing in the studio is direct, not by AI](#2026-11-20-editing-in-the-studio-is-direct-not-by-ai).
In Studio the student selects one bullet and asks the built-in assistant
(Improve wording, Shorten, Check against role, or their own request). The
assistant changes only that bullet and saves the result as a new working
revision of it, with Compare and Undo. It cites a passage (with its page,
slide or section) from the saved files linked to that bullet's project. A
project's files are linked as evidence notes on its entry, so removing a link
never touches the file. A response that arrives after the bullet changed is
kept as a variant, and Undo works only while the bullet still shows that edit.
Section requests for outside agents stay available from the command line, and
earlier requests stay readable.

**How we'll know.** A manual edit to one bullet survives an assistant edit and
its Undo on another, and every applied edit shows the source it used or says
none was cited.

---

## 2026-12-15: Starting an application starts its preparation

**Problem.** Requiring the student to start each AI run means a new application
needs separate scan, tailor and draft commands before anything useful exists.

**Choice.** Replaces part of
[AI is optional and runs inside the app](#2026-12-06-ai-is-optional-and-runs-inside-the-app):
starting an application with AI connected prepares it in the background, from
the posting to an editable package. Preparation stops at review. Confirming the
package and submitting stay separate student actions, and automatic preparation
can be turned off in Workspace settings. Everything still works without AI.

**How we'll know.** One Start application produces a saved, editable review
while the student keeps working, and opening an application never starts work.

## 2026-12-10: A version that drops a package unregisters it first

**Problem.** A workspace lists the tools registered in it. If the app opens a
workspace that lists a package the app doesn't have, it can't tell a damaged
install from a package a newer version removed. Treating it as newer data
pointed the student at the wrong fix and offered to restore a backup.

**Options.**
- Treat a missing package as newer data (as before).
- Skip it and open the workspace without it.
- Treat it as a damaged install, and make any version that drops a package
  unregister it in its own migration.

**Choice.** The third. A registered package the app lacks stops the launch with
"missing the … package; run Setup again to repair the app". No backup is
offered. A version that removes a package adds a core data migration that
unregisters it from each workspace and leaves the package's files in the
workspace as the student's own.

**Reason.**
- Only Setup repairs a damaged install, and restoring a backup can't.
- Skipping a package silently would hide its records from the app.
- Unregistering in a migration gets a backup first, like every other data
  change.

**Costs.** A version that drops a package needs a migration to unregister it.

**How we'll know.** A workspace that lists a package the app lacks gets the
repair message, never the newer-version message.

---

## 2026-12-08: The desktop app uses Tauri 2 and bundles Python

**Problem.** Every workspace held its own copy of the program, and installing
needed a separately installed Python.

**Options.**
- Electron.
- Tauri 2.
- pywebview.
- Bundling Python with python-build-standalone, the embeddable package, or
  PyInstaller.

**Choice.**
- A Tauri 2 shell with WebView2, and python-build-standalone with locked
  dependencies.
- Installed per user in `%LOCALAPPDATA%\Student Workspace\App` by default.
- Updates are signature-checked and installed when the student clicks.
- The workspace keeps only personal files.
- Data changes between versions go through one migration step with a backup.
  Versions before 0.6.0 aren't supported.

**Reason.**
- The Electron runtime alone measured 320–353 MB installed, against ≈280 MB
  for the Python payload.
- Microsoft keeps WebView2 current.
- Tauri's memory advantage is largest on macOS, which is planned for 1.0.0.
- python-build-standalone is a normal, relocatable Python, so entry points and
  the CLI work unchanged.

**Costs.**
- A small amount of Rust and the MSVC toolchain.
- An updater signing key that must not be lost.
- A custom copy of Tauri's NSIS template to maintain.
- WebKit testing on macOS.

**How we'll know.**
- A fresh install and an update between two 0.6 builds with a data migration
  pass on native Windows.
- A forced migration failure restores the workspace.
- Size and idle memory are recorded.

---

## 2026-12-08: The desktop app moves ahead of Interview Prep

**Problem.** Students outside the project can't easily install the app, so
Interview Prep isn't worth sharing until there is one installer.

**Choice.** The desktop app and `Setup.exe` become 0.6.0 and Interview Prep
moves to 0.7.0. macOS is planned for 1.0.0. This replaces the order in
[AI moves ahead of Interview Prep](#2026-12-06-ai-moves-ahead-of-interview-prep).

**How we'll know.** Someone other than the owner installs 0.6.0 with
`Setup.exe` alone.

---

## 2026-12-06: AI is optional and runs inside the app

**Problem.** The handoff workflow makes students switch apps and move the
same material between them. Each module needs the same way to offer help and
show proposed changes.

**Choice.** Keep all deterministic features available without AI. A student
connects a provider and starts each run. The core discovers tools declared by
registered modules and keeps the proposals for run review and undo. A student
can opt into automatic low-stakes changes. After reading untrusted content,
the assistant can automatically save only labeled posting fields, notes and
drafts. Consequential changes require review.

**How we'll know.** A disconnected app stays offline. A broken module
declaration leaves the other modules available. Run review lists every proposal
and undo leaves subsequent student edits alone.

---

## 2026-12-06: Application submission requires a confirmed package

**Problem.** A posting or form can change after a student reviews their
answers. Submitting the resulting form could send something the student did
not authorize.

**Choice.** In stage 3, bind confirmation to the package hash, destination,
answers, exact files and attestations. The app compares the filled form to
that package before allowing Submit on a checked system. The student clicks on
other systems. A manual submission stays available through a copy sheet.
Foundation and Drafting have no agent submission tool.

**How we'll know.** Changing the package or introducing a form discrepancy
blocks Submit. The recorded submission agrees with the confirmed package and
the form values the app read.

---

## 2026-12-06: Data the workspace never holds

**Problem.** Some application questions ask for information that does not
belong in a student workspace, its backups, or a model request.

**Choice.** Do not collect identity numbers and documents, payment details,
credentials, tax documents, health and disability data, criminal-history
details, or background-check consents. Recognizable patterns can be flagged.
The Personal details feature will use encrypted values for authorized contact
and eligibility fields, with placeholders for model calls. A form requiring
never-held data goes to the manual copy sheet.

**How we'll know.** Fixtures cover the recognized patterns and confirm that
defined private values stay out of model requests, search and logs.

---

## 2026-12-06: Sign in with ChatGPT first

**Problem.** Many students already use ChatGPT. The app needs common tooling
and review behavior across billing options.

**Choice.** Use Sign in with ChatGPT for plan usage, with an OpenAI API key as
an alternative. Both send Responses requests with `store: false`. The app
stores authentication material with Windows DPAPI outside the workspace. The
connection screen describes which material a run may send. OpenAI documents
API data controls and the ChatGPT consumer training preference separately. Its
developer documentation does not specify whether that preference applies to
third-party Sign in with ChatGPT inference. The interface makes no training
opt-out claim based on the Responses storage setting.

[Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) ·
[Using a ChatGPT plan in other apps](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites) ·
[ChatGPT data use](https://help.openai.com/en/articles/5722486-how-your-data-is-used-to-improve-model-performance) ·
[OpenAI API data controls](https://developers.openai.com/api/docs/guides/your-data)

**How we'll know.** Sign-in survives an app restart, refreshes serialize,
sign-out revokes the session, and both billing routes use the same tasks.

---

## 2026-12-06: Adopt the Codex patch format for local proposals

**Problem.** The assistant needs to read evidence and propose targeted edits
without a shell or direct access to change student documents.

**Choice.** Follow Codex's line-oriented read and search workflow and use its
patch envelope for text additions and updates. The Python implementation and
tool instructions are original. Patch operations produce a reviewable diff.
The reviewed output is a new revision. Supported file types and workspace
paths are checked before reading or proposing. Protected records use their
own functions. [Codex patch implementation](https://github.com/openai/codex/blob/main/codex-rs/apply-patch/src/lib.rs) ·
[Codex base instructions](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/prompts/base_instructions/default.md)

**How we'll know.** A patch with an ineligible path is refused and the original
stays byte-for-byte intact after a student accepts a revision.

---

## 2026-12-06: AI moves ahead of Interview Prep

**Problem.** The later résumé walk-through stages need in-app AI feedback.

**Choice.** Build optional AI in 0.5.0, Interview Prep in 0.6.0 and plan the
desktop installer for 0.7.0. Interview practice uses the application and
submission records from 0.4.0 and the optional provider connection from
0.5.0. This replaces [The order of the next updates](#2026-12-01-the-order-of-the-next-updates).

**How we'll know.** The foundation runs in the existing local app, and its
deterministic features still work without a provider.

---


## 2026-12-01: What was sent is kept, and reviews never change originals

**Problem.** A student couldn't see later exactly which resume and answers went
to an application: exports were overwritten and resumes kept changing. Agent
wording was imported straight into the resume library, and nothing showed how a
suggestion compared with the original or what supported it.

**Options.** Record only the date; keep a reference to the resume version; copy
the files.

**Choice.** **Record submission** copies the files into the application's
`submissions/<date>-<id>/` with their SHA-256, freezes the resume PDF from the
linked version, and saves the resume's structure (sections, entries, bullets and
evidence IDs) next to it. A record is never edited; a correction is a new one.
Agent wording and document comments are reviewed one by one before anything is
saved: Studio bullets through Use, Keep or Reject, Markdown and text as a new
revision beside the request, Word and PDF as text to copy.

**Reason.** A version reference changes meaning when the version is edited, and
interview practice needs what was actually sent. Reviewing before saving keeps
the library and the student's files free of wording they didn't choose.

**Costs.** Copies use disk space. Backups copy submission files byte for byte,
including SQLite files, so their hashes stay valid. Link checks don't visit web
pages, so a dead web link isn't caught.

**How we'll know.** Editing a resume after recording a submission leaves the
submitted PDF, its structure and their hashes unchanged.

---

## 2026-12-01: One shared application record

**Problem.** The Applications page listed only resumes, so an application
without one couldn't appear and a test resume looked like an application.
Application status was stored on the opportunity board, so applications that
didn't come from the board had no status. This replaces
[Opportunities owns application status; Applications owns documents](#2026-11-20-earlier-decisions-from-the-roadmap):
both parts read and change the same record instead of one owning it.

**Options.** Keep status on the board; a table in the Studio database; one file
per application folder.

**Choice.** One folder below `applications/` is one application, marked by its
`application.json`: title, an optional link to an opportunity, the posting copy,
status with every change, deadline, next action, a link to one resume version,
and whether it is archived. Its functions are in the core
(`applications.py`), and the app, the command line and Opportunity Discovery all
use them. The board keeps only facts about the opportunity, plus Done, Waiting
and Delete, and reads application status from the record. Nothing is migrated:
pipeline values on the board are ignored.

**Reason.** Agents work in folders, and some applications have no resume or no
board item. A file in the application's own folder survives a renamed folder
(the ID is inside it) and is backed up with it.

**Costs.** The record is a file anyone can edit, so a damaged one is shown as an
error and never overwritten, and two folders with one ID are shown until the
student chooses. Reading the board now reads every `application.json`.

**How we'll know.** A status changed on the board shows on the application page,
and the reverse, with one record behind both.

---

## 2026-12-01: Resumes are independent of applications

**Problem.** Each resume belonged to one application folder: its name, where it
was exported, and where its agent requests went. One resume couldn't serve two
applications, and removing an application could take its resume with it.

**Choice.** Application Studio works like a drive. A resume has its own name and
versions and exists whether or not anything uses it. An application links to one
exact version, which later versions don't change; one version can serve several
applications, and editing it warns which ones use it. Download saves a PDF or
`.typ` wherever the student chooses, and the studio stops tracking the file.
The database change keeps existing resumes, named after their folders; no files move.

**Costs.** The studio no longer notices hand edits to a downloaded `.typ`, and
resume names must be unique.

**How we'll know.** Forgetting one of two applications that use a resume leaves
the resume and the other application intact.

---

## 2026-12-01: One requests folder

**Problem.** Agent requests lived inside an application folder, so a request
about a resume or an opportunity had to pretend to belong to an application.

**Choice.** `requests/` serves the whole workspace. Each request records what
it is for (an application, a resume version, an opportunity, or several) and
appears wherever one of them is shown. The safety checks stay: inside the
workspace, never through a symlink or junction, a valid request ID. Older request
folders stay where they are; they can still be checked, but the app doesn't list
them. Forgetting an application removes the requests only it uses and keeps
wording already saved.

**How we'll know.** A request made on the board appears on the application page,
and Interview Prep and Courses can use the same folder without new rules.

---

## 2026-12-01: One app, always installed whole

**Problem.** Students chose which tools to install, so every tool needed a
version, a compatibility range and a test for each combination, and the app had
to work around tools that might be missing. Every target student would use both.

**Choice.** Setup always installs the core, Opportunity Discovery and Academic
Planning. The tool picker is gone. The packages stay separate in the code. A part
the student didn't choose before gets its code and instructions but creates no
personal records until first use, and daily collection stays off unless the
student turns it on. This settles and replaces
[Open: one app, or separately installed tools?](#open-one-app-or-separately-installed-tools)

**Reason.** One install to test, and the parts can share records without checking
whether the other is there.

**Costs.** The 2026.11.1 updater still adds only the tools a workspace already
had, so updating that way takes two runs. `Install.cmd` does it in one.

**How we'll know.** A fresh install and an update both end with every part
registered, and an unused part has no records.

---

## 2026-12-01: Version numbers instead of dates

**Problem.** Releases were numbered by date (2026.11.1), and each package also
showed its own version.

**Options.** Keep dates; number every package the same; one app version with
internal package versions.

**Choice.** Students see one version, which is the core package's. Releases are
tagged with it. The other packages keep internal versions, so Academic Planning
doesn't go backward from 0.3.2. The release script refuses any other number.

**Costs.** 0.4.0, the first release numbered this way, sorts below 2026.11.1.
Updates compare package versions, not
release names, so nothing breaks, but a release must be marked latest by hand.
The release notes explain the change.

**How we'll know.** No student-facing page shows a package version.

---

## 2026-12-01: The order of the next updates

**Problem.** Finding an opportunity, applying, and preparing for the interview
each depend on the same records, which don't exist yet.

**Choice.** 0.2.0, 0.3.0 and 0.4.0 were built in that order as separate
commits and released together as 0.4.0, the first release numbered by the app
version. 0.2.0 makes what is built one app. 0.3.0 adds the shared application
record and moves Opportunities into the app. 0.4.0 adds the application page,
submissions and review. Interview Prep (0.5.0) follows because
it needs a stable application, a dated posting and the résumé that was sent. AI
inside the app (0.6.0) and a desktop app (0.7.0) come after and need their own
planning.

**How we'll know.** Each update works without the next one.

---

## Open: one app, or separately installed tools?

**Problem.** Students choose which tools to install. That made sense when the
tools were separate projects. Now they ship from one repository, and every
target student (a UCLA undergraduate) would use both tools.

**Options.**
1. Keep optional installs: a tool picker in setup, a version per tool with
   compatibility ranges, and every install combination to test.
2. One app: always install every package, give the app one version, and make
   features optional inside the app (daily collection, the first collection,
   academic setup). Packages stay separate in the code.

**Leaning.** Option 2, decided before the 0.2.0 release. Not yet decided.

---

## 2026-12-01: pdf.js moves to 6.2.108

**Problem.** pdf.js 5.7.284 has a high-severity advisory,
[GHSA-hq66-cqwq-w95j](https://github.com/advisories/GHSA-hq66-cqwq-w95j): a
malicious PDF can run JavaScript in the page that displays it.

**Choice.** 6.2.108, the first fixed version. This replaces the pdf.js pin in
[Front-end packages pinned to established versions](#2026-11-22-front-end-packages-pinned-to-established-versions);
the other pins stay.

**Reason.** Studio previews PDFs it compiles locally and uses the PDF.js worker
to draw them. The upgrade removes the affected dependency from the production
build and uses the loading task to release the worker. The preview also
reserves scrollbar space so the width stays stable as the page size changes.

**How we'll know.** `npm audit` doesn't list pdf.js, and the preview draws the
same pages as before.

---

## 2026-11-29: One context interface, confirmed changes, and keyword search

**Problem.** A plan made in one chat or tool did not reach the others, old
decisions stayed next to new ones, and unregistered notes were hard to find.

**Options.** Instructions only; a topic index file that repeats each decision;
tools that publish their records through one interface. For search: keyword
(SQLite FTS5), or keyword plus embeddings.

**Choice.** Tools publish records through a Python entry point, and the core asks
only registered tools. Plans and rules change through one propose, confirm and
undo path, per record. Automatic saving is off until the student opts in, and then
covers only tentative plans. Plans mark overlapping opportunities; only a confirmed
rule leaves them out. Overlaps and rules apply when a feed is read, outside the
screening profile, so a changed plan never discards saved screening. Search uses
FTS5 with no new dependency.

**Reason.** Entry points need no manifest change and no tool importing another.
Per-record changes let undo leave unrelated records alone. A locked synthetic
test met the threshold for adding related semantic results, with 17 of 24
paraphrases found within ten results against 4 for keyword search. A later
private-note pilot used different rankings and found 3 of 22 in the first five
for keyword search, 4 for the small-model blends, and 8 for the transformer
blend. The 19 found with reworded keyword queries is a best case because the
query author had seen note excerpts before writing both versions. Keep keyword
search while awaiting a blind comparison of the same designs and result budget.
See [benchmark methods and results](benchmarks.md#search-benchmark).

**Costs.** Search misses notes that use different words, so agents are told to search
with the words a note would use. How well an agent that has never seen the notes does
that is not measured. The code cannot verify that a student, not an agent, gave a
confirmation.

**How we'll know.** Collect questions before seeing the target notes and compare
keyword and semantic methods within the same result budget.

---

## 2026-11-22: Front-end packages pinned to established versions

**Problem.** The interface needs React, a router, a bundler, TypeScript and
pdf.js. In November 2026 several of these had brand-new major versions (React
19.3, react-router 8, Vite 8, TypeScript 7, pdf.js 6), some released days
earlier.

**Choice.** Exact versions from the previous major line, each released at least
two weeks earlier: React 19.2.9, react-router 7.18.5, Vite 7.3.7, TypeScript
5.9.3, pdf.js 5.7.284, Vitest 3.2.7. `package-lock.json` pins the rest. The
release build runs `npm ci`, so every release uses the same packages.

**Reason.** Known, stable APIs, and a short wait lets the community catch a
broken or compromised release before we ship it.

**How we'll know.** Upgrades happen on purpose, one major at a time, behind the
front-end tests.

---

## 2026-11-22: The Modern template uses the system's sans-serif font

**Problem.** Typst bundles serif fonts only. The Modern template needs a
sans-serif.

**Choice.** It asks for Segoe UI, then Calibri, then Arial, which Windows has;
elsewhere Typst falls back to a bundled serif. No font is downloaded or bundled
yet.

**How we'll know.** If students on other systems use Modern, bundle an
open-licensed sans-serif (for example Source Sans 3, OFL) with the package.

---

## 2026-11-21: Old repositories keep a pointer README, not archived

**Problem.** `opportunity-discovery` and `academic-planning` were separate
repositories. Their code now lives in `packages/`.

**Options.** Delete them; make them private; archive them (read-only); leave
only a pointer README.

**Choice.** Each keeps only a README pointing to its package here, plus its
license. Neither is archived. Opportunity Discovery's ruleset was disabled,
because its required checks came from the CI workflow that was removed.

**Reason.** Nothing should depend on the old code, and nobody uses the project
yet, so old deep links don't matter. A pointer still tells a visitor where the
project went.

**How we'll know.** Nothing outside this repository refers to the old code
paths.

---

## 2026-11-20: The resume studio typesets with Typst, not LaTeX

**Problem.** The studio recompiles the resume after every edit, and its
click-to-edit preview needs to know where each bullet landed on the page. The
existing template is LaTeX (Jake's Resume, compiled with Tectonic).

**Options.** Tectonic with LaTeX templates; Typst through its Python package
(`typst`).

**Measured** on one machine (Intel Core Ultra 5 335, Windows) with a synthetic
one-page resume in both systems:

| | Tectonic 0.17.0 | Typst 0.15.2 |
| --- | --- | --- |
| Recompile after one edit | 563 ms | 9.8 ms (compiler kept running) |
| First run on a new machine | 62.8 s, downloads 41.7 MB | 111 ms, no download |
| Peak memory | 192 MB | 37 MB (whole Python process) |
| Bullet positions for click-to-edit | would need extra LaTeX markers | built-in query, 0.1 ms |

Text extraction was also checked with three PDF readers. The LaTeX template's
PDF extracted "efficient" and "office" with a ligature character, so a plain
search for those words fails. Typst's PDF extracted them as plain letters.
Hostile input (Typst markup typed into a bullet) rendered as text and never
ran. Accented, Greek and Cyrillic names worked with Typst's bundled fonts;
Chinese, Japanese and Korean names and emoji need system fonts.

**Choice.** Typst. The templates (Jake-style, Classic, Modern) are written for
this project and render from the same data.

**Reason.** Edits feel instant, there's nothing extra to install, and position
queries make click-to-edit simple. Exact copies of Jake's or Harvard's
templates aren't required, only the overall look.

**Costs.** Exports are `.typ` and `.pdf`, so they can't be opened in Overleaf
(typst.app is the online editor for `.typ`). Typst is still pre-1.0, so the
`typst` package version is pinned and upgraded behind tests.

**How we'll know.** Edits show in the preview without a noticeable wait, and
exported PDFs pass the studio's parse check.

---

## 2026-11-20: The studio stores resumes in SQLite

**Problem.** A resume has entries, bullets, variants, versions, evidence links
and an order, and the interface writes many small changes.

**Options.** Files (YAML or JSON); SQLite; Postgres.

**Choice.** SQLite through Python's `sqlite3`, with numbered SQL migrations
(the pattern Opportunity Discovery already uses). Bullets live in a shared
library that each application's resume selects from and can override. Exports
(`.typ` and `.pdf`) stay files, with their hashes recorded.

**Reason.** The data is relational and written by one user and one process.
Postgres would add a server to install, start, back up and upgrade on every
laptop, and embedded Postgres packages found so far don't support Python 3.14.
The existing backup code already copies SQLite safely.

**How we'll know.** Structural edits never need a file to be hand-edited, and
backups restore studio data.

---

## 2026-11-20: Two earlier rules dropped

**Problem.** "Files are the source of truth" and "students install only
Python" were limiting the studio's design.

**Choice.** Both are dropped. A database and bundled dependencies are fine
where a feature needs them. Still in force: everything runs locally, nothing is
sent or submitted for the student, and the student's own AI agent does the AI
work.

**How we'll know.** New dependencies each come with a feature that needs them.

---

## 2026-11-20: Studio scope for resume screening (ATS)

**Problem.** Students worry about applicant tracking systems.

**What we found.** These systems mostly parse the text into fields for
recruiter search and form autofill. Automatic rejection is mostly knockout
questions (work authorization, location), and no standard "ATS score" exists.
Parsers struggle with columns, tables, text boxes and unusual headings.

**Choice.** A parse check of the compiled PDF (one page, readable text,
standard headings in order, links, nothing past the margins), plus keyword
coverage against the posting, with each term linked to evidence. No score.

**How we'll know.** Exported resumes pass the parse check, and coverage shows
gaps a student can fix honestly.

---

## 2026-11-20: Editing in the studio is direct, not by AI

**Problem.** In one AI-assisted resume session, about 15 small structural edits
each took an AI turn and a recompile, and final edits made in Overleaf left the
LaTeX source and the PDF out of sync.

**Choice.** The student edits the resume directly: click a bullet in the PDF or
the list, type, reorder, hide, pick a variant. Template settings cover spacing
and size. A rare raw override exists per bullet. "Ask the AI" works on one
section through the existing application handoff and returns variants to pick
from. There's no separate full-source editing mode; Export writes the source
and the PDF.

**How we'll know.** A tailored resume can be edited without AI turns, and
recompiling the exported Typst source reproduces the exported PDF in the benchmark.

---

## 2026-11-20: Local AI models are not used yet

**Problem.** A local model could draft bullet variants without an agent.

**Choice.** Not in Phase 1. Small local models write fluent text but are least
reliable at what the resume work needs most: keeping a claim's scope (for
example "on one recorded talk", "in simulation"). Students bring their own
agent. Local embeddings may come with the lab finder.

**How we'll know.** Revisit with a measured benchmark on real bullets before
adding a local model.

---

## 2026-11-20: One repository, separate packages

**Problem.** Releases already shipped as one tested set of three repositories,
so changes across them took three PRs and cross-repository CI pins.

**Choice.** `student-workspace` became the single repository (its name stays,
because installed copies update from its releases). The tools were imported
with their history into `packages/`. One CI workflow tests all packages, and one
release tag covers them; each package is still zipped and installed on its own.
Each package carries its own `.gitattributes`, and release archives are built
with `core.autocrlf` off, so every machine produces the same ZIPs.

**How we'll know.** A cross-cutting change is one PR with one CI run. Installs
from 2026.11.1 update cleanly (checked with a local test release).

---

## 2026-11-20: Earlier decisions, from the roadmap

- **FastAPI + React, introduced with the Application Studio.** The studio needs
  a live, editable interface; the existing pages didn't justify a rewrite on
  their own.
- **The app is organized by student task** (Home, Applications, Opportunities,
  Courses, Workspace). Students shouldn't need to know which tool does what.
- **Opportunities owns application status; Applications owns documents.** One
  source of truth for each piece of information; other sections change it only
  through the owner's API.
- **The lab finder is its own module,** linked to Opportunity Discovery through
  its export file: labs are lasting records with their own workflow.
- **Course research belongs in Academic Planning,** which already owns course
  decisions.
- **Combine repositories at the start of Phase 1** (done; see above).
- **Daily collection is off by default.** A scheduled task should be the
  student's choice.
