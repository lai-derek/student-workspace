# Applications

Each application is a folder in `applications/` with a record of its status,
deadline, posting, next action and resume. Everything else in the folder is
yours. Open **Applications** in the app to see them.

## Start an application

- **Start application** on an opportunity creates the folder and a copy of the
  posting, and sets the status to In progress. If the folder name is
  taken, it gets a number.
- **New application** is for something that isn't in Opportunities.
- **I already applied** records an application you sent before, on the date
  you give.
- **Add existing folder** turns a folder you already have into an application.

An opportunity has one open application at a time. After one is archived,
withdrawn or rejected, you can start another; the old one stays in the history.
Changes in Opportunities never change an application: if the posting changes or
the opportunity closes, the application shows a note, and your own deadline stays.

## The application page

The page has four tabs, and the status is at the top right:

- **Apply** has what AI prepared, the résumé, the answers and the last check
  before sending. Finished parts are folded.
- **Posting** has the posting's text. Replace it here if the app read it wrong.
- **Files** has the application's files, what you sent and the notes on a
  document. **Open folder** opens the folder in File Explorer.
- **Details** has the deadline, your own next step, and archive and delete.

- **Status** can be Not started, In progress, Submitted, Interview (with an
  optional date), Offered, Rejected or Withdrawn, in any order.
- **Résumé** links the application to one version of a résumé: the one AI
  tailored, a copy, or one you already have. Later edits to that version change
  it for every application that uses it, and the editor says which ones.
- **Archive** hides an application and can be undone. **Forget Completely**
  deletes the folder, its submissions and the agent requests only it uses after
  you type `FORGET`. It never deletes a resume.

If the record file is damaged, the app shows the error and leaves the file
alone.

## Prepare and submit with AI

Connect AI in **Assistant** first. A new application is then prepared on its own
(turn this off in **Settings**); for another one, select **Prepare application**.
Each step can also be done alone under **Do a step by hand**.

1. **Read the form.** The app sends the
   form scout from the application's saved link. If the link is a job listing, the
   scout reads the listing, opens the application, and maps
   every step: each question, whether it is required, its choices and limits, the
   uploads it asks for and the consent boxes. On each page the AI says what the page is, which
   fields are the application's and what each button does, and the app checks that before it acts
   (without AI, the app goes by the usual names of buttons). If the job is gone, it says so.
   The scout never answers a question or submits: to reach the next step of
   a multi-step form it types obviously fake values that are blocked from leaving
   the browser, and it uploads only your starting résumé (also to a site's
   "autofill from résumé"). It never types a password. If the site asks you to
   sign in, create an account or pass a check, the résumé is still tailored and
   the form waits for you: do it in the browser window the app left open, then
   select **Continue**. A site that saves each step is mapped as far as the scout
   can go without sending anything, and the package says so. You can also
   select **Open to sign in**, sign in in the window that opens, then **Scan the
   open form**. The AI sees the page's text and the names of its fields and buttons, never your
   sign-in, your answers or your personal details while scouting.
2. **Tailor your résumé.** The AI starts from a version you marked as a starting
   point and tailors the whole résumé for the posting—selecting
   and reordering sections, adapting coursework, skills, and technology lines,
   and proposing grounded bullets or experiences from your workspace—while two
   separate AI readers critique it. The result is a new version; your original
   is unchanged, each change can be undone, and claims to check are marked.
   **Suggested résumé wording** on the page holds what needs your choice.
3. **Draft the answers.** What **Profile** holds is filled in, the AI drafts the
   rest, and **Needs your input** lists what only you can answer. Use **Draft with
   AI** for a cover letter or essay; each save is a new revision.
4. **Check and send.** Look over the files and answers, then select **Confirm:
   this is what I want to send**. **Attach PDF of** saves the linked or tailored resume version as a
   PDF in the application folder. **Which file is the résumé** shows which
   attachment is your resume; the app picks the Studio PDF or the file in the
   form's resume field, and you can change it. Saving checks word limits and
   file sizes. If you change anything after confirming, confirm again.
5. **Fill the form.** **Open and fill in the form** fills the form and compares every
   field with what you confirmed. Any difference is listed and blocks
   submitting. Fix it in the window, then select **Check the form again**.
   A form that took a click on Apply or several steps to reach is filled by
   replaying the scout's route in the window: the app opens the listing,
   presses the same Apply controls, then fills each step, compares it with the
   package and presses the form's own Next only if everything matches. The page
   shows which step it is on, and it stops at the first difference or a control
   it can't find. It never presses the final Submit; on a form with several
   steps it stops there, and you click it yourself. If a step shows a sign-in,
   a CAPTCHA or a cookie choice, make it yourself, then recheck: the app goes
   on from the step it is on. Once your answers are in the window, nothing can
   be sent from it, a sign-in included: select **Open to sign in**, sign in
   there, then open and fill the form again. A site that saves each step
   receives your answers when the app presses Next, so the package says so in
   plain words before you confirm it. Without that sentence the app stops at
   that step and sends nothing. With it, the app sends only the one request
   that Next causes, to the form's own site, and only if it holds nothing but
   answers and files from your package for the steps so far, plus hidden values
   unchanged since the site served them, such as its security token. Otherwise
   it stops and you continue yourself: your next click on one of the form's
   buttons takes over.
6. **Submit.** On Greenhouse job forms, select **Submit application**. On
   other sites, click Submit yourself in the window. The app records the
   application when the site says it received it. If the site doesn't say so,
   select **The site received my application**.

You give some answers yourself in the form window: agreement boxes such as a
code of conduct, T-shirt size, travel, demographic questions and other people's
contact details. If a CAPTCHA appears, solve it in the window. If a site
reloads and brings back older answers, the app fills them in again and tells
you which.

When a form asks for a Social Security number or similar, the app doesn't fill
it. A copy sheet lists each question with your answer and
the files to attach. Submit in your own browser, then tick **I submitted this
application myself** and record it.

The AI's work waits for your confirmation. In **Assistant** you can let
low-stakes changes, such as notes and new drafts, save automatically. Each run
has a review page with **Undo these changes**.

## Troubleshoot an application

In **Settings → Advanced**, turn on **Keep a log of what the app does with my
applications** before you start. On the application page or **Prepare application**, select
**Copy details for a bug report**. Paste the timeline into a text editor to review it
before sharing. Include what you expected and which step went wrong.

The timeline can include filtered instructions you gave the AI for that
application, run references, retries and errors. Form answer edits are counted
without recording their values. General AI chats are excluded. The workspace
can also keep filtered copies of replaced document and résumé drafts locally
under `.student-workspace/diagnostics/`. Review any excerpts you share.

Recording is off by default. Turning it off stops new entries. Existing logs
expire after seven days, with cleanup at startup and periodically while the app
is open. The workspace keeps up to 100 MB of diagnostics and excludes them
from backups. **Clear log** removes them sooner. Copies you paste
elsewhere are outside this cleanup.

## Record a submission

Submitting through the app records the submission for you. For one you sent
some other way, open **Files** and select **Record something I sent myself**. It saves a copy of what you sent
in the application's `submissions/` folder and sets the status to Submitted:

- the resume PDF from the linked version, so you don't need to export it first;
- for a resume made elsewhere, its PDF and text, which you check before saving;
- any files from the application folder, and answers you paste.

A recorded submission never changes. To correct it or add a second one, record
another. The page warns if a recorded file later changes or goes missing.

## Interview Prep

On the application page, find the submission under **Files → What you sent** and select
**Practice this résumé**. It opens in **From memory** using that submission’s
saved résumé. Recall the Studio section and entry names or the saved PDF lines,
then reveal them to check the order. Your attempt stays in the dialog.

For AI follow-up questions and a debrief, connect an AI provider in **Assistant**
and open **Guided practice**. Review the archived excerpts before you select
**Start guided practice**. Guided requests send excerpts, your walkthrough and
the practice questions and answers so far to the AI service of your chosen
connection. The app skips recognized private details and keeps no transcript.
Leave private details out of what you type.

After revealing your recall attempt, choose **Add a private note**. In a guided
debrief, choose **Save to private notes** beside a suggestion. Select **Save private
note** to keep it in your workspace. Reopen **Private notes** to review it.

Older submissions may lack a saved outline or text. Scanned PDFs may have no
readable text, and saved PDF lines may lose columns and formatting. When
practice is unavailable, open the saved PDF from the submission’s file list
if it’s available. Existing notes are still accessible through **Private notes**
or **Review practice notes** if the archive becomes unavailable.

## Reviews

### Résumé wording

**Suggested résumé wording** shows each suggestion beside the original, with the evidence
the agent cited and whether it would make the resume longer than one page.
**Use** saves the wording in this version, **Save for later** keeps it without
using it, and **No** leaves the wording as it is. Nothing is saved until you choose.

### Documents

**Review** on a file or on the linked resume shows:

1. **Changes** compared with another file, revision or resume version.
2. **Automatic checks:** length limits you enter, headings with nothing under
   them, placeholder text such as TODO or `[Your Name]`, and broken links. For a
   resume, it also runs the PDF checks.
3. **Comments** from the AI on unclear claims, weak evidence, generic writing, or
   answers that miss the prompt. A comment on a passage you've since edited is
   marked outdated.

Accepting a suggestion saves a new revision; the original never changes. For
Word and PDF files, the app copies the suggested text for you to paste.
Scanned PDFs can't be reviewed.

## Agent requests

An agent request is a folder in `requests/` with instructions for your own AI
agent, in a file called `HANDOFF.md`. Opportunities, the application page,
**Agent handoff** and **Review** create them. Ask your agent to follow
`HANDOFF.md`. It saves drafts in the request's `drafts/` folder, and the result
appears in the app.

## Command line

These commands are mostly for your AI agent. Run them in PowerShell from your
workspace folder after setting two variables:

```powershell
$workspace = (Get-Location).Path
$sw = { & "$env:LOCALAPPDATA\Student Workspace\App\python\python.exe" -m student_workspace.cli @args }
```

`$sw` runs the app's command line with the app's own Python. If you installed
the app somewhere else, use `python\python.exe` in that folder.

Applications and submissions:

```powershell
& $sw application list $workspace
& $sw application start $workspace --title "Example research program" --link https://example.org/apply
& $sw application status $workspace APPLICATION_ID submitted --student-said "I submitted it today"
& $sw application next-action $workspace APPLICATION_ID "Email the coordinator" --date 2027-01-09
& $sw application resume $workspace APPLICATION_ID VERSION_ID
& $sw application submit $workspace APPLICATION_ID --student-said "I sent it today" --resume-version VERSION_ID --file applications/example/essay.md
& $sw application submissions $workspace APPLICATION_ID
& $sw resume export $workspace VERSION_ID PATH
```

Wording review:

```powershell
& $sw resume review $workspace REQUEST_PATH
& $sw resume choose $workspace REQUEST_PATH KEY use
```

Agent requests. The kind is `resume`, `cover-letter`, `essay`, `short-answer`,
`application-notes`, `interview-prep` or `other`. Use `--url` instead of
`--application` for a request about a link, which is saved but not opened.

```powershell
& $sw apply request $workspace short-answer "Draft answers using my supplied prompts and evidence." --application APPLICATION_ID
& $sw apply check $workspace requests/REQUEST_ID
```

`apply check` changes nothing. It confirms that the response is complete, its
drafts exist, its evidence points to files in `sources/` or `knowledge/` or to
web pages, Markdown links work, and drafts fit any length limits. It exits 0
when everything passes and 1 on errors. A cited file that changed since the
request gives a warning. It checks structure only; review the content yourself.

To check length limits, save each answer as its own UTF-8 text file and add
`checks.json` to the request folder, with paths relative to that folder:

```json
{
  "schema_version": "1.0",
  "fields": [
    {"path": "drafts/answer.txt", "max_words": 150, "max_characters": 1000}
  ],
  "custom": {}
}
```

Words are counted between spaces, and characters include line breaks. Portals
sometimes count differently, so confirm with the portal's own counter.

Record formats: [application](../schemas/application.schema.json),
[submission](../schemas/submission.schema.json),
[document comments](../schemas/document-comments.schema.json),
[field checks](../schemas/application-checks.schema.json),
[check report](../schemas/application-check-report.schema.json). Change records
only through these commands.
