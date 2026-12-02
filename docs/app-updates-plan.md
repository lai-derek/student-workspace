# Student Workspace: updates plan

**Written:** 2026-12-01. **Status:** 0.2.0 through 0.4.0 are built and released together as 0.4.0; 0.5.0 onward is not built. "Why" describes the app before 0.2.0; [decisions](decisions.md) records why the main choices were made.

This plan turns Student Workspace into one app that covers finding an opportunity, preparing an application, submitting it, and preparing for the interview. 0.2.0 through 0.4.0 are planned in detail. Later updates are direction only and need their own planning session.

Everything here was agreed, except that **[Tentative]** items may be redesigned.

## Why

The goal is one end-to-end, user-friendly app. The main parts exist but don't connect:

- Opportunity Discovery is a separate local dashboard. Its handoffs don't open in Application Studio.
- The Applications page lists only résumés. An application without a résumé can't appear, and a draft or test résumé looks like an application.
- Application status is stored on the board, so applications that didn't come from the board have no status.
- Agent wording is imported into the shared library before anyone reviews it.
- Exporting a version again replaces its PDF, so the copy that was submitted can be lost.
- Nothing helps a student prepare from the exact résumé an interviewer is holding.

**Principle:** the parts work together. Shared information lives in shared records that several parts can read and change through the same functions. No part competes to own it. Résumés are independent of what they are used for: an application can use a résumé, but never contains or controls it.

## Order

| Update | What it delivers | Level of detail |
| --- | --- | --- |
| **0.2.0** | Pinned résumés, Studio, context, all tools installed together | Planned |
| **0.3.0** | Shared application record, résumé drive, one requests folder, Opportunities inside the app, adding a posting | Planned |
| **0.4.0** | Application page, submissions, wording review, document review | Planned |
| **0.5.0** | Interview Prep, starting with a résumé walk-through | Partly planned |
| **0.6.0** | Optional AI sign-in and actions | Direction only |
| **0.7.0** | Electron desktop app and `Setup.exe` | Direction only |

0.2.0, 0.3.0 and 0.4.0 are built in that order as three separate commits and released together as one public release, 0.4.0, the first numbered by the app version. 0.2.0 and 0.3.0 are never released on their own.

The maintainer reviews, commits, merges and publishes everything.

---

## 0.2.0: one set of tools

**Why:** finish what is built before adding to it.

### Changes

- **Finish** pinned starting points, Application Studio, shared context, confirmed changes, and search.
- **One app.** Setup always installs the core, Opportunity Discovery, and Academic Planning. The tool picker goes away. The packages stay separate in code.
- **No surprise records.** A tool the student didn't choose before gets its code and instructions, but creates no personal records until first use. Academic Planning's setup currently runs `init`, which creates files under `knowledge/academics/`, so this needs a change.
- **Daily collection** stays off unless the student turns it on.
- **One version.** Students see one app version, first released as `0.4.0`. Package versions stay internal so Academic Planning doesn't go backward from 0.3.2. Release tags use the app version from now on, with a note explaining the change from date-based releases.
- **Fix the first-open bug.** Opening a brand-new workspace from several threads at once can fail with "database is locked."

### Done when

On native Windows, with Python 3.14 and 3.15:

- A fresh install and first launch work.
- An upgrade from 2026.11.1 works on a **copy** of a real workspace with a large collection database. Record how long the backup takes and its size.
- A student can create, import, pin, copy, edit, and export a résumé.
- A forced upgrade failure restores the previous tools.

### Not included

Shrinking the collection database and the open Dependabot pull requests.

---

## 0.3.0: shared record and Opportunities in the app

**Why:** every later feature needs one definition of an application, and the student should not need two local apps.

### The application record

One folder is one application. It is marked by `application.json` in that folder. A file fits better than the Studio database because agents work in folders and some applications have no résumé.

| Field | Notes |
| --- | --- |
| ID | Generated. Survives a renamed folder. If two folders share an ID, show both and ask which to keep. Nothing changes until the student chooses; then the chosen folder keeps the ID, and each other folder keeps its files, gets a new ID, and is archived, which can be undone. |
| Title | Set by the student or taken from the opportunity |
| Opportunity | Optional link to a board item |
| Link | Optional |
| Posting | One dated copy. See below. |
| Status and history | Every change is kept with its date |
| Deadline | With time zone and where it came from |
| Next action | Suggested, or the student's own text and date |
| Résumé | None, or a link to a specific version in the résumé drive |
| Submissions | Added in 0.4.0 |
| Archived | Hidden, and can be undone |

The record covers only the application, its posting, status, and submissions. Shared projects and facts are designed with Interview Prep.

**Where it lives in code.** The record and its functions are in the core. The app, the command line, and every tool use the same functions. Opportunity Discovery stops storing its own pipeline state and reads this one. It keeps facts about the opportunity, plus Done, Waiting, and Delete.

### Status

| Status | Meaning |
| --- | --- |
| Not started | An opportunity with no application, or an application saved for later |
| In progress | Work has begun |
| Submitted | Sent |
| Interview | Any stage of interviewing, from first round to final round, with an optional date |
| Offered | Got the offer or acceptance. Preparation is done. What remains is to accept, decline, or negotiate. |
| Rejected | Moves to history |
| Withdrawn | Moves to history |

Offered stays in view, because something is still needed from the student, until they archive the application or withdraw.

Any status can change to any other.

### Starting an application

- **Start application** creates the folder, record, and posting copy, sets In progress, and opens the application. It does not create a résumé. If an open application exists, the button becomes **Open application**.
- **I already applied** creates the record and opens Record submission, with files optional and the date editable. Until 0.4.0 adds submissions, it sets the status and date.
- **Add existing folder** turns a folder the student already has into an application by adding `application.json`. Nothing else in it changes. Folders are never added automatically.
- **Folder names** are readable, such as `example-hardware-intern-2027`. If the name is taken, offer that folder or add a number. Older folders named by opportunity ID keep working.
- **One open application per opportunity.** After it is archived, withdrawn, or rejected, another can be started, and the old one stays in history.
- A résumé alone is not an application. Drafts and tests stay in the Résumés list.

### Opportunities in the app

- All current dashboard views and actions move into the app as plain working screens. The old dashboard is removed only after every one of them works.
- **Saved** means the Active list. Items marked `active` come before `research_needed`.
- **Tools plug in through an entry point**, as they already do for context. Each registers its API routes, and the app puts all of them behind the same security checks. A broken tool shows an error in its own section and doesn't stop the others.
- **Changes to an opportunity never change its application.** If it is marked Done, dismissed, closed, or a duplicate, the application shows a note and can be relinked.
- Board lists use both records, so a submitted item appears under Waiting without being entered twice.
- **Deadlines.** Show the verified one first, otherwise the stated one labeled unverified. The student's own deadline stays if the board changes, and the app points out the difference.
- **Forget Completely** finds the folder through the record and names what it will remove before doing so, including submissions. It never removes a résumé, whether or not another application uses it.

### Adding a posting

Everything added here is marked **added by you**, saved only to the student's private board, and still screened.

- **Name** is required.
- **Link.** Treated like any other posting. For supported job sites, fetch that posting and normalize it the same way. For other public pages, read what is available under the same robots and rate-limit rules. Login-only sites are not fetched, and the app asks for text or an image. If it matches an existing item, open that one.
- **Text or image.** The original is saved first, and the student fills in the fields. Reading them automatically arrives with AI in 0.6.0.
- Missing fields stay unknown. Public sources and the shared registry are never changed.

### Posting text

There is one copy, on the application, and any résumé checked against that application uses it. It starts from the board's excerpt, labeled as an excerpt, and the student can paste the full posting. If the board changes later, show "posting changed" and leave the copy alone. A résumé not being checked against an application can keep its own pasted text.

### The résumé drive

Application Studio works like a drive of résumés. Studio already keeps résumés in a database. Their `applications/` folder is used only as their name, the place exports are written, and the place agent requests are written. All three ties are removed.

- A résumé is an item with its own name and no folder. It exists whether or not anything uses it.
- The list has search, sorting, pins, and archive. Labels or folders can wait until a long list needs them.
- Versions work as they do now. **Used by** shows the applications that link to each one.
- **Reuse** links a specific version to an application, so later versions don't change what it points to. One version can serve several applications. Editing it warns which ones use it.
- **Copy** makes a separate résumé.
- Using, archiving, or forgetting an application never changes or deletes a résumé. Deleting a version that an application uses warns first, and the application then shows that its résumé was deleted. Submitted copies are unaffected.
- **Download** saves a PDF or `.typ` wherever the student chooses, and Studio stops tracking that file. This replaces exporting into the application folder and the checks for edited or outdated exports. The tradeoff is that Studio no longer notices hand edits to a downloaded `.typ`. Agents get a command that exports to a path they name.
- Keyword checks and agent requests use the posting from whichever application the student chooses.
- The database change keeps existing résumés, using their folder name as the starting name. No files move.

### Agent requests

- One `requests/` folder serves the whole workspace. Each request records what it is for: an application, a résumé, an opportunity, or several. It appears wherever it is relevant, and Interview Prep and Courses can use the same system.
- A request no longer has to be inside `applications/`. The safety checks stay: it is inside the workspace, isn't reached through a symlink or junction, and has a valid request ID.
- Drafts stay inside their request. The application page shows them through the link.
- Forgetting an application names and removes the requests linked to it, but keeps wording already reviewed and saved.
- Backups of workspace state use a fixed folder list that includes `applications`. Add `requests`.
- Older request folders stay where they are. The new app doesn't list them.

### Agents

Agents can change applications through commands that use the same functions as the app. They can add postings, start applications, and update the next action, but change a status or record a submission only when the student says it happened. If `application.json` is damaged, show an error on that application and never overwrite it.

### Existing data

Nothing is migrated. The app ignores old pipeline values on the board, and leaves the board file's other contents working as they do now. Applications worth keeping are ported by an agent, using the same commands as everything else.

The `pipeline` command, board page schema, screening, and review import all read or write pipeline state today and must change together.

### Done when

In a fresh workspace and an existing one, on native Windows: add a posting by link, by text, and by image. Find it on the board. Start its application. Change the status in one section and see it in the other. Use one résumé for two applications, forget one of them, and confirm the résumé and the other application are intact. Check every old dashboard view and action before removing the old dashboard.

---

## 0.4.0: applications

**Why:** put everything about one application in one place, let the student check the writing before it goes out, and keep exactly what was sent.

**Build order:** application page, then submissions, then wording review, then document review. The first two can be released on their own if the rest takes longer.

### Application page

In order: title, status, and deadline. Next action. Posting. Résumé. Drafts and agent requests. Submissions.

- **Next action** is suggested from facts, such as "Review agent wording" or "Record submission." The student can replace it with their own text and date, which stays until cleared.
- **Résumé** offers New, Copy, Reuse, or none. Each is a link to an independent résumé.
- PDF, text, and Markdown preview in the app. **Open folder** covers anything else. Editing outside Studio stays with the student's editor or agent.
- **Archive** hides an application and can be undone. The app never deletes application files outside Forget Completely.

### Submissions

- **Record submission** sets Submitted and copies the chosen files to `submissions/<date>-<id>/`: the résumé PDF, any files from the application folder or its linked requests, and pasted answers.
- Each record keeps the date, file hashes, and an optional note. It is never edited. A correction or second submission is a new record.
- The résumé PDF is frozen directly from the chosen version, so nothing needs exporting first.
- Submitted can be set without files. The page then shows "No copy saved" with an option to add one.
- **The résumé's structure is saved with the PDF:** each visible section, entry, and bullet, with the IDs of its linked evidence. A PDF alone loses this, and interview practice needs it. For a résumé made elsewhere, use the PDF's extracted text and let the student correct the line breaks.
- Changing status later never removes a submission.

### Wording review (Studio bullets)

- One screen, opened from the application page or Studio. Each row shows the original and proposed wording with changed words highlighted, its evidence, and whether choosing it pushes the résumé past one page.
- **Nothing is saved before review.** Use saves the wording and selects it for this version. Keep saves it for later. Reject adds nothing to the library. Choices are remembered, and the response file stays in the request folder.
- **Evidence.** Requests include evidence linked to entries and to bullets, with IDs. The agent may cite them for each suggestion. Citations are checked against the IDs it was given and shown as "cited by agent," and missing ones are flagged. Whether the evidence supports the claim is the student's judgment.
- If the bullet changed after the request, show the wording it was based on and the current wording, and flag the conflict.

### Document review (résumés, essays, letters, answers)

Three kinds of review on one screen:

1. **Changes** between two versions.
2. **Automatic checks:** length limits, missing answers, placeholder text, broken links, and Studio's PDF checks. No AI.
3. **Agent comments** attached to passages: unclear claims, weak evidence, generic writing, or not answering the prompt. These use the existing agent request now and in-app AI later, with the existing `review-reader-impact` skill as the starting point.

| Document | Changes | Checks | Comments | Accepting a suggestion |
| --- | --- | --- | --- | --- |
| Studio résumé | Yes | Yes | Yes | Use, Keep, or Reject |
| Markdown, text | Yes | Yes | Yes | Saves a new revision, never overwrites |
| Word, PDF | Text only | Where they apply | Yes | Gives text to copy |
| Scanned PDF | No | No | No | Marked unreadable |

A comment must quote a passage that exists. If the passage was edited since, the comment is marked outdated.

### Done when

Review agent wording. Review an essay and accept a suggestion without changing the original. Download the résumé and record a submission. Edit the résumé afterward and confirm the submitted copy and its saved structure did not change.

---

## 0.5.0: Interview Prep

A separate plan covers Interview Prep and its open questions. This section adds the résumé walk-through, which ships first. Interview Prep gets a stable application ID, a dated posting, and the saved résumé structure from the updates above.

**Why:** in some interviews the interviewer has the résumé and the student doesn't. The student must remember every section and line and be able to explain each one.

### Résumé walk-through **[Tentative]**

The stages may be redesigned. Practice uses the submitted résumé, even if the student has edited it since. Setting the status to Interview offers **Practice this résumé** at every stage until Offered.

1. **Recall.** The student names each section and entry in order without seeing the résumé. Afterward the app shows what was missed. No AI.
2. **Walk through.** The student tells the whole story in about two minutes, then gets feedback on order, gaps, and pacing from their agent.
3. **Line by line.** The agent picks any bullet and asks what they did, why, what the numbers mean, what others did, and what went wrong. It favors lines they missed or couldn't explain.

Feedback comes at the end, with no score. If the student can't truthfully explain a line, the app suggests checking that line before reusing it.

### Talking points

Each entry and bullet can have private notes, hidden during practice and shown afterward. They belong to the shared résumé item, so they carry over to other applications. They are practice notes, kept separate from evidence, and practice answers never become evidence.

---

## Later direction

Each needs its own planning session before building.

### 0.6.0: AI in the app

- The goal is to connect Claude or ChatGPT inside the app.
- Hard rule 1 (no model dependency) must change first. The proposed direction is that the core works without a model, AI is optional and off until connected, and nothing runs unless the student starts it. No telemetry stays.
- **As of 2026-12-01:** OpenAI documents [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source) for open-source and locally hosted apps, in preview. Anthropic [doesn't permit](https://code.claude.com/docs/en/legal-and-compliance) third-party apps to offer Claude.ai login or use subscription plans on users' behalf, and recommends API keys. The same page says it doesn't prevent a user from signing in to the unmodified Claude Code program. Whether an app may start the user's own copy needs confirming with Anthropic. Check both again before planning.
- First uses to consider: reading posting text and images into fields, bullet wording, document comments, and interview practice. AI proposes, and the student confirms through the same review.

### 0.7.0: desktop app

- **Direction:** Electron with React and TypeScript, running the existing Python server in the background, and one `Setup.exe` with Python included.
- No console window. Opening it again focuses the existing window. Closing it stops the server once any save in progress finishes. A failed launch shows a readable error.
- **Size:** a clean install of all current tools measures about 159 MB. Electron's Windows download alone is 158 MB, so the total is roughly 450 to 550 MB (estimate). Decide whether that is acceptable in its session.
- Hard rules 3 and 4 describe the current installer and need rewriting.

### Frontend

Screens through 0.5.0 are plain and working, using existing components. The frontend is designed later, including the tab names, the Home dashboard, and how agent steps appear. Academic Planning screens need their own planning session.

---

## Not planned here

- Submitting, sending, or uploading anything for the student.
- Fetching from sites that require a login.
- A demo or recording, for now.
- Named starting points in Explore.
- Editing essays and letters inside the app.

## Check during implementation

These are facts to verify, not product decisions:

- Board items need IDs of the form `opp_` plus 32 hex characters, normally created by the collector. Work out how an added posting gets a stable one that later matches the same posting if it is collected.
- The adapters checked read whole boards or configured sources. Find what can be reused to fetch one posting.
- Search and context should find `application.json`, but practice notes and talking points must not appear as facts.
- Backups must include submissions, and restoring must keep their hashes valid.
