# Validation

## 0.5.1 official-page fallback: core changes (2026-12-09)

The Opportunity Discovery official-page fix (see that package's VALIDATION.md)
touched the core in three places. `web/agent_api.py` now ends a run that hits an
unexpected error, so it can still be reviewed and undone instead of staying
`running`. `changes.py` undo deletes a whole-document record that the change
created (previously it failed with "proposed document must be an object" unless
the change used `exact_undo`); `test_context.py` covers it. `test_ai_foundation.py`
fake pages now show each lead's own title, and the cross-site redirect points to
`example.org`.

| Check | Windows Python 3.14.10 | Windows Python 3.15.2 |
| --- | --- | --- |
| Ruff format and lint, including the release scripts, and mypy (66 files) | Passed | Passed |
| Full pytest suite | 528 passed | 528 passed |

After the Opportunity Discovery pick label (same day), the refresh test in
`test_ai_foundation.py` also checks the change labels. The same checks passed
again on both versions, with 528 passed each when each suite ran on its own. In
one run with both versions' core and Opportunity Discovery suites running at
once, `test_tailoring_uses_independent_readers_and_waits_for_review` failed on
3.15; it passed alone and in the full 3.15 suite afterwards, so it looks
load-sensitive.

## Résumé in confirmed packages (2026-12-08)

Confirmed-package submissions now record which attachment was the résumé,
with its structure, the same way manual records do. All fixtures are
synthetic, and every submission went to a loopback mock site.

| Check | Result |
| --- | --- |
| Core pytest | Native Windows, Python 3.15.2: 520 passed. Python 3.14.10: the first full run had 519 passed and 1 failed. The failure was `test_tailoring_uses_independent_readers_and_waits_for_review`, where a rendered résumé read as "Almost no text can be extracted". That test doesn't use the changed code. It passed alone and in its own file, and a second full run passed 520. Chrome 158.0.8127.36 and Edge 158.0.4370.61. |
| Static | Ruff check, Ruff format check and mypy (66 files) passed on 3.14 and 3.15. |
| Frontend | Node 24.18.0: typecheck, 22 tests and the production build passed. |

| Requirement | Verification |
| --- | --- |
| Each confirmed path records the résumé | The app's Submit, the student's Submit after handover, and the copy sheet's manual record each produced `resume` and `resume-structure.json`. A plain PDF kept its extracted text on Chrome and Edge. A PDF attached from the linked Studio version kept that version's sections and bullets on Chrome. |
| Designation outside the package | Saving with a résumé that isn't attached was refused, and so was attaching a Studio version the application doesn't use. |
| Changed designation | Unmarking the résumé after confirming changed the package hash. Submit was refused for both the old and the new hash until the package was confirmed again. A new mark was kept on a later save, and recording waited for confirmation. |
| No résumé | Packages with no résumé recorded `resume: null` and no structure file. |
| Manual recording | The existing `test_submissions.py` cases passed unchanged. |

## 0.5.1 Opportunity Discovery in the app (2026-12-07)

Combined branch (2026-12-08): with the résumé fix above, rebased onto `ca9be0d`, in a clean Python 3.15.2 environment on native Windows. Core pytest 527 passed, and Ruff and mypy passed. Opportunity Discovery passed static checks and 628 tests. Academic Planning ran 108 tests, all passing. Frontend: Node 24.18.0 typecheck, 24 tests and the build passed. Python 3.14 was not rerun locally; CI covers it.

| Check | Windows Python 3.14.10 | Windows Python 3.15.2 |
| --- | --- | --- |
| Full pytest suite | 516 passed, 1 installer test passed on isolated rerun | 516 passed, 1 installer test passed on isolated rerun |
| Ruff format and lint, including the release scripts, and mypy | Passed | Passed |
| Fake Responses profile and recommendations regressions | 5 passed | 5 passed |
| Fresh install from locally built 0.5.1 archives | Passed | Passed |
| Published 0.5.0 CLI upgrade to those archives | Passed | Passed on retry after Windows denied moving the old environment |

The final full suites each hit a Windows access-denied error while moving a
disposable virtual environment. On Python 3.14 the affected case was
`test_final_check_errors_roll_back_and_staleness_is_allowed`. On Python 3.15 it
was `test_a_tool_the_student_had_not_installed_arrives_with_its_options_off`.
Both cases passed when rerun individually.

Both upgrades created backups, passed the workspace check, preserved the exact
bytes of a synthetic inbox file and served the built app with both Assistant
tasks registered. The Python 3.15 upgrade rolled back to a working 0.5.0 before
the successful retry. Frontend typecheck, 23 tests and production build passed
on Node 24.18.0. The live check with the owner's ChatGPT sign-in is pending.

Follow-up review: the installer now retries a folder move briefly when Windows
denies it (`installer._replace`), because antivirus or indexing can hold newly
written files. `test_installer.py` passed (21, including two new retry tests)
on Python 3.15.2 in a clean environment. While checking it, the C: drive was
found nearly full (1.8 GB free, `No space left on device` in pip), which can
also cause install-test failures; the earlier access-denied errors were not
reproduced after freeing space.

## 0.5.0 Release build (2026-12-07)

The release was built from `main` at `3bf0edb` with `scripts/build_release.py`.
That script now adds what's new from `docs/releases/<release>.md` to the
release notes.

| Check | Result |
| --- | --- |
| Install and update | On native Windows, 0.4.0 was installed from the published release with its own installer. The installed 0.4.0 `student-workspace update` then updated it to the local 0.5.0 build. It reported version 0.5.0, and the workspace check passed for all three packages. The updated app served its page and interface script through the session link. |
| Release notes | `test_installer.py -k release` passed (7 tests). Ruff check and Ruff format check passed for the core and `scripts/`. Mypy reported only the missing `playwright` stubs in an environment without Playwright, the same result as before the change. |
| CI on `3bf0edb` | Passed on Python 3.14 and 3.15. Each Python job took about 17 minutes. The run for the stage 1 merge took 9.5 minutes. |

## 0.5.0 Synthetic multi-page portal (2026-12-06)

`tests/test_hackathon_portal.py` runs a made-up student through a made-up
hackathon portal on loopback. The test passes the portal's shape only: sign-in,
three JavaScript pages hidden in one form, autosave, a reload that restores an
earlier draft without the upload, and a Submit sent by script. All answers and
files are synthetic. It used the app's routes, session and Origin checks with
fake model responses. No real site was contacted.

| Check | Result |
| --- | --- |
| Core pytest | Native Windows, Python 3.14.6 and 3.15.2: 512 passed on each, none skipped. The new file passed again on both after its final formatting. Chrome 158.0.8127.36 and Edge 158.0.4370.61 each run the portal test. |
| Static and frontend | Ruff check, Ruff format check and mypy (68 files) passed on 3.14 and 3.15. Node 24.18.0: frontend typecheck, 21 tests and the production build passed. |

| Step | Verification |
| --- | --- |
| Sign-in | The student opened the saved link in the app browser and signed in there. The scan read the signed-in page. No agent tool took part. |
| Scan | All fields on the three pages were found with their page number, required flags, 200- and 100-word limits, the 4 MB PDF limit and accepted types. Live word counters did not change field descriptors. |
| Student-only fields | T-shirt, travel, referral email, demographics and the Code of Conduct box were marked for the student. Model answers for them and an agreement value in an edit were refused, as was a 201-word answer. |
| Fill | The app moved between pages with Next and Back and never treated Next or Review as Submit. The portal's reload restored an earlier draft without the upload. The app detected it, filled the lost upload and the stale answer again, reported both, then compared again. The portal received no autosave and no submission. |
| Comparison and Submit | The app's Submit route was refused. A changed essay blocked the handoff until it was restored. With an exact match, a Review click kept the handoff and the student's Submit click reached the portal. |
| Record | The record shows the student submitted it, keeps the compared values, marks the fields the student entered, and keeps the confirmed résumé with its SHA-256. |
| Sources | Agent tools could not read, patch or add files under `sources/`. Saving new information created a new note, and the audit found no source hash mismatch. |

## 0.5.0 Automated filling and Submit (2026-12-06)

All application submissions in this validation went to a loopback mock site.
Fixtures used synthetic answers and files. The workflow used the application's
session, Origin, and confirmation checks. The mock system classification was
set in the browser tests. The app ships no test mode or automatic confirmation.
The resolved Playwright dependency and its installed size were recorded in
Drafting.

| Install and package checks | Result |
| --- | --- |
| Core pytest | After the follow-up, the full native Windows suites passed on Python 3.14.6 and 3.15.2, 509 tests each, with none skipped. The suites include the Chrome and Edge cases in `test_form_submission.py`. |
| Static and frontend | Native Windows Ruff check, Ruff format check, mypy (68 files), and release-script lint passed on Python 3.14 and 3.15. Frontend typecheck, all 20 tests, and the production build passed. |
| Fresh install | Native Python 3.14 and 3.15 installed the final follow-up release archives in 56.5 s and 51.8 s. Both passed the workspace check with exit 0 and served the built frontend and Stage 3 routes with AI off. |
| Upgrade | The installer replaced Stage 2 on a synthetic workspace on Python 3.15 and passed the workspace check with exit 0. The synthetic note and outside-agent instructions were retained and the new app started. Before the follow-up, the Stage 3 installer rolled back a copy that already had an audit error. The follow-up result is below. |

| Stage 3 requirement | Verification |
| --- | --- |
| Second spike | Completed before development on three public Greenhouse forms and one Workable form. The scoped accessibility helper and Codex each passed six exact read-backs. The cropped screenshot helper passed five. |
| Greenhouse question data | A fixture verified requests for the selected board and job with `?questions=true` and seeded an API-only menu choice. Earlier public tests matched one live dropdown per Greenhouse form. |
| File assignment | The package binds each attachment to an upload field. Playwright populated the local file input without a helper call. The browser and the submitted body both matched the confirmed SHA-256. |
| Bounded helper and cookies | Exact read-back succeeded with accessibility references and with a cropped screenshot. Navigation, address bar, and Submit actions were rejected, including an implicit Submit button masquerading as an option. The helper handed the field to the student after the attempt limit. The browser declined optional cookies when it recognized a safe button and handed off an unfamiliar banner. |
| Standard and custom controls | The mock covered text, textarea, date, URL, numeric, radio, checkbox, native single and multiple selects, file upload, and a custom combobox. Each was compared after filling. |
| Student fields and conditional questions | A failed custom field went to the student and was compared again. A newly revealed question reopened drafting and invalidated the prior confirmation. |
| Destination and hidden data | Separate browser cases rejected an injected hidden value, a destination URL change, a form action change, and an edited package. The mock received no submission in any of those cases. |
| Checked and unchecked submission | The checked mock was submitted through both the application route and the agent's package-ID tool. The unchecked mock refused the app's Submit route and required a trusted browser click. A page-originated request without that click was blocked. |
| CAPTCHA | A visible synthetic challenge halted filling and handed control to the student. The provider received no calls. Completing a real vendor challenge in the app browser was not verified. |
| Receipt and record | Only an explicit receipt created the submission record. It identified who clicked, kept the reviewed placeholders, captured the values checked in the browser, and retained an attachment with the submitted SHA-256. |
| Browser isolation | Chrome and Edge used an application-only profile outside the workspace. A forced Chrome-unavailable trial opened installed Edge, and a cookie in a separate synthetic profile was absent. No existing browser profile or credentials were imported. |
| Live workflow | A previously connected ChatGPT account running `gpt-6.2-sol` drafted answers and used the helper on the synthetic mock. The app compared the package, submitted to loopback, received a receipt, and recorded the résumé with the same SHA-256. |

### Stage 3 follow-up

- On native Chrome and Edge, a synthetic unchecked JavaScript form reached
  handover only after an exact comparison. A changed hidden value blocked it.
  A scripted POST and an app Submit call could not submit it. A trusted student
  click reached the mock, and the student's own confirmation recorded the
  comparison taken before handover.
- The hosted Greenhouse mock uses the public form's two-request structure.
  The posting, application endpoint, and storage endpoint use separate origins.
  Tests allowed the exact file and JSON and reached the confirmation page.
  They rejected different file bytes, an altered answer, an unknown attachment
  reference, a different submission destination, and an injected hidden value.
  Read-only Chrome checks on three public postings identified the configured
  job endpoints, inspected signed upload metadata, and recognized the wrapped
  file inputs with mutating requests blocked. Real end-to-end submission is not
  verified (requires a real application). Payload shapes the adapter cannot
  derive from the reviewed controls remain blocked.
  [Public form](https://job-boards.greenhouse.io/headlandstechnologiesllc/jobs/4227795009)
  [Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html)
- Workspace setup tests cover reporting pre-existing errors and rolling back
  when the new tool introduces a different error. Fresh installs on native
  Python 3.14 and 3.15 passed and started with AI off. A Stage 2 upgrade on a
  disposable real-workspace copy, using the final follow-up archives, completed
  on Python 3.15.2. The installer took 199.2 seconds, including the
  pre-update check and backup. The full run took 291.8 seconds, including
  copying and baseline preparation. The backup was 583,199,342 bytes. Setup
  reported the existing error without rolling back, preserved outside-agent
  instructions, and served the updated app. The copy was removed. The existing
  error reproduces with the 0.4.0 check on the same snapshot, so stages 1–3
  did not cause it.

## 0.5.0 Drafting (2026-12-06)

Validation used native Windows, Python 3.14.6 and 3.15.2, and Node 24.18.0.
The fixtures use synthetic student details. The mock site's confirmation
requests went through the application's session and Origin/header checks.

| Check | Result |
| --- | --- |
| Core pytest | Initial full suites passed on 3.14.6 (468 passed, one wizard test skipped) and 3.15.2 (469 passed). The full repeat on 3.14.6 passed 469 tests. The repeat on 3.15.2 passed 468 with one WinError 5 while renaming an installer test's tools environment. That test passed by itself. The final non-installer suites passed on 3.14.6 (449 passed, two wizard tests skipped) and 3.15.2 (451 passed). |
| Static checks | Ruff lint and formatting, mypy, and Ruff for the release scripts passed on both versions. |
| Frontend | TypeScript, Vitest (20 tests), and the Vite production build passed. The package screen test checked the complete destination, form action, attestation, attachment SHA-256, answer length limit, and confirmation binding after an edit. |
| Fresh install | The local Stage 2 archives installed on Python 3.14 and 3.15. Both workspace checks exited 0. The installed app served its built frontend and Personal details route. |
| Upgrade | The local Stage 2 archives replaced the Foundation build on a disposable copy of a real workspace using Python 3.15.2. The installer made a 583,113,095-byte backup, preserved outside-agent instructions byte for byte, and served the frontend and Personal details route. The workspace check reported stale data (exit 2) both before and after. The copy was removed. |

| Stage 2 requirement | Verification |
| --- | --- |
| Personal details | Native DPAPI protected the records and transcript. Per-field opt-in, stale edits, and the student-only API were checked. Requests and tool outputs captured at the fake provider, the run log, search index, and context were checked for private values. Synthetic SSN, card, and routing numbers triggered the import warnings. The unreadable-ciphertext test verified the re-entry message and recovery. A second Windows account was unavailable for a direct cross-account test. |
| Résumé | The fake provider produced a proposal from a pinned synthetic résumé. The PDF fit one page, passed the existing PDF checks, used embedded template fonts, and its links responded to a local server. Each citation referred to linked evidence. Both readers had separate requests with only the résumé and posting and no tools. A repeated finding stopped after two rounds. The code caps the loop at three reader rounds. The unsupported change became a question, and Studio preserved the starting version through review. |
| Form scan | Chrome scanned labels, native choices, a custom widget, hidden and off-screen fields, an iframe, and uploads. The scan blocked a scripted POST. An isolated check forced the Chrome fallback and scanned a mock in installed Microsoft Edge. The labeling call had neither workspace data nor tools. The form's fee and unusual action destination were flagged. The SSN field went to manual entry. |
| Draft and confirmation | The fake request capture showed the extracted questions and workspace evidence. The answer stage offered read tools and received neither the source page nor hidden control values. Any voluntary demographic question stayed blank. The package held private placeholders and the confirmation bound the final answers and attachment hashes. Changes to the package or an attached file invalidated confirmation. |
| Document | An AI-drafted cover letter was edited and saved as separate revisions. The original bytes stayed intact. The PDF text matched the latest saved revision, and the older revision could not be rendered as the current document. |
| Copy sheet and manual record | The sheet resolved the authorized phone locally and downloaded only the confirmed transcript. The record was marked manual and kept placeholders beside the DPAPI-encrypted answers and transcript. The same-user backup and restore retained matching hashes and decrypted values. |
| Live mock | The connected ChatGPT account ran the scan, drafted an answer from a synthetic project in the profile, and reached the copy sheet after confirmation. The sheet expanded the phone locally, left the SSN for manual entry, and sent no form submission. |

Playwright is installed in Stage 2 because reading custom controls, visibility,
and frames requires a browser. Playwright 1.65.3 and greenlet occupy approximately
118 MB of installed files on Python 3.15. The scanner opens an isolated Chrome
or Edge context for a student-selected URL. Tests cover single-page mock forms.
Authenticated, multi-step, and redirected sites were not validated.

## 0.5.0 Foundation (2026-12-06)

Tests ran on native Windows. The test environments used Python 3.14.6 and
3.15.2. Fresh installer trials used Python 3.14.10 and 3.15.2.

| Check | Result |
| --- | --- |
| Core pytest | Full suites including installer tests passed on both versions (458 passed and two wizard tests skipped on 3.14.6, 460 passed on 3.15.2). After the plan re-consent fix, both versions passed the full non-installer suite (443 tests each, including the two wizard tests). Both also passed the 69 focused AI and workspace-tool tests. |
| Static checks | Ruff lint and format and mypy passed on both interpreters. Ruff checks for the release scripts passed. |
| Frontend | TypeScript, Vitest (19 passed) and the Vite production build passed on Node 24.18.0. The run review test displayed all 11 proposals and the full URL before sending confirmation. |
| Fresh install and first launch | Local 0.5.0 release archives installed all three packages on both native Python versions. Each workspace check exited 0. The installed app served the built frontend and all three AI declarations with AI off. |
| Upgrade | Upgraded disposable copies of a real workspace from the published 0.4.0 release on Python 3.14.10 and 3.15.2. The 0.5.0 backups measured 583,114,551 bytes in 45.2 seconds and 583,114,715 bytes in 72.4 seconds, respectively. Both copies retained byte-identical outside-agent instructions and served the installed app with AI off. The workspace check reported stale data (exit 2) before and after both upgrades. Both copies were deleted. |

The automated provider and workspace fixtures are synthetic. The fake provider
ran on a local HTTP server and supplied OAuth and Responses replies to the
production connection and run routes. Confirmations used the normal session,
Origin and header checks. The app has no test mode or auto-confirm setting.

| Foundation requirement | Verification |
| --- | --- |
| Existing app without AI | The local application routes worked with AI disconnected. The test fails if the app calls the OpenAI transport in that state. |
| ChatGPT sign-in and restart | The fake authorization exercised PKCE, the loopback callback, a signed synthetic ID token, scope checks and credential reload by a new app. On December 6, 2026, the owner signed in live, and a second app process loaded the saved connection. The live model checks used `gpt-6.2-sol` and synthetic data. |
| DPAPI and backups | Native DPAPI protected the fake tokens in Local AppData. The test inspected the full backup and workspace and checked that the token material stayed out. |
| Refresh, sign-out and usage limits | Two refresh callers produced one exchange and read the rotated token. Sign-out called revocation with that token and deleted the connection. A scripted provider limit returned a readable error. Live refresh, revocation and exhaustion: **not verified**. |
| OpenAI API key and connection notice | The fake API-key flow ran the same task path. The UI and route presented what is sent and the storage and training distinction. Live key-funded tasks: **not verified (needs an authorized API key)**. |
| Three modules and extensibility | Installed declarations loaded for Core, Opportunity Discovery and Academic Planning. A synthetic fourth module ran a tool without adding routes. A broken declaration surfaced independently. |
| Tiers and proposed revisions | Verified default review, explicit opt-in, the separate legacy preference, post-reading restrictions and the full tool inventory. Codex-format patches produced diffs, wrote new revisions after confirmation and preserved originals. |
| Untrusted posting data and link confirmation | The posting step had no tools. After untrusted tool input, a labeled note autosaved and the next action waited for review. A model-suggested link made no fetch before an authenticated same-origin confirmation that displayed the full URL. |
| Run review and undo | Eleven proposals appeared in the API and screen. Undo restored the application-record hash, removed untouched new files and listed the student-edited file with its hash preserved. Existing wording and document decisions were exercised through their review and undo routes. |
| Text, image and link posting reads | Tested each input against the fake model. Hidden fixture text was flagged and withheld. Independent rule warnings covered fees, Telegram, an SSN request and a differing employer domain, and survived a model reply with no warnings. The live posting extraction flagged the hidden instruction and excluded it from the extracted content. |
| Workspace tool | The live assistant read a synthetic workspace file through its read tool. |
| Wording and document comments | Scripted and live results reached the existing review screens. The original résumé wording and document bytes stayed intact. |
| Docs | Updated `AGENTS.md`, the public updates plan and the decisions log. The training-setting finding cites the provider documentation. |


## 0.4.0: applications (checked 2026-12-01, native Windows 11, Python 3.14.10 and 3.15.2)

Adds the application page's files, previews and suggested next action
(`application_files.py`), submissions (`submissions.py`), the wording review
(`studio/review.py`, replacing the direct import of agent variants) and the
document review (`document_review.py`), with their screens.

| Check | Result |
| --- | --- |
| Core `python -m pytest` | 392 passed on both versions from a clean export of the stage. In an earlier run of the same tests on 3.15, `test_installer.py::test_repair_with_a_missing_environment_backs_up_before_replacing_tools` failed once with `PermissionError: [WinError 5]` when the test itself renamed the `.venv` an install had just created; it passed three times when rerun alone and in the final run. The test and the installer are unchanged since 0.2.0, so it is recorded as a flaky test, not fixed. New: `test_submissions.py` (11), `test_document_review.py` (6), wording review cases in `test_studio.py` and `test_studio_api.py`. |
| Opportunity Discovery, Academic Planning | Only their dependency on student-workspace 0.4 changed; both suites passed on both versions. |
| Static checks and frontend | Ruff lint and format and mypy passed on both versions. TypeScript check, Vitest (18 passed) and the production build passed on Node 24. |
| Failure cases (tests) | An interrupted submission (the rename into place fails) leaves no folder and the record unchanged; a folder renamed into place before the record was updated is reported as interrupted; a changed or missing submitted file, or a missing submission folder, is reported. A junction in place of `submissions/` is refused and nothing is written outside. Restoring a full backup puts back submitted files byte for byte, including a submitted SQLite file, and their hashes still match. Damaged or text-less PDFs are refused with a message; a scanned PDF is marked unreadable and can't be sent for comments. Submitted files download as attachments and only from a submission folder. A comment quoting a passage that was edited is outdated; one quoting a passage that was never there is flagged. |
| Fresh install | From a locally built setup ZIP on each Python version: Student Workspace 0.4.0, Opportunity Discovery 0.3.1 and Academic Planning 0.3.4 installed, `check` exited 0, the app's PDF viewer included. |
| Upgrade | The workspace made with the 0.3.0 app (an application, resumes) updated to 0.4.0 with a backup and `check` exit 0. Its `application.json`, written by 0.3.0 without `submissions`, read with no problems, and a submission was recorded on it. A second update reported it already current. |
| Done when, in the app (Chromium, the 0.4.0 `serve` on a new synthetic workspace) | Saved a Studio Agent handoff request, wrote a synthetic answer as the agent, and reviewed it from the application page: changed words highlighted, a citation the agent wasn't given flagged, an uncited suggestion flagged; Use selected the wording in the version and Reject added nothing. Reviewed an essay: a 20-word limit was reported, a review request was saved, two suggestions were accepted as `essay-rev1.md` and `essay-rev2.md` in the request's `revisions/`, and the original's SHA-256 was unchanged. Downloaded the resume PDF from Studio (the browser's download path), then recorded a submission with the resume, the revised essay and a pasted answer; the status became Submitted. Edited the resume's bullet in Studio afterward: every submitted file, including `resume.pdf` and `resume-structure.json`, still matched its SHA-256, `application submissions` exited 0, and the page showed "copies unchanged". The downloaded PDF and the frozen copy had the same hash. A PDF previewed in the page, and the Studio resume's review showed its PDF checks. No console errors or warnings. |

Not verified: GitHub CI; the native save dialog (downloads were driven through the fallback); a screen reader. Web links in documents are checked for form only, by design. The copy of a real workspace was not upgraded again for 0.4.0: this stage has no database migration and only adds an optional field to `application.json`.

## 0.3.0: shared application record and Opportunities in the app (checked 2026-12-01, native Windows 11, Python 3.14.10 and 3.15.2)

Adds `applications.py` (one `application.json` per application folder),
`agent_requests.py` (one `requests/` folder), the resume drive (Studio migration
0003), each tool's section in the app (`web/tool_routes.py`), and the
Applications, Resumes and Opportunities screens. The old Opportunity Discovery
dashboard is removed.

| Check | Result |
| --- | --- |
| Core `python -m pytest` | 373 passed on both versions, from a clean export of the stage. New: `test_application_records.py` (49 cases), `test_app_routes.py` (15) and `test_agent_requests.py` (45, which replaces `test_applications.py`). |
| Opportunity Discovery, Academic Planning | See their VALIDATION.md; both passed on both versions. |
| Static checks and frontend | Ruff lint and format and mypy passed on both versions. TypeScript check, Vitest (15 passed) and the production build passed on Node 24. |
| Failure cases (tests) | Damaged `application.json` (truncated, empty, a list, bad bytes, unknown schema, fields edited into nonsense) is listed as a problem, refused by every change and never rewritten. Two folders with one ID are both listed and every change refuses until the student keeps one; the other keeps its files, gets a new ID and is archived. A junction to outside or inside the workspace is reported and never followed or written through, for application folders, `requests/` and single requests; a symlinked record is refused. An interrupted write leaves the previous record; an interrupted start or forget can be repeated. Eight concurrent starts for one opportunity make one application; 24 concurrent status changes lose none; a process killed while holding the write lock doesn't block the next one. A broken or old tool shows its error in its own section while applications still work; tool routes pass the same Host, session, Origin and header checks. |
| Migration from a 0.2.0 Studio database | A database made by 0.2.0's migrations keeps every resume, named after its folder (`applications/labs/acme` becomes `labs/acme`), with pins, posting text and bullets, and passes `PRAGMA foreign_key_check`; exported files are not moved. A migration that fails partway leaves the 0.2.0 database as it was. In the app: the workspace made with the 0.2.0 app below was upgraded with the 0.3.0 setup, and its three resumes opened with their content. |
| Fresh install | From a locally built setup ZIP on each Python version: all parts installed, `check` exited 0, `requests/` created, no `Open Dashboard.cmd`. |
| Upgrades | The workspace made with the 0.2.0 app (three resumes, an export) upgraded with exit 0 and its generated dashboard launcher removed. The copy of a real workspace that had been upgraded to 0.2.0 upgraded to 0.3.0 in 187 s: its Studio database migrated to version 3, the board read with no application problems, and the real scheduled task was unchanged. `check` reported stale for the copy's old collection and for Academic Planning outputs, which a changed generator makes stale after any update until `academic-planning build` runs. The copy was deleted. |
| Done when, in the app (Chromium, the installed 0.3.0 `serve`, a fresh and the upgraded workspace) | Added a posting by link (a public page), by pasted text and by an image; all three appeared under Saved, marked as added. Started an application from one; set Submitted on the application page and it moved to Waiting on the board; set Interview or Offered with the board's status control and the application page showed it, and an offer stayed under Saved. Reused one resume version on two applications (a new one in the fresh workspace, a migrated 0.2.0 one in the upgraded workspace), forgot one application, and the other application and the resume, with the same bullets, stayed. No console errors. |
| Old dashboard parity | Before removing it, the 0.2.0 dashboard and the 0.3.0 app ran side by side on the same synthetic demo board. Every view (Home, Active, Waiting, Dismissed, History, Explore), the unreviewed filter and a search listed the same items. Each dashboard action was then done in the app: Done with a reason, Restore, Delete, Wait and Resume, an agent request with its status, the status control (now the application's), Forget Completely after typing FORGET, the Explore detail, filters and paging. `tests/test_web.py` in Opportunity Discovery covers the same list. The parity run found two gaps, now fixed: Explore had no count in its tab, and a request made on the board before the application existed didn't show on the application page. |

Not verified: GitHub CI; adding a posting from a live job site (the five supported sites are tested with synthetic fixtures through the same code; the live check used a public page); the native save dialog for downloads (Chromium under automation, and the fallback download, were not driven); a screen reader.

## 0.2.0: one app (checked 2026-12-01, native Windows 11, Python 3.14.10 and 3.15.2)

Setup installs every part, Academic Planning creates no records until first use,
students see one app version, and the release script requires it to be the core's.

| Check | Result |
| --- | --- |
| Core `python -m pytest` | 299 passed on both versions, from a clean export of the stage (one Starlette test-client deprecation warning each). The installer tests were rerun after the rollback fix below. |
| Opportunity Discovery, Academic Planning | `pytest -m "not live"` passed with 88% coverage and `opdisc audit .` found nothing, on both versions; Academic Planning's unittest suite passed on both |
| Static checks | Ruff lint and format and mypy passed for the core, the release scripts and Opportunity Discovery on both versions |
| Frontend | TypeScript check, Vitest (10 passed) and the production build passed on Node 24 |
| Fresh install | From a locally built `Student-Tools-Setup.zip` (`build_release.py --local-archives`), on each Python version: all three parts installed, `check` exited 0, `knowledge/academics/` was not created, and no option was on. |
| First launch and résumés | In the fresh 3.15 install, driven in Chromium through the installed `serve`: created a blank résumé, imported a Jake-style LaTeX file (the preview drew), pinned it, edited a bullet, exported it, and copied the pinned version into a new résumé; the picker listed it under pinned starting points and the copy kept the edit. |
| First open from several processes | 25 rounds of 8 processes opening a new workspace's Studio at the same moment: no errors. The existing 12-thread test also passed. The WAL retry now also treats extended busy codes (such as `SQLITE_BUSY_RECOVERY`) as busy. |
| Upgrade from 2026.11.1, on a copy of a real workspace | The copy (its SQLite databases copied with the backup API) had its tool list cleared, so no recorded daily-collection option could reach it, and got a clean 2026.11.1 install. Updating with the new setup: the backup took 112 s (3.14) and 107 s (3.15) and was 583 MB; the whole update took 193 s and 177 s. Afterwards every personal file was byte-identical, the collection database had the same row counts, the real scheduled task was unchanged, a second update said "Already current", and the app opened with all sections. The copies were deleted. |
| Forced upgrade failure | On the same copy, an update whose Opportunity Discovery setup fails restored the previous tools: same versions, the old CLI, `check` as before, every personal file unchanged. It left an empty `tools/.previous-*` folder; setup now removes it when everything in it was put back, and the installer test checks that. |

`check` reported `stale` on the copy before and after, because its collection
is more than three days old; that is the copy's state, not the update's.

Not verified: GitHub CI, the visible setup wizard on a real desktop (the wizard
tests drive its pages in a hidden Tk window), and the 2026.11.1 updater's own
`update` command against this build (it installs only the tools a workspace
already has; the docs say to run it twice or use `Install.cmd`).

## 0.2.0 in progress: résumé starting points (native Windows)

- The full core pytest suite passed on Python 3.14.10 and 3.15.2 (297 tests
  each, with a Starlette test-client deprecation warning on each run). Ruff
  lint and format, mypy on both versions, and the release-script checks passed.
- Studio regression tests exercise concurrent opens of a workspace with the
  previous database schema, pin persistence and removal, export status after
  pinning, and new versions and application copies starting unpinned.
- Copying a résumé and importing one from LaTeX are each one transaction.
  Regression tests cover a copy from a missing source, a copy that fails on its
  last insert, and imports with a link missing `https://` or an overlong bullet.
  Each leaves the résumés and shared library as they were and can be retried.
  A copy keeps bullet order, visibility, custom wording and raw Typst. Blank,
  imported and copied résumés are refused before saving when the application
  folder is a junction pointing outside the workspace.
- Checked by hand in temporary workspaces on Python 3.14: concurrent copies or
  imports to one folder give one complete résumé and duplicate-folder errors,
  concurrent imports to different folders share one set of library entries, and
  killing the process during an import saves nothing.
- Twelve simultaneous first opens of a fresh Studio database succeeded in a
  Windows regression test. Each connection saw WAL mode and both migrations.
  An additional Python 3.14 run passed 240 opens across 20 fresh databases.
- Frontend TypeScript, Vitest (10 passed), and the production build passed on
  Node 24. The picker test checks that pinned versions appear first while the
  application list still opens the latest version.

## 0.2.0 in progress: context, changes and search (checked 2026-11-29 and 2026-11-30, native Windows 11, Python 3.15.2 and 3.14.10)

Adds `context`, `find`, `change` and `autosave` ([docs/context.md](docs/context.md)).

| Check | Result |
| --- | --- |
| Core `python -m pytest` (November 30) | 289 passed on both versions. Each run emitted a Starlette test-client deprecation warning. |
| Opportunity Discovery, Academic Planning | 578 and 106 passed on both versions |
| Static checks (November 30) | Core Ruff lint, format and mypy passed. Release scripts passed Ruff lint and format. |
| Cross-tool flow (`test_workspace_flow.py`, real commands, one process per step) | passed on a fresh and an existing 0.1-style workspace: a tentative plan marks an overlapping role and keeps it; an exclusion applies only after confirmation and can be cancelled and undone; an outdated confirmation saves nothing |
| Review regressions (November 30) | Search removes deleted text from current and upgraded cache files. Damaged change records produce a warning without hiding other changes. Confirming a damaged record fails. |
| Reader walkthrough (November 30) | The documented PowerShell commands installed and registered all three source packages in a fresh demo and ran the documented lookups. Search shows skipped files with reasons, including textless PDFs, and refreshes older indexes. |
| Installer repair and rollback (November 30) | Real installer tests covered a missing environment, rollback of tools and metadata on check exit 1, successful installation on stale exit 2, and protection of same-version Git checkouts. In a separate disposable 2026.11.1 install, the source installer repaired a missing launcher and preserved a synthetic note whose backup entry and checksum were verified. |
| Contract audit (November 30) | Regression cases cover malformed tool records and release metadata, explicit approval, exact record IDs with competing aliases, same-size content edits with preserved timestamps, and retained installer recovery files. The native Tk test verified that normal window close leaves an active install running. A fresh CLI probe verified that a denial leaves a proposal pending and an explicit Yes applies it. |
| Frontend checks (November 30) | Clean Node 24 install, TypeScript check, nine tests and production build passed. |
| Prior concurrency check | The retained log shows a passing run of the 10-test subset for simultaneous searches and confirmations. Earlier repeats were recorded in the same overwritten log. |
| Prior deliberate faults | The initial tests detected 47 of 51 single-rule mutations across the three packages. Tests added in response brought the rerun to 50 of 51. The remaining mutation removed one of two checks that a tool owns a path. |
| Search benchmark ([docs/benchmarks.md](../../docs/benchmarks.md#search-benchmark)) | The public keyword baseline on Python 3.15.2 found 6 of 16 development paraphrases and 4 of 24 held-out paraphrases in the first five results. A rerun of the held-out test after the content-hash change again found 4 of 24. The historical private and embedding runs were not repeated. |
| A real workspace, read-only | First index about 6 s, later searches about 0.27 s; every file size and timestamp unchanged |
| Local test release (`--local-archives --no-frontend-build`) | fresh install, and an update of a published 2026.11.1 workspace with its own updater: `check` exit 0, the commands above worked, personal files and custom `WORKSPACE.md` text unchanged |

A separate pre-PR smoke test packaged the fresh frontend build with the three
tools. In a disposable Windows workspace, installation from the setup ZIP
succeeded, `check` exited 0, and `context` and `find` ran from the installed CLI.

Not verified: whether agents follow the new `WORKSPACE.md` instructions in real
chats (what counts as a plan, waiting for a reply), and rewording by an agent that
has not seen the notes. GitHub CI has not run. The app has no editor for plans or rules.

## 0.2.0 in progress: pdf.js 6.2.108 (checked 2026-12-01, native Windows 11, Node 24, headless Chrome)

- Clean `npm ci`, TypeScript, Vitest (9 passed) and the production build passed.
  `npm audit` no longer lists pdf.js; the Vitest and tinypool advisories, which
  affect development only, remain.
- The preview was compared with 5.7.284 against the real server at 1536x864. The
  three templates and a two-page resume were pixel-identical. Double-clicking a
  bullet, editing it and pressing Enter redrew the page. Repeated setting and
  window changes left no PDF workers running, and the console showed no errors.
- Reserving scrollbar space fixed the width oscillation seen at 1400x913.
  At 1400x913, 1440x900 and 900x900, the preview drew one page, held a stable
  width and had no horizontal overflow. The browser checks used Chrome.

## 0.2.0 in progress: Phase 1 PR (checked 2026-11-25, native Windows 11, Python 3.15.2)

The reader walkthrough covered the released setup, running Studio from source,
starting a resume, exporting it, and finding the update and recovery guides.

- Fresh editable install and `serve` in a disposable workspace served the app
  through its launch link. A blank resume previewed, exported and passed
  `resume verify`.
- Frontend clean install, type check, Vitest (9 passed) and production build
  passed. Ruff lint, Ruff format and mypy passed for the core, along with the
  release-script Ruff checks.
- Core pytest passed 177 tests in the full run. The missing-interface test
  still expected the old wording. After it was updated to check the two recovery
  instructions, all 18 server tests passed on rerun.
- Opportunity Discovery's Windows CI checks passed. Academic Planning passed
  all 89 tests.
- The local release build included the Studio assets, templates, migrations
  and updated installer. The archive checksums matched the manifest.
- Public-repo readiness and reader-experience reviews checked the proposed
  files for private or generated material and verified the linked reader path.
- PR #2's original CI run passed both Windows jobs and the frontend job.
  The Python runtime matrix now targets Windows. Opportunity Discovery's
  mypy check passed locally on Windows with Python 3.14 and 3.15 and runs on
  both Windows CI jobs. The frontend build still runs on Ubuntu.

## 0.2.0 in progress: Application Studio (checked 2026-11-22, native Windows 11, Python 3.15.2 and 3.14.10)

The local app (`serve`, or `Open Student Workspace.cmd`) now has a React
interface and the resume studio: resumes stored in SQLite, typeset with Typst
in three templates, edited directly with a live, clickable preview, exported as
`.typ` + `.pdf`, with screening checks and file-based agent handoffs.

| Check | Result |
| --- | --- |
| Core `python -m pytest` | 177 passed on 3.15 and 3.14 (studio store, rendering, export, import, checks, handoff, API, server). One warning: Starlette deprecates `httpx` for its test client |
| Opportunity Discovery, Academic Planning | 498 passed, 89 OK on both versions |
| `ruff check`, `ruff format --check`, `mypy` (core and `scripts/`) | clean |
| Front end: `tsc`, Vitest, `vite build` | clean; 8 tests passed; built into the core package |
| Benchmark (`scripts/benchmark_studio.py`, see [docs/benchmarks.md](../../docs/benchmarks.md)) | 15 structural edits, 0 AI turns, about 21–27 ms per edit including the new preview; exported PDF reproduced byte for byte from its source; parse check ok; flat time and memory over 300 edits |
| Real resume (a one-page LaTeX resume, in a scratch workspace) | imported with all 442 words intact; one page; export verified |
| Browser (built-in, Windows) | sign-in link, Home, studio; double-click a bullet on the PDF, edit, Enter: preview updated in 18 ms; screening checks; "edited since export" badge; tablet width without sideways scrolling |
| Local test release (`build_release.py --local-archives`, with `npm ci` and the build) | core ZIP contains the interface, templates and migrations. Fresh install from the new setup ZIP and an update of a published 2026.11.1 workspace with its own CLI: `check` exit 0, launcher created, the installed app served the interface, imported, previewed, exported, and `resume verify` matched |
| Backup | includes `studio.sqlite3`; integrity ok |

Manual checks pending: the wizard's **Open Student Workspace** button and a
handoff round trip with a real agent (tested with a simulated response).

## 0.2.0 in progress: local app server (checked 2026-11-22, native Windows 11, Python 3.15.2 and 3.14.10)

`student-workspace serve` starts a FastAPI server on 127.0.0.1 with Host,
session-cookie and Origin checks; `/api/sections` and `/api/workspace` are the
first routes. The React interface is not built yet.

| Check | Result |
| --- | --- |
| `python -m pytest` | 132 passed on 3.15 and 3.14 (18 new server tests). One warning: Starlette deprecates `httpx` for its test client |
| `ruff check`, `ruff format --check`, `mypy` | clean |
| Real run (`serve --no-browser --port 8766` on a workspace with both tools) | without the cookie 401; launch link 303 to `/`; sections listed all five; `/api/workspace` reported all three tools ok in 1.9 s; a spoofed Host got 400 |
| Dependency wheels | fastapi 0.165, starlette 1.10, pydantic 2.14 (`pydantic-core` has cp314 and cp315 Windows wheels), uvicorn 0.54; nothing compiles at install |

## 0.2.0 in progress: one repository (checked 2026-11-20, native Windows 11, Python 3.15.2 and 3.14.10)

The core moved to `packages/student-workspace/`, and Opportunity Discovery
and Academic Planning were imported with their history into `packages/`.
Versions are now 0.2.0, 0.2.3 and 0.3.2; both tools require
`student-workspace>=0.2,<0.3`. One CI workflow tests all packages, and
`scripts/build_release.py` zips each package from the release tag.

| Check | Result |
| --- | --- |
| Core: `python -m pytest`; `ruff check`, `ruff format --check`, `mypy` (including `scripts/`) | 114 passed on 3.15 and 3.14; clean |
| Opportunity Discovery: `pytest -m "not live"`; ruff; mypy; `opdisc audit .` | 498 passed on 3.15 and 3.14; clean; audit 0 errors, 0 warnings |
| Academic Planning: `unittest discover` | 89 tests OK on 3.15 and 3.14 |
| Local test release (`build_release.py --local-archives`) | fresh install of all three from the new setup ZIP: `check` exit 0. Update of a workspace installed from the published 2026.11.1, run with its own 0.1.1 CLI: all three updated, backup taken, personal file kept, `check` exit 0, and a repeat `update` reported "Already current" |
| Published-mode archives (`git archive <ref>:packages/<name>`) | one top-level folder per ZIP, with the manifest at its root |

Fixed while checking: `test_installer.py` reused one archive path for two test
releases with the same core version, so the checksum of the first could go
stale when the second was written a second later. Each test release now has its
own folder.

Not verified yet: GitHub CI for the combined repository (nothing is pushed),
and the visible wizard clicked through by hand for 0.2.0.

## 0.1.1

Version 0.1.1, checked 2026-11-17 on native Windows 11 with Python 3.15.2.

0.1.1 changes: `Install.cmd` explains how to extract the ZIP when it is run
without the other setup files; a tool's setup option is greyed out until the
tool is chosen; `update` does nothing when everything is already current (use
`--reinstall` to repair); setup keeps the three most recent automatic backups;
`snapshot list` says when there are none; the release script writes release
notes with a direct setup link.

| Check | Result |
| --- | --- |
| `python -m pytest` | 114 passed (includes real venv/pip installs and the Windows `Install.cmd` and `setup.ps1` checks) |
| `ruff check`, `ruff format --check`, `mypy` | clean |
| GitHub CI (0.1.0) | Windows 3.14 and 3.15, Ubuntu 3.15 passed |
| Published release 2026.11.0 (0.1.0 with Opportunity Discovery 0.2.1 and Academic Planning 0.3.0) | downloaded from GitHub into disposable folders: Student Workspace alone, with each tool, with both, and tools added one at a time to an existing workspace; checksums matched and `check` exited 0 each time; personal files unchanged; backup, restore, handoff and `update` commands from the docs worked |
| Visible wizard, clicked through by hand | 2026.11.0 with Academic Planning, and a local 0.1.1 test release with Opportunity Discovery: every page, install and Finished page with "Workspace check: current"; daily collection unchecked and greyed out until Opportunity Discovery is chosen |
| Local 0.1.1 test release (`build_release.py --local-archives`) | upgraded workspaces installed from 2026.11.0, and fresh installs of every combination: `check` exit 0, one summary line per tool; a repeat `update` reported "Already current"; three automatic backups kept |
| Backups | SQLite copied through the backup API (WAL contents included, sidecars excluded); restore drops stale journals; `tools/` excluded |

Not verified yet: Linux, and Python installation through winget on a computer
without Python (the prompt and refusal paths are tested with a stub).
