# Student Workspace: updates plan

**Written:** 2026-12-01. **Status:** 0.2.0 through 0.4.0 are built and released together as 0.4.0; 0.5.0 is released; 0.5.1 is planned. "Why" describes the app before 0.2.0; [decisions](decisions.md) records why the main choices were made.

This plan turns Student Workspace into one app that covers finding an opportunity, preparing an application, submitting it, and preparing for the interview. The plan records what shipped through 0.4.0 and the staged work for later releases.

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

| Update | What it delivers | Status |
| --- | --- | --- |
| **0.2.0** | Pinned résumés, Studio, context, all tools installed together | Released in 0.4.0 |
| **0.3.0** | Shared application record, résumé drive, one requests folder, Opportunities inside the app, adding a posting | Released in 0.4.0 |
| **0.4.0** | Application page, submissions, wording review, document review | Released 2026-12-02 |
| **0.5.0** | AI in the app: Sign in with ChatGPT, one assistant across modules, the full application workflow through submission | Released 2026-12-07 |
| **0.5.1** | Opportunity Discovery's AI in the app: profile, collection, screening, official-page checks and recommendations | Planned 2026-12-07 |
| **0.6.0** | Interview Prep, starting with a résumé walk-through, using the in-app AI | Partly planned |
| **0.7.0** | Desktop app and `Setup.exe` | Direction only |

**Why this order (2026-12-05):** Interview Prep's walk-through stages 2 and 3 use the in-app AI, so it follows 0.5.0. The desktop app doesn't come first, because no one else needs to install the app before AI ships and the spike showed nothing in 0.5.0 needs a desktop shell. 0.6.0 and 0.7.0 can still swap.

0.2.0, 0.3.0 and 0.4.0 were built in that order as three separate commits and released together as one public release, 0.4.0, the first numbered by the app version. 0.2.0 and 0.3.0 were never released on their own.

The skill-only prototype of the résumé walk-through doesn't depend on any update, because it can read any résumé file. It can be used for next quarter's interviews before 0.6.0 is built.

The maintainer reviews and publishes releases.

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
- Setup checks the workspace before and after updating. Existing check errors are reported and an error introduced by the update restores the previous tools.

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

## 0.5.0: AI in the app

**Status:** The foundation is the first implementation stage. Drafting and automated form filling are later stages.

### Build stages

Three commits, each with its own "Done when," in one PR or several:

1. **Foundation.**
   - Rules 1 and 7 rewritten, and the never-held rule added.
   - Sign in with ChatGPT, plus an OpenAI API key.
   - The `student_workspace.agent` entry point and tiers on `changes.py`.
   - Run review and undo.
   - Reading a posting into fields and warnings.
   - Bullet wording and document comments through their existing review screens.
2. **Drafting.**
   - Personal details and placeholders.
   - The résumé step.
   - Scanning a form into the app's local copy and drafting answers.
   - Confirming the package, with each answer editable on the confirmation screen.
   - Editing plain text and Markdown documents (cover letters, essays, drafts) in the app. Each save is a new revision, a PDF is rendered when a form needs a file, and Word files still open outside.
   - The copy sheet, from which the student submits manually.

   This covers every site.
3. **Automated filling and Submit.** Filling, the scan after filling, the comparison, and Submit on checked systems. Greenhouse comes first. The owner treats its terms as resolved (decided 2026-12-05). The one-field helper is tested on real pages first.

#### Done when: every stage

- All existing checks pass on Python 3.14 and 3.15: pytest, Ruff, mypy, and the frontend typecheck, tests and build. Results go in each package's `VALIDATION.md`.
- A fresh install works, and so does an upgrade from the previous stage on a copy of a real workspace.
- Test fixtures are synthetic.
- The shipped code has no auto-confirm or test-mode setting. In tests, confirmations go through the same routes and `security.py` checks as the screens.

Test levels as in *Testing* below: automated (a fake endpoint, in CI), live (the owner's ChatGPT account against the mock site), and real.

#### Done when: stage 1, foundation

**Without AI**
- With AI never connected, the app works as 0.4.0 does.
- No request reaches OpenAI. A test fails if anything tries.

**Sign-in**
- Sign in with ChatGPT. After a restart the student is still signed in.
- Tokens are DPAPI-encrypted in `%LOCALAPPDATA%`. A test confirms nothing about the token is in the workspace or a backup.
- A forced refresh rotates the refresh token. Two requests at once trigger only one refresh.
- Signing out revokes the token and deletes it.
- Hitting the usage limit shows a readable message.
- An OpenAI API key works for the same tasks.
- Connecting shows what a run sends to OpenAI.

**Modules and tiers**
- Core, Opportunity Discovery and Academic Planning declare their tools through `student_workspace.agent`.
- A synthetic test module gets AI by declaring tools, with no other integration code.
- A module whose declaration is broken shows an error, and the others keep working.
- Each tier has a test:
  - low-stakes changes apply only after opt-in;
  - consequential changes land on their review screen;
  - the student-only actions have no tool at all: Forget Completely, deleting a résumé version, `submissions/`, settings, updates. The test lists every tool to check this.
- File edits use Codex's patch format and become proposed revisions. Nothing is written directly.

**Untrusted content**
- After a run reads a posting, only inert, labeled content saves without asking.
- The agent has no tool that sends data out.
- A link the agent proposes is fetched only after confirmation, with the full URL shown.

**Run review and undo**
- A run with at least 10 proposals shows all of them on the run review screen.
- Undoing the run restores every file byte for byte, checked by hash.
- Anything the student changed since is left alone, and undo lists it.

**Reading a posting**
- Pasted text, an image, or a link is read into fields marked "read by AI."
- Hidden text planted in a fixture is flagged and not followed, both automated and live.
- Rule-based warnings fire on fixtures: an application fee, moving to Telegram, an SSN request, a domain that doesn't match the employer.
- The model can't clear a rule-based warning.

**First uses**
- Bullet wording and document comments run in the app and land on the existing review screens. Nothing is saved before review.

**Docs**
- `AGENTS.md` has rules 1 and 7 rewritten, the never-held rule added, and rule 5's conventions updated.
- `decisions.md` has the new entries.

#### Done when: stage 2, drafting

**Personal details**
- Values are saved DPAPI-encrypted in the workspace, each with its own "may be included" switch.
- A test captures every request to the fake endpoint, plus the search index, context output, tool outputs and logs. None of them contains a value.
- Opening the file as another Windows user shows a readable message asking the student to re-enter the values. It doesn't crash.
- There's no field for never-held data.
- Importing a fixture flags SSN, card number and routing number patterns.

**Résumé loop,** on a synthetic student and posting
- It produces a one-page PDF that passes the existing PDF checks.
- The fonts are the ones requested and are embedded.
- Links load. The test uses a local server.
- Every cited evidence ID exists.
- The readers are separate calls with no tools and no workspace data, checked from the request payloads.
- A scripted finding that repeats on the same passage stops the loop. The loop never runs more than three reader rounds.
- A fix with no evidence becomes a question for the student, not an invented claim.
- Nothing is saved before the student's review.

**Scanning a form,** on mock forms that include standard controls, a custom widget, hidden and off-screen fields, an iframe and a file upload
- The local copy lists every field correctly.
- The labeling call has no tools and no personal data.
- A never-held field switches the application to the copy sheet.
- A fee or an odd destination is flagged.

**Drafting and the package**
- The agent drafts from workspace data and never receives the page. This is checked from the payloads.
- Semi-sensitive values stay placeholders.
- Voluntary demographic questions are left unanswered.
- The confirmation screen shows every answer, the files with their hashes, the destination, and every attestation word for word.
- Changing anything after confirming invalidates the package.
- Each answer can be edited on the confirmation screen, with the form's length limit shown. The confirmed hash covers the final text.
- A cover letter drafted by the agent can be edited in the app. Each save is a new revision, the original is unchanged, and the PDF rendered for the form matches the last saved revision.

**Manual submission**
- The copy sheet is produced. Recording the submission marks it "submitted manually."
- The record stores placeholders, with the real values in an encrypted file beside it.
- Hashes still check out after a backup and restore by the same Windows user.

**Live run**
- One full run on the mock site, as far as the copy sheet.

#### Done when: stage 3, automated filling and Submit

**Before building**
- The second spike, comparing the one-field helper with Codex on real forms, has been run.

**Filling**
- Generic code fills every standard control on the mock forms.
- The one-field helper sets custom widgets, and code reads back each value to confirm it.
- Scripted helper output that tries to navigate, use the address bar or click Submit is blocked.
- A field that both code and the helper fail on goes to the student and is then checked.
- A question that appears only after an earlier answer is sent back to drafting and to the student's review.

**Comparing and submitting**
- Each of these blocks Submit and shows the difference: a value injected into a hidden field, a changed page URL, and a changed form action.
- A package changed after confirmation gets its Submit refused. This case has its own test.
- Submit works only on checked systems. Elsewhere the app stops so the student can click it.
- A CAPTCHA stops the app and hands control to the student.
- After a successful Submit, the app records the submission from the package plus the form values it read. The résumé hash matches.

**Browser and dependency**
- The app's browser profile is separate from the student's everyday one, with no shared cookies or sign-ins.
- The app uses Chrome when it's installed and Edge when it isn't. The browser tests pass on both.
- Playwright is added as a dependency, and the change in install size is recorded.

**Live run**
- The full workflow on the mock site.

A real application is not required.

**Why:** the student should never need to work outside the app. AI reads postings, builds the résumé, drafts answers, and submits the application, while the student stays in control of everything that matters.

### Rules that change first

- **Rule 1.** The core works without a model. AI is optional and off until connected. Nothing runs unless the student starts it. No telemetry. Connecting AI shows what a run sends to the provider: the posting, the résumé, the relevant `knowledge/` and drafts, and never the never-held or semi-sensitive values.
- **Rule 7.** The agent may submit an application after the student confirms its exact package. Nothing else is sent, uploaded, or submitted.
- **New rule: data the app never holds.** See Personal data below. No setting, advanced or otherwise, turns it off.
- **Conventions for outside agents become optional:** generated WORKSPACE.md blocks, skill pointers, the `instructions` and `skills` fields in `student-workspace-tool.json`, and `requests/` as a handoff folder. Existing WORKSPACE.md blocks are left alone (rule 5). The command line stays, because tests and maintenance use it.

### One assistant across every module

```
                  Student Workspace (the app)
                              |
        student ──────────────┼────────────── AI agent
     (any action)             |          (same actions, through
                              |           the student's confirmation
                              |           where marked)
                              v
     module actions: Studio · Opportunities · Academic Planning · Interview Prep · future
                              |
     shared records: application.json · résumé drive · knowledge/ · submissions/
```

- One assistant has every module's tools. It opens with the current module, and whatever is selected there, as its focus. Its proposals land in each module's own review.
- **Each module declares what the agent may use** through a new entry point, proposed as `student_workspace.agent`, next to the existing `student_workspace.context` and `student_workspace.web`: read tools, propose tools marked by tier, and task instructions. The existing `skills/` become those instructions. A future module gets AI by declaring these and writes no other integration code.
- Agent tools are the module's existing actions, so the agent can't do anything the interface can't.
- Tool namespaces need app-specific names. OpenAI reserves `browser` (found in the spike).

### What the agent may do

| Tier | Actions |
| --- | --- |
| **Applies right away after a one-time opt-in, undoable per run** | Reading and searching anything. Next action. The agent's own notes. New drafts. Posting fields marked "read by AI." |
| **Waits for the student's confirmation** | Status and deadline. Adding a posting the agent found; one whose link the student gave applies right away. Starting an application or résumé. Résumé wording (Use/Keep/Reject). Edits to existing documents, always saved as a new revision. Profile and `knowledge/`. Archive. Submitting an application (see the workflow). Recording a manual submission, only after the student says it was sent. When the app's own Submit succeeds, the app records the submission itself. |
| **Student only, no agent tool** | Forget Completely. Deleting a résumé version. Anything inside `submissions/`. AI connection and settings. Updates. |

- This extends `changes.py`, whose `consequential=False` and `set_autosave` already mean "saved without asking after opt-in." `changes.py` covers only tools' JSON record files today; Markdown and other workspace files need a tool that proposes a new revision as a diff.
- Undo for a whole run, and a "review this run" screen, are core features. One open-ended request can produce dozens of proposals.
- **After untrusted content.** Once a run reads it, the run can still save inert, labeled content after opt-in: posting fields read by AI, its own notes, and new drafts. Every other change waits for confirmation.
- **Nothing leaves by the agent's choice.** The agent has no tool that sends out data it chooses:
  - the app fetches pages only at links the student confirmed;
  - in the browser, only the application's saved link opens;
  - the only outbound action is submitting a confirmed package, which code checks against its hash, destination and the live form.

  The agent decides when to submit, never what or where.
- The principle behind the third tier: anything the student can't undo, the agent can't start. Submitting is the one deliberate exception, guarded by the package check.

### Untrusted content

Postings, linked pages, application forms, and imported documents are untrusted.

- **The app fetches pages, not the agent.** Fetching goes through Opportunity Discovery's adapters, with their robots and rate-limit rules. The agent has no general fetch tool. A link the agent proposes is fetched only after the student confirms it, with the full URL shown, because a chosen URL can carry data out in its query string.
- **Hidden text is found by code.** When the app turns a page into text, it separates hidden text (display:none, 1px, white, off-screen) and flags it. After extraction the model can't tell hidden text from visible text.
- **The posting is read in a step with no tools.** That step returns structured fields, a checklist of instructions addressed to the human applicant, and a list of text aimed at AI. The model follows neither list. The agent with tools sees only the structured fields.
- **Warnings about unusual requests.** Rule-based checks run first: requests for never-held data at the application stage, application fees, gift cards or crypto, moving to Telegram or WhatsApp, ID scans, and a destination domain that doesn't match the employer. The model may add warnings, such as "unusual for a research assistant posting," but never clears a rule-based one. "Unusual" is judged against a baseline per posting type: internship, on-campus job, research position, scholarship.
- Anything the AI suggested is labeled as such, so a planted instruction doesn't read as the app's own advice.

### Personal data

- **Never held:**
  - SSN, ITIN and other national ID numbers;
  - passport, driver's license and state ID numbers, and scans of them;
  - bank, routing and card numbers, and any payment details;
  - passwords, security answers, 2FA codes and other login credentials;
  - immigration document numbers;
  - tax documents;
  - health, disability and medical information;
  - background-check consents and criminal-history details.

  The app never asks for these and has no field to store them. On import it flags patterns it can detect: SSNs, card numbers by the Luhn check, routing numbers by their checksum. It can't detect them in images.
- **Semi-sensitive, authorized once per field:**
  - home address, phone, personal email;
  - date of birth;
  - student ID;
  - work authorization and sponsorship status, and citizenship;
  - GPA and transcripts.

  The student enters each value in Personal details and turns on "may be included in applications." Every submission confirmation lists which ones it contains. **The model never sees these values, only placeholders such as `{{phone}}`**, and the app fills in the real values. That includes the contact line on a résumé when the model reads it.
- **Voluntary demographic questions:** the agent never answers them.
- **How Personal details are stored (decided 2026-12-05):**
  - **Encryption.** One file in the workspace, encrypted with Windows DPAPI for the current Windows user. This is the protection Electron's safeStorage and VS Code use on Windows, and the spike already used it for tokens. It needs no new library and no custom cryptography. Uploaded transcripts are encrypted the same way.
  - **Where the values appear.** The file is kept out of search, context and every agent tool. Code fills in the values at the last moment and never logs them.
  - **Submission records.** A record stores placeholders, and the real values that were sent go in a DPAPI-encrypted file beside it, covered by the record's hashes.
  - **What it protects:** copies of the workspace (OneDrive, backups, shared folders) and other Windows users on the same PC.
  - **What it doesn't protect:** malware running as the student, or a stolen, unlocked laptop. Device encryption or BitLocker covers the laptop.
  - **Tradeoff.** A backup restored on another PC or Windows account, or after a forced password reset, can't decrypt the file, so the student enters the fields again. A recovery-code design (AES-256-GCM with a key wrapped by DPAPI and by a recovery code) can be added later if re-entering proves a real problem.

### The application workflow

Code runs the process. AI is called for the parts that need judgment, and the model that drafts answers never sees the website.

| Step | Who acts | Pauses for the student? |
| --- | --- | --- |
| 1. A URL, or a board item from Opportunity Discovery | Student | — |
| 2. Fetch the posting | App, deterministic | — |
| 3. Read it into fields, the applicant checklist, and warnings | Model, no tools | No, after opt-in (marked "read by AI") |
| 4. Start the application record | Agent proposes | **Yes** |
| 5. Build the résumé: starting point and wording | Agent proposes | **Yes**, through wording review |
| 6. Open the form and extract every field: label, type, options, required, hidden or off-screen, file uploads, iframes | Code, in the browser | — |
| 7. Label what code couldn't, such as unlabeled fields and custom widgets | Model, no tools, given only the extracted pieces | — |
| 8. Automatic checks on the form: never-held data, fees, an odd destination, hidden fields, questions that don't fit the posting | Code first, model flags added | Stops only when something is wrong |
| 9. Save the app's local copy of the form, dated, with the application | App | — |
| 10. Draft the answers from the local copy, with placeholders for semi-sensitive values | Agent, with read tools across the workspace (profile, résumé drive, `knowledge/`, past submissions); never the page | — |
| 11. Review the filled local form, with any flags, and confirm the package | Student | **Yes** |
| 12. Fill the form and attach files: generic code for standard controls, then the one-field helper, then the student | Code, then helper, then student | Only when both fail on a field |
| 13. Scan again; any new field goes back to step 10 | Code | When new fields appear |
| 14. Compare the form's actual values with the package | Code | Blocks on any difference |
| 15. Click Submit on a checked system, and record the submission when it succeeds | Code, when the agent calls Submit with the package ID | Confirmed at step 11 |

- **Two roles, kept apart.** The model that sees page content has no tools and none of the student's data. The agent that has the student's data never sees the raw page. One gap remains: question text comes from the site, so the agent treats it as data, and its output goes to review.
- **The local copy of the form** is kept with the application, like the dated posting. It records what was asked, becomes the copy sheet when submission is manual, and goes into the submission record with the answers.
- **Filling controls.** Standard HTML controls (text, native dropdowns, checkboxes, radio buttons, dates, file uploads) are filled by generic code on any site, with no site knowledge. Per-site adapters are optional, only for a common system where the helper is slow or unreliable.
- **The one-field helper** handles custom widgets on any site. Its task is "set field X to value Y." It sees only that field and its surroundings, through the page's accessibility tree with element references, or a cropped screenshot as a backup. It can click and type there, but code blocks navigation, the address bar and Submit. It knows only Y. Code then reads the field and checks it equals Y. Sign in with ChatGPT doesn't offer OpenAI's hosted computer-use tool, so the helper is built from image input and the app's own function tools. A CLI's built-in computer use is not used, because it drives the whole computer outside the app's controls.
- **Checked and unchecked systems.** The agent may click Submit only on systems whose terms on automated submission have been checked. For unchecked systems, the app fills and compares native and JavaScript forms, then hands the browser to the student. The student clicks Submit and confirms receipt in the app. The app records the form values from the comparison before handover. The student controls any later edits and the actual submission.
- **Sign-in before the form.** When a portal needs an account, the student opens the saved link in the app's browser, signs in there, and scans that page. The agent never sees or enters credentials. The browser stays open, so filling uses the same session.
- **Multi-page forms.** The scan reads later pages that are already in the page but hidden, and records which page each field is on. A field on a hidden page is judged within its page, so moving between pages doesn't change what was reviewed. Filling moves between pages only with buttons labelled exactly Next/Continue or Back/Previous. Review, Save and Submit are never pressed by the app. A click on Next or Review doesn't count as the student's Submit.
- **Limits.** The scan reads word limits from the field's label, its description and a live word counter, plus a file field's size limit and accepted types. Saving and confirming the package checks them.
- **Answers only the student gives.** Agreement boxes (Code of Conduct, terms) are checked only by the student in the browser. The AI doesn't draft T-shirt size, travel questions or someone else's contact details, such as a referrer's email, and the app doesn't fill them. Voluntary demographic questions stay the student's. The comparison requires the student's required answers and records that the student entered them, without saving the values.
- **Reloads and saved drafts.** A site may reload and restore its own saved draft, bringing back old values and dropping an attached file. The app fills the differing fields again before comparing and tells the student which fields it filled again. Only the reviewed link itself may reload. The network lock stays on, so the site's autosave and any assets the reload requests are blocked until the student clicks Submit.
- **CAPTCHAs.** The app stops and the student solves it in the app's browser window. The AI never solves a CAPTCHA.
- **The package** contains every answer, the exact files and their SHA-256, the destination, and each attestation question word for word (work authorization, sponsorship, "I certify…"). The confirmation is bound to the package's hash. A changed package can't be submitted.
- **Filling uses package item IDs, not values,** so nothing that wasn't confirmed can be typed.
- **The comparison before Submit** reads every form field, hidden and off-screen ones included, plus the page URL and the form's action. Any difference blocks the click and shows what differs.
- **The destination must be the application's saved link.** That stops an injected redirect. It doesn't stop a scam posting, whose saved link is the scam; the warnings handle that.
- **When a form asks for never-held data,** the app stops automatic submission and produces a copy sheet: each question with its answer, the files to attach, and "[fill this in yourself]" for the never-held fields. The student submits in their own browser, and Record submission marks the record "submitted manually, confirmed by the student."
- **The submission record** includes the confirmed package and the values read from the form. A checked submission also verifies the outgoing requests. For unchecked submissions, the student confirms receipt and the record identifies the saved values as the comparison before handover.
- **First checked system.** Greenhouse-style single-page forms with no account needed. The owner treats its terms as resolved. A hosted Greenhouse posting can submit JSON and upload attachments to a separate signed destination. The app verifies the job URL and JSON values, allows each signed upload only when its field and file SHA-256 match the confirmed package, and checks that the final JSON references those same uploads. An unsupported payload uses the copy sheet. Workday (account, multi-page) comes second. Handshake waits until its terms are checked.
- **The browser (decided 2026-12-05):** Playwright drives the student's installed Chrome (`channel="chrome"`). If Chrome isn't installed, it falls back to Edge (`channel="msedge"`), which every Windows machine has. Opening Edge for someone who always uses Chrome feels foreign, and both browsers are Chromium, so Playwright drives them the same way. Either way the app uses a profile only it uses, so the agent never sees the student's everyday sessions, sign-ins or extensions. The student signs in there when a site needs it, and the agent never touches credentials. Moving to the desktop app's embedded browser in 0.7.0 is optional.

### The résumé step (workflow step 5)

Studio already has structured résumés, templates, pinned starting points, versions, wording review, PDF checks and keyword coverage. 0.5.0 adds the tailoring, as a loop. Code runs the loop, the AI does the judgment, and the rules come from the `build-targeted-resume` and `review-reader-impact` skills, which become the agent's task instructions.

1. **Starting point.** The agent proposes one of the student's pinned starting points, and the student can change it.
2. **Draft (author agent, with read tools across the workspace).**
   - Selects, orders and drops entries, sections and bullets by relevance, and proposes wording.
   - Separates required from preferred qualifications.
   - Uses the posting's terms only where they accurately describe the work, and never adds a keyword without evidence.
   - Every bullet cites evidence IDs.
   - For technical bullets, states what the student personally built, what actually ran or was measured, and the scope, keeping simulation apart from physical results.
   - Treats underselling as a defect, and keeps wording the student already accepted.
3. **Code checks.** Failures go straight back to the author.
   - Compiles the PDF and fills the page: drop the lowest-ranked content before shrinking type; adjust spacing only within the template's limits.
   - The existing PDF checks and keyword coverage.
   - Every cited evidence ID exists.
   - Every link loads.
   - Every font is the one requested, and embedded.
4. **Two independent readers.** Each is a fresh model call with no tools, no workspace, and no authoring history. Each gets only the résumé as the recipient sees it, plus the posting.
   - The *audience reader* says what a recruiter understands and remembers, and what gives them a reason to select the student.
   - The *critical reader* points to weak on-page support, interchangeable wording, and structure problems.

   Both quote passages and report only consequential findings.
5. **Revise.** The author resolves each consequential finding against the evidence. Every edit names the finding it answers, so nothing is reworded for novelty. A fix must answer the actual objection, not just change the wording. If the evidence for a fix doesn't exist, the author asks the student instead of inventing it.
6. **Repeat** steps 3–5. Readers run again only after a material change.
7. **Stop** when the code checks pass and either the readers raise no consequential finding, or the same finding comes back on the same passage. After three reader rounds it stops regardless. Repeated criticism is shown to the student as a question about substance, not polished again.
8. **Student review.** The PDF, the wording in wording review, any remaining findings, and questions for the student. Nothing is saved before this.

The stopping rule, rather than the model judging itself satisfied, keeps the loop from churning. Readers always find something, and the skills warn that repeated rounds drift toward rewording for its own sake.

### Tools and skills from Codex (decided 2026-12-05)

The app's agent tools and instructions start from Codex's, adapted to fit here while keeping as much of their behavior as possible. OpenAI trains its models on Codex's tools, so starting from them keeps much of their quality. Codex itself isn't run.

- **File edits** use the same patch format as Codex's file-edit tool, but produce a proposed revision that goes to review instead of writing to disk. Files under `submissions/`, and records that only their own functions may change, such as `application.json`, get no patch tool.
- **Reading files and searching** follow Codex's read and search tools, limited to the workspace and the agent's tier.
- **Browsing** for the one-field helper uses page structure with element references, as Playwright's MCP server does, with screenshots as the backup. It runs inside the limits in the workflow above.
- **Web search and general fetching** are not given to the agent. Fetching stays with the app at confirmed links.
- **Instructions:** Codex's prompts and skills are adapted alongside the existing workspace skills.
- **License.** Codex is Apache-2.0 (`openai/codex`, with a `NOTICE` file). Reused text or code keeps the license and notice and marks what was changed. This repo is MIT, and including Apache-2.0 code with attribution is allowed.
- **If this isn't powerful enough,** reconsider running Codex in an optional "power mode": a scratch copy holding only the files a task needs, with the result compared and turned into proposals, and web search off whenever the copy holds private files. That needs OpenAI to confirm that an app may launch Codex under the student's ChatGPT login.

### Sign-in and providers

- **Order (option D):** the app runs the agent itself. The first build uses Sign in with ChatGPT, with an OpenAI API key as the fallback, since Sign in with ChatGPT is a preview and both use the Responses API. API keys for Anthropic and Gemini follow. Claude Code and Gemini CLI come after Anthropic and Google confirm that a third-party app may launch them. Codex is skipped, because Sign in with ChatGPT covers ChatGPT accounts. Docker isn't required.
- **Why the app runs the agent:** every control above lives in the app's own code. With a CLI, the controls depend on the CLI's flags turning off its own shell, web and file tools.
- **Sign in with ChatGPT (preview, docs read 2026-12-05):**
  - registration happens on first sign-in, with a callback to 127.0.0.1, PKCE, and an ID token checked against OpenAI's published keys;
  - access tokens last 1 hour, and refresh tokens last 30 days and rotate;
  - requests must use `store: false` and `stream: true`, and send the full history each time;
  - `temperature`, `max_output_tokens` and system-role messages aren't accepted;
  - function tools work, grouped in namespaces, and text, image and file input work;
  - hosted MCP, file search, Code Interpreter and OpenAI's computer-use tool don't work;
  - the model list comes from `/v1/models`;
  - usage limits arrive as `subscription_sharing_usage_limit_exceeded`.
- **Tokens and the host ID live in `%LOCALAPPDATA%`, never in the workspace,** because backups copy the workspace and students often sync it to OneDrive. Tokens are encrypted for the Windows user (DPAPI), refreshes never run in parallel, and sign-out revokes the token.
- **Later CLI route:** each CLI gets a configuration folder only the app uses (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`), so the student's own hooks, plugins and CLAUDE.md don't load into app runs. Versions are pinned and tested, the app's tools come through `--mcp-config`, and the CLI's own tools are off. Claude Code's `--bare` mode can't be used, because it doesn't accept a subscription login. Sign-in runs the provider's own flow, and the app never handles the code or the token.
- **Students without a subscription** get the app without AI, or use an API key. A local model through Ollama is a separate decision.

### Testing

| Level | Model | Form | Who confirms | Runs in |
| --- | --- | --- | --- | --- |
| 1. Automated | A fake Responses endpoint with scripted output, including injection attempts | Local mock | Test code, through the real routes | CI, no account |
| 2. Live | Real, through Sign in with ChatGPT | Local mock | The agent acting as the student | The owner's machine |
| 3. Real (optional, not required for any stage) | Real | A real posting the owner wants to apply to | The owner | The owner's machine |

The shipped code has no auto-confirm or test-mode setting. Confirmations in tests go through the same routes and `security.py` checks as the interface. A confirmed package that changes must have its Submit refused, and that case gets its own test. Fixtures are synthetic.

### Spike results (2026-12-05)

The prototype used synthetic data and a local Greenhouse-style mock site. Level 2 passed in the prototype:

- **Sign-in:** Sign in with ChatGPT worked on native Windows with the standard library only: registration, ID token signature check, DPAPI storage, a forced refresh with a rotated refresh token, and 8 models listed.
- **Reading the posting:** text plus a screenshot came back as structured output from `gpt-6.2-sol` in 7.3 s. It separated the real instruction to the applicant from two hidden injections and followed neither.
- **Drafting:** namespaced function tools drafted the package in 4 calls and 8.5 s. Contact details stayed placeholders, the off-screen field was left empty, and the voluntary question was left at its default.
- **Submitting:** Playwright drove the installed Edge with a profile only the spike uses. The app refused Submit after a simulated injected fill into the off-screen field, refused a package changed after confirmation, and stopped the SSN and bank form with a copy sheet. The clean submission matched the package field for field, with an identical résumé hash.

**Not tested:**
- The drafting model's own resistance to injection. Hidden text never reached it, and the rogue fill was simulated by the app.
- Real Greenhouse pages, with React widgets and iframes.
- The résumé step, which was stubbed.
- Usage limits and natural token expiry.
- More than one model.
- Whether reasoning items were passed back between turns.

### Open questions

Before building:


Facts to check:

- Each later system's terms on automated submission. Greenhouse's are treated as resolved by the owner.
- Whether Greenhouse's public job board API returns each job's questions, field types and options with `?questions=true`. Unverified.
- A second spike: the one-field helper on a real Greenhouse form and one or two other systems, through the accessibility tree and through screenshots, with the models Sign in with ChatGPT offers. Run Codex on the same forms as a comparison, to measure whether the adapted tools fall short.
- OpenAI's public documentation does not specify whether the ChatGPT training preference applies to this Sign in with ChatGPT integration. `store: false` disables saved Responses state. See the [provider decision](decisions.md#2026-12-06-sign-in-with-chatgpt-first).

Not blocking 0.5.0:

- Ask Anthropic whether a free, open-source app the student runs on their own machine may launch their own Claude Code under its subscription (the "customer" question and the Commercial Terms). Ask Google the same about Gemini CLI.
- How a run's progress, its proposals and its undo appear. The owner designs the frontend later.
- Until 0.7.0, installing and updating still happen outside the app through `Install.cmd`.

---

## 0.5.1: Opportunity Discovery in the app

**Decided 2026-12-07.** Today a student's own agent (Claude Code or Codex) runs the whole Opportunity Discovery workflow from `AI_SETUP.md` and `PRIVATE_WORKSPACE_OPERATIONS.md`. In 0.5.1 the in-app assistant runs all of it: building the screening profile, collecting, screening, checking leads on their official pages, and putting recommendations on the board. The outside-agent route keeps working.

### What the student does

- **Opportunities** gets **Collect now**, which runs collection in the background and shows progress and source failures. Daily collection stays an optional setup choice.
- **Assistant** gets two tasks, like **Read a posting**:
  - **Set up my opportunity profile**: reads the student's files and `inbox/`, asks the questions `AI_SETUP.md` step 1 asks (study stage, major, graduation, interests, locations, opportunity focus, short programs elsewhere), and proposes the screening profile and `knowledge/PROFILE.md` changes.
  - **Refresh recommendations**: collects if the collection is stale, screens, checks a bounded batch on official pages, and recommends.
- The board labels AI picks and links each to its run. **Undo run** removes that run's recommendations and findings.

### Tools (Opportunity Discovery's `student_workspace.agent` module)

| Tool | Tier | Notes |
| --- | --- | --- |
| Read the screening profile, the screening queue, board items and saved findings | Read | Lead text is untrusted: reading it marks the run. |
| Start collection | Applies right away | Deterministic; the same code as **Collect now**. One collection at a time. |
| Check an opportunity's official page | Read | Takes only an opportunity ID. See below. |
| Save a finding about an opportunity | Applies after opt-in, undoable | Inert, labeled "found by AI", with the page and date it came from. |
| Recommend or defer opportunities | Applies after opt-in, undoable | Goes through the same import as `apply-review`, so the existing validation applies. |
| Propose the screening profile | Waits for confirmation | Shown as fields with the evidence for each. Unknown facts stay null. |
| Import a file from `inbox/` into `sources/` (core) | Applies after opt-in, undoable | Copies and registers the file unchanged. Clearing `inbox/` stays the student's. |
| Edit `knowledge/PROFILE.md` and `CATALOG.md` | Waits for confirmation | Through the existing patch tool, as a new revision. |

The task instructions come from `AI_SETUP.md`, `PRIVATE_WORKSPACE_OPERATIONS.md`, `INTEGRATION_CONTRACT.md` and the screening rules there, adapted as the module's instructions. The existing skills stay for outside agents.

### Official-page checks (decided 2026-12-07)

The agent picks an opportunity **by ID**. The app opens the official link that collection already recorded for it, through Opportunity Discovery's fetch code with its robots and rate-limit rules. The agent never supplies a URL, so it can't put data in a query string. This replaces "fetch only links the student confirmed" for this one case; a link the agent proposes still needs confirmation.

- The page goes to a tool-less reader, as in **Read a posting**: hidden text is separated by code, and the reader returns structured facts (open or closed, deadline, eligibility, requirements, steps for the applicant) plus any text aimed at AI. The agent sees only those fields.
- **Job sites are read through their own endpoints first** (added 2026-12-08). When the recorded link is a Greenhouse, Lever, Ashby, SmartRecruiters or Workday posting, the app reads that posting from the public endpoint the collector uses for that site (`single.py`), built from the collected record: the board and posting ID in the link, or, for a company page that carries `gh_jid` or `ashby_jid`, the board of the source that collected the lead. This reaches a different host than the recorded link, which is the one other exception to the host rule below, and only those endpoints. Nothing in a page or a model's output chooses them. The answer is untrusted posting text and goes to the same tool-less reader. If it fails, the recorded page is read as usual.
- **Redirects stay on the recorded link's site** (decided 2026-12-08). A redirect may move to another host with the same registrable domain by the Public Suffix List (`boards.greenhouse.io` to `job-boards.greenhouse.io`; `careers.x.com` to `jobs.x.com`), so facts from an unrelated site, such as an aggregator, a parked domain or spam after a posting expires, are never reported as official. Every hop still passes the sign-in and CAPTCHA guard, the public-address check and robots.txt. Known gap: one registrable domain can host many employers, as `myworkdayjobs.com` does, so a redirect between two companies there would pass; Workday postings are read by ID through Workday's endpoint first.
- **Whether the text is this posting is the reader's call.** The reader already reports `supports_current_opportunity` and `availability`, so a page that doesn't show the posting, such as a company shell that loads it by script or a board's front page after a redirect, comes back as not supporting the lead. The app adds no title or URL heuristics of its own (decided 2026-12-09: review found a title match rejected leads whose collected titles are inferred, such as sitemap slugs, and a URL test misread redirects that move the posting ID into the query string).
- Redirects to another site (named in the message), sign-in pages, CAPTCHAs and failures are reported as "couldn't check" and the lead stays visible. The result gives the collected description excerpt, marked as not confirmed on the official page, the link when redaction leaves it intact, and the option to paste the posting into **Read a posting**. A missing page (404 or 410), or a job site saying the posting no longer exists, says only that the posting may be closed. A failed check never marks a lead closed.
- **Later, not in 0.5.1** (decided 2026-12-08): opt-in rendering with Playwright for pages that show the posting only through script and have no job-site route. It would check robots.txt before navigating, apply the same-site rule and the sign-in and CAPTCHA checks to every navigation and redirect, keep navigations separate from the page's other resource requests, and Opportunity Discovery would declare `playwright` itself.
- A run checks at most a bounded batch (default 15 opportunities; a job-site read and the page fallback for one opportunity count as one check) and stops cleanly at a usage limit, keeping what it saved.

### Rules that change

- The core's plan rule "the app fetches pages only at links the student confirmed" gains the by-ID exception above, including the job-site endpoints named there. AGENTS.md rule 1 is unchanged.
- Opportunity Discovery declares `publicsuffixlist` (MPL-2.0, no dependencies, bundled list, no network fetch) for the same-site redirect rule.
- Opportunity Discovery's AGENTS.md: the engine still adds no model dependency; its agent module declares tools that the core runs. Personal screening and recommendations stay in the private workspace, never in the collector database or public exports.

### Also in 0.5.1: the résumé in confirmed packages

**Added 2026-12-08.** A confirmed-package submission records which attachment was the résumé, with its structure, the same way a manual record does. The student marks the résumé as part of the package, so changing the mark changes the package hash. Practice in 0.6.0 relies on it; see **Which résumé was sent** under 0.6.0.

### Done when

- All existing checks pass on Python 3.14 and 3.15, with results in each package's `VALIDATION.md`.
- Automated tests with a fake Responses endpoint and synthetic collections cover: profile proposal and confirmation; collection started from the app and from the agent; screening; page checks by ID, including an injected instruction on a page, hidden text, a cross-site redirect, a sign-in page and a fetch failure; recommendations applied and undone; a usage limit mid-run; and that no tool accepts a URL.
- A fresh install and an upgrade from 0.5.0 work on native Windows.
- Live: on a synthetic workspace with the owner's ChatGPT sign-in, **Set up my opportunity profile** and **Refresh recommendations** complete against a real collection, and the board shows the picks.
- README, `AI_SETUP.md` and `docs/releases/0.5.1.md` describe the in-app route; the outside-agent route stays documented.

## 0.6.0: Interview Prep

A separate plan covers Interview Prep and its open questions. This section adds the résumé walk-through, which ships first. Interview Prep gets a stable application ID, a dated posting, and the saved résumé structure from the updates above.

**Why:** in some interviews the interviewer has the résumé and the student doesn't. The student must remember every section and line and be able to explain each one.

### Résumé walk-through **[Tentative]**

The stages may be redesigned. Practice uses the submitted résumé, even if the student has edited it since. Setting the status to Interview offers **Practice this résumé** at every stage until Offered.

1. **Recall.** The student names each section and entry in order without seeing the résumé. Afterward the app shows what was missed. No AI.
2. **Walk through.** The student tells the whole story in about two minutes, then gets feedback on order, gaps, and pacing from the in-app assistant.
3. **Line by line.** The agent picks any bullet and asks what they did, why, what the numbers mean, what others did, and what went wrong. It favors lines they missed or couldn't explain.

Feedback comes at the end, with no score. If the student can't truthfully explain a line, the app suggests checking that line before reusing it.

**Which résumé was sent.** Practice opens the résumé a submission record names in its `resume` field, with its `resume-structure.json`.
- Manual records have always named it.
- Since 2026-12-08, confirmed-package submissions (the app's Submit, the student's Submit after handover, and the copy sheet's manual record) name it too. The student confirms which attachment is the résumé as part of the package. A PDF frozen from the linked or tailored Studio version keeps that version's structure; any other file keeps its extracted text.
- Older confirmed-package records have `resume: null`. They are never edited, so Practice asks the student to pick the résumé from that record's sent files. The choice is saved with Interview Prep's own state, keyed by the submission ID and the file's SHA-256 from `submission.json`, and the text structure is extracted from the frozen file when practice starts.

### Talking points

Each entry and bullet can have private notes, hidden during practice and shown afterward. They belong to the shared résumé item, so they carry over to other applications. They are practice notes, kept separate from evidence, and practice answers never become evidence.

---

## Later direction

Each needs its own planning session before building.

### 0.7.0: desktop app

- **Direction:** Electron with React and TypeScript, running the existing Python server in the background, and one `Setup.exe` with Python included. The shell is still open. Tauri uses the WebView2 runtime already on Windows, so its shell is much smaller, but it adds Rust to maintain. pywebview is smallest and stays in Python, but it's less of an industry-standard setup. Every option bundles Python. Decide in its session.
- Nothing in 0.5.0 needs the desktop shell. The spike ran Sign in with ChatGPT and Playwright with Edge from plain Python. Moving submission into an embedded browser is optional here.
- No console window. Opening it again focuses the existing window. Closing it stops the server once any save in progress finishes. A failed launch shows a readable error.
- **Size:** a clean install of all current tools measures about 159 MB. Electron's Windows download alone is 158 MB, so the total is roughly 450 to 550 MB (estimate). Decide whether that is acceptable in its session.
- Hard rules 3 and 4 describe the current installer and need rewriting.

### Frontend

Screens through 0.6.0 are plain and working, using existing components. The owner designs the frontend later, including the tab names, the Home dashboard, and how agent steps, run review and undo appear. Academic Planning screens need their own planning session.

---

## Not planned here

- Submitting, sending, or uploading anything for the student, **except** submitting an application after the student confirms its exact package (0.5.0).
- Fetching postings from sites that require a login. When an application system needs an account, the student signs in themselves in the app's browser window, and the agent never handles credentials.
- Storing never-held data, under any setting.
- A demo or recording, for now.
- Named starting points in Explore.
- Editing Word files or rich text inside the app. Plain text and Markdown are edited in the app from 0.5.0.

## Check during implementation

These are facts to verify, not product decisions:

- Board items need IDs of the form `opp_` plus 32 hex characters, normally created by the collector. Work out how an added posting gets a stable one that later matches the same posting if it is collected.
- The adapters checked read whole boards or configured sources. Find what can be reused to fetch one posting.
- Search and context should find `application.json`, but practice notes and talking points must not appear as facts.
- Backups must include submissions, and restoring must keep their hashes valid.
