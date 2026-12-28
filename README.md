# Student Workspace

A Windows app that helps students find opportunities beyond the boards they
already know, see why each one fits, and choose which skills to explore. It
collects postings from about 250 public job boards and program pages, can search
the web for related companies when you turn that on, and shows the source and
date behind every opening, match and gap. It also keeps resumes and applications
in one private folder and uses AI to tailor resumes, draft answers and fill in
application forms. Before anything is submitted, it checks every field on the
live form against the answers the student approved.

Your files stay on your computer. AI is optional: sign in with ChatGPT or use an
OpenAI, Claude or Gemini API key in the app, or open the folder in your own AI agent, such as
Claude Code or Codex.

## Get started

If there is no published installer for the version in this checkout, clone the
repository or extract its source ZIP and follow
[Run from source](docs/development.md#run-from-source). The instructions create an
empty temporary workspace and open the app in your browser.

### Install a published version

Follow these steps if a [published release](https://github.com/lai-derek/student-workspace/releases)
has an installer for the version you want.

1. Download that release's `Student-Workspace_<version>_x64-setup.exe` and run it.
2. The installer isn't code-signed yet, so Windows may say it protected your
   PC. Choose **More info**, then **Run anyway**.
3. Setup installs for your account only, with no administrator prompt, and
   opens the app. Choose **Create a workspace** (default
   `Documents\Student Workspace`) or open a workspace created with 0.6.0 or later.

Workspaces created before 0.6.0 are unsupported. If you have one, create a new
workspace and move your files into it.

**Requirements:** Windows 10 or 11. Everything else is included. Filling in
application forms uses Google Chrome, or Microsoft Edge if Chrome isn't
installed.

## Use it

To launch the desktop app, open **Student Workspace** from the Start menu.
It opens your last workspace. **Workspace → Open workspace…** switches to
another.

- **Opportunities:** internships, research positions, programs and events. **Find** answers a plain request,
  **For you** has new roles that fit you, and **All roles** has everything collected. Press **Start application** on any of them.
- **Applications:** each application's status, deadline, posting, résumé,
  answers and a copy of what you sent, as a list or a board.
  Open [Interview Prep](packages/student-workspace/docs/applications.md#interview-prep)
  from a submission to practice with its saved résumé.
- **Résumés:** import the résumé you have or start a new one, edit it beside the
  preview and download a PDF. **Use as a starting point for AI** marks the versions the
  AI tailors from.
- **Assistant:** a chat that knows your workspace and can use the app for you. Ask a question, or ask it to
  find roles, edit a résumé, update an application or save a detail.
- **Profile and Settings:** the details that fill in forms for you, your AI
  connection, web search and the daily check for new roles.

### Apply with AI

1. In **Assistant**, select **Sign in with ChatGPT** or enter an OpenAI, Claude or Gemini API key.
   Everything works the same with each.
2. Press **Start application** on a role, or paste its link in **Applications**. The app
   reads the posting and the form, tailors your résumé, fills in what Profile already
   knows and drafts the other answers.
3. Answer what's left, read the rest, since the AI can be wrong, then confirm it.
4. Select **Open and fill in the form**. The app fills the form in its own browser
   window and checks every field against what you confirmed.
5. On Greenhouse job forms, select **Submit application**. On other sites,
   click Submit yourself, then confirm in the app that the site accepted it.

You sign in to sites, solve CAPTCHAs and check agreement boxes yourself. The app
also leaves personal questions such as T-shirt size, travel and demographics to
you. If a form asks for a Social Security number or similar, the app gives you a
copy sheet and you submit on your own.

### Find roles and companies

In **Opportunities → Find**, describe what you want, such as hands-on summer engineering
work near Los Angeles at smaller companies. The AI searches what's collected, and the web if
you add an Exa key in **Settings**, checks when the best ones were posted and whether they're
still open, and says why each fits. Ask a follow-up to change the picks. **Skills in these
results** shows the skills that recur in those roles, with how many roles each comes
from; **Track skill** keeps one in your private **Skills to explore** list. Finds from
Google, Handshake, Wellfound or Work at a Startup can be added to the same list by hand.
See [Finding roles and companies](packages/opportunity-discovery/docs/FINDING.md).

### Show your project's evidence

In **Résumés**, open a project entry's **GitHub evidence**, name its public repository
and choose a few Markdown files, such as the README or benchmarks. The app pins them to
a commit, lists each stated result with its line, and marks whether it was measured,
simulated, a target or an experiment. Approve, correct or reject each one: only approved
claims, with their caveats, are offered when tailoring a résumé to a posting. Private
notes on your part in the project never leave your workspace. **Check for changes**
holds back claims whose documents changed until you look at them again.

### Find opportunities on Home

Home shortlists fresh leads using local screening and your watched companies.
See deadlines and follow-ups, save a lead, dismiss it or start an application.
**All roles** in Opportunities has the full collection. You can watch a company in **Opportunities → Outreach** before
it has an opening.

### Find opportunities with AI

In **Assistant**, attach your résumé or describe what you want, and ask it to set up your opportunity profile. Then, in **Opportunities**, choose **⋯ → Pick again with AI**. The assistant screens collected leads, checks a batch on official pages and proposes picks for **Opportunities**. Each pick links to its Assistant run, where you can review it or undo the run.

### Track outreach

In **Opportunities → Outreach**, add a company and a contact, then choose the
contact under **Email draft**. **Save draft** keeps the subject and message in
your workspace. **Open in Gmail** passes the recipient, subject and message in
a browser URL that may remain in browser history. Review and send in Gmail, or
use **Open in mail client** or **Copy draft**.

After sending, choose **Record as sent…**, check the date and details, then
choose **Record message** to add it to **Contact history**. A newly recorded sent
message defaults to a follow-up 14 days after its date unless you choose another
date. Older history entries leave the current status and follow-up in place.

### Use your own agent

You can also use Claude Code, Codex or another agent for opportunity recommendations. In **Settings → Advanced**, select **Set up** under **Use this folder with Claude Code or Codex**, which adds `WORKSPACE.md` and the files agents read. Then open your workspace folder in your agent and ask it to read `WORKSPACE.md`, and to find internships. See [Set up your profile and first recommendations](packages/opportunity-discovery/docs/AI_SETUP.md) for both routes.

## How it works

- **A desktop app:** a small Tauri window around a Python (FastAPI) server on
  127.0.0.1 with a React and TypeScript interface, built from two packages
  joined through entry points. The app brings its own Python.
- **AI with limited reach:** the model that reads posting pages gets no tools or
  personal data, and the agent that drafts answers never sees the page. The
  Assistant uses the app through its own API, but can't confirm or send an
  application, and asks before it deletes anything.
- **Verified form filling:** the approved answers and files are bound by a hash,
  and the app rereads every field on the live form before Submit. Any
  difference blocks it.
- **Tested on Windows:** about 1,650 tests run in CI on Python 3.14 and 3.15.

[Architecture](ARCHITECTURE.md) explains the design, and
[benchmarks](docs/benchmarks.md) has the measurements.

## Privacy

Your files stay in your workspace folder, and the app has no analytics. Nothing
goes to an AI service until you connect one: OpenAI, Anthropic (Claude) or Google
(Gemini). Only the one you choose gets anything. A run you start may send your request,
the posting, application questions, résumé content, relevant notes and drafts.
An Assistant chat sends the conversation, files you attach, an overview of your
workspace and what it reads there to answer you. The **Assistant** page lists
this before you connect. With a free Gemini key, Google may use what the app sends to
improve its products, and people may read it; a key with billing turned on stops that.

Automatic opportunity evaluation defaults on after successful manual or
scheduled collection. It sends public posting excerpts and selected screening
preferences for shortlisted opportunities. It can use ChatGPT plan limits or
incur API charges. **Settings** has the switch and daily limit.

Personal details such as your phone number and address are encrypted for your
Windows account. The AI sees placeholders such as `{{phone}}`, and the app fills
in the real values. The app doesn't store Social Security, ID or bank numbers,
passwords, or medical information.

Backups are ordinary ZIP files with your private files in them. See
[backup and recovery](packages/student-workspace/docs/recovery.md).

Web search is off until you turn it on with your own Exa key, and only generic interest,
role and place words are sent; check Exa's pricing first. GitHub evidence reads only the
public files you choose, without signing in, and sends nothing about you.

## Known limitations

- Live web search quality is unverified: the tests use recorded and synthetic pages, and
  how many real employers it finds hasn't been measured.
- Pages that show postings only through script are read as unknown; there is no browser
  fallback for web search.
- Skill counts cover a small list of unambiguous skills and only roles whose own posting
  states requirements.
- Reusing an answer you wrote for one employer in another employer's application isn't
  offered; common facts such as your name and links are reused as before.
- Scanned résumés and images aren't read; paste the text instead.

## Update

By default, the desktop app checks on launch if it has never checked or at
least 24 hours have passed since the last check. Use **Updates → Check for updates**
to check now, or turn off **Check for updates automatically** in the same menu.
The app installs an update only when you select **Install**.

Updates replace the program. When the updated app opens a workspace that needs
a data migration, it backs up the workspace first and restores the backup if the
workspace check finds a new error. To go back a version, run an older installer.
If the workspace data is too new, the older app refuses to open it and offers the
pre-migration backup when available. Restoring it saves a copy of the current
workspace first, then replaces matching files with their pre-migration copies.

## Uninstall

Uninstall **Student Workspace** in Windows Settings → Apps. This removes the
program only: your workspace, sign-in and settings stay. If you want your
ChatGPT sign-in revoked, select **Disconnect ChatGPT** in **Assistant** first
(and **Remove key** for each API key you saved).

## Help

- [Applications guide](packages/student-workspace/docs/applications.md):
  submissions, reviews and agent requests.
- [Troubleshooting](packages/student-workspace/docs/troubleshooting.md).
- [Backup and recovery](packages/student-workspace/docs/recovery.md).
- [Opportunity Discovery](packages/opportunity-discovery).

## Development

[Development](docs/development.md) covers running from source, the repository
layout and design notes. Code is [MIT licensed](LICENSE).
