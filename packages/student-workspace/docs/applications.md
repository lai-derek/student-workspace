# Applications and agent requests

## Applications

One folder below `applications/` is one application. Its `application.json`
records the title, an optional link to an opportunity, the posting copy, the
status and every change to it, the deadline, the next action, and which resume
version it uses. Everything else in the folder is yours. In the app, open
**Applications**; an agent uses the commands below, which call the same
functions. Nothing is submitted for you.

- **Start application** on an opportunity creates the folder, the record and a
  copy of the posting, and sets the status to In progress. It doesn't create a
  resume. If the suggested folder exists, you choose to use it or a numbered one.
- **I already applied** records the application as submitted on the date you give.
- **New application** is for something that isn't on the board.
- **Add existing folder** adds only `application.json` to a folder you already
  have. Folders are never added automatically.
- An opportunity has at most one open application. After one is archived,
  withdrawn or rejected, another can be started; the old one stays in history.
- Any status can follow any other: Not started, In progress, Submitted, Interview
  (with an optional date), Offered, Rejected, Withdrawn.
- **Archive** hides an application and can be undone. **Forget Completely**
  names the folder, its submissions and the requests only it uses, and removes
  them after you type `FORGET`. It never removes a resume or wording you saved.
- If `application.json` is damaged, the app shows the error and never overwrites
  it. If two folders have the same ID, both are shown until you choose which one
  keeps it; the other gets a new ID and is archived.
- Changes on the board never change an application. If the opportunity is marked
  Done, dismissed, closed or a duplicate, or its posting changes, the application
  shows a note. Your own deadline stays, and the app shows when the board's differs.

Open PowerShell in your workspace folder and set two variables:

```powershell
$workspace = (Get-Location).Path
$sw = ".\tools\.venv\Scripts\student-workspace.exe"
```

```powershell
& $sw application list $workspace
& $sw application start $workspace --title "Example research program" --link https://example.org/apply
& $sw application status $workspace APPLICATION_ID submitted --student-said "I submitted it today"
& $sw application next-action $workspace APPLICATION_ID "Email the coordinator" --date 2027-01-09
& $sw application resume $workspace APPLICATION_ID VERSION_ID
```

The [record's format](../schemas/application.schema.json) is published for
reading. Change it only through these commands.

## Resumes

A resume in **Resumes** has its own name and versions and exists whether or not
anything uses it. An application links to one exact version; later versions don't
change what it points to, and one version can serve several applications. The
editor warns when a version is used. **Download** saves a PDF or `.typ` wherever
you choose, and the studio doesn't track the file afterwards. An agent uses
`& $sw resume export $workspace VERSION_ID PATH`.

## Agent requests

A request is a folder in `requests/` with instructions for your AI agent, called
a handoff. It records what it's for (an application, a resume, an opportunity) and
appears wherever that is shown. The agent drafts the material from your saved
documents and notes, and a check confirms that the result is complete.

Opportunity Discovery and the application page create requests, and Application
Studio's **Agent handoff** creates one for a resume section. From PowerShell:

```powershell
& $sw apply request $workspace short-answer "Draft answers using my supplied prompts and evidence." --application APPLICATION_ID
```

- `--url https://example.org/apply` makes a request about a link instead. The
  link is saved for reference only. It is not opened and nothing is checked
  against it.
- The kind of material is one of `resume`, `cover-letter`, `essay`,
  `short-answer`, `application-notes`, `interview-prep` or `other`.

The command prints the path of a new `requests/req_...` folder. Ask your agent to
follow the `HANDOFF.md` inside it. The agent saves drafts in that folder's
`drafts/` (later versions in `revisions/`) and writes `response.json` when it's
done. Requests made by 2026.11.1 and earlier stay inside their application folders; they can
still be checked, but the app doesn't list them.

## Check the result

Use the request path the command printed:

```powershell
& $sw apply check $workspace requests/REQUEST_ID
```

The check makes no changes. It confirms that:
- the response is complete and its drafts exist;
- its evidence points to files below `sources/` or `knowledge/`, or to web
  pages (which aren't opened);
- links between your Markdown files work;
- the drafts fit any length limits.

It exits 0 when everything passes and 1 on errors. If a cited file changed after
the request, you get a warning rather than an error, since your notes can change
over time. The check confirms structure only; you still review the content
yourself.

### Length limits (optional)

To check word or character limits, have each answer saved as its own UTF-8
text file and add `checks.json` to the request folder. Paths are relative to
that folder:

```json
{
  "schema_version": "1.0",
  "fields": [
    {"path": "drafts/answer.txt", "max_words": 150, "max_characters": 1000}
  ],
  "custom": {}
}
```

Words are counted between spaces, and characters include line breaks.
Application portals sometimes count differently, so confirm with the portal's
own counter. Formats: [field checks](../schemas/application-checks.schema.json),
[check report](../schemas/application-check-report.schema.json).
