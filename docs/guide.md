# Student Workspace user guide

[Install](#install) · [Find roles](#find-roles) · [Résumés](#build-a-résumé) · [Applications](#prepare-an-application) · [Interview prep](#prepare-for-an-interview) · [Privacy](#privacy) · [Maintenance](#maintenance)

## Install

For the 1.0.1 workflow, [run from source](development.md#run-from-source) if your release predates 1.0.1. For a published Windows build, download the installer ending in `_x64-setup.exe` from [Releases](https://github.com/lai-derek/student-workspace/releases). Check the version on the release page. Windows may flag the unsigned installer. Verify the download against the release checksum before running it.

- Windows 10 or 11, x64. Setup installs for your Windows account and includes Python.
- Form filling uses Chrome or Microsoft Edge.
- Choose **Create a workspace** for a new folder, or open one created with version 0.6.0 or later. Older formats need a fresh workspace.

Open **Student Workspace** from Start to return to your last folder. Use **Workspace → Open workspace…** to switch folders.

## Find roles

1. Open **Opportunities → Check for new roles**. The first check can take several minutes. Browse **All roles** while you decide what to search for.
2. In **Find**, describe the work, location and timing you want. Check the filters the app picked out. Edit one to keep that choice for later searches.
3. With AI connected, a match explains which parts of your background apply and what you still need to verify. Open the source before relying on a posting date or eligibility requirement. A company under **Companies worth emailing** may have no current opening.
4. Select **Save this search** if you’ll use it again. **Run weekly** is optional. Use **Skills in these results** to see what employers ask for. Tracking a skill keeps it on a learning list without adding it to your experience.

For a new direction, try a follow-up such as “Keep the same location, but show me more roles that involve testing hardware.” With AI off, Find uses the filters it can read locally. For web results, configure an Exa key under **Settings → Web search**.

**Outreach** keeps companies, contacts, drafts and follow-up dates. Review and send messages yourself. Opening a draft in Gmail can put its text and recipient in browser history.

[Search behavior, limits and ranking](../packages/opportunity-discovery/docs/FINDING.md)

## Build a résumé

Choose **Import** or **New résumé → Start from → Import a résumé**. Import a text-based PDF, Word document, Markdown, text or LaTeX file, or paste the text. Scanned documents need transcription first. Check imported dates and links in the editor.

- Mark a version **Use as a starting point for AI**. Tailoring creates a copy for each role. Check which applications use a version before editing it directly.
- To ground a project bullet in its source, open **GitHub evidence** on the project and select public Markdown files. The app records the commit and line for each claim. Check the conditions behind the number, including whether a result was measured or simulated. Correct or approve it before using it. Changed sources require another review.
- Edit the résumé alongside its PDF preview. Export the PDF for sharing or download the Typst source for editing outside the app.

## Prepare an application

**Before starting**, decide whether to allow automatic preparation. With AI connected, new applications can start preparation immediately. Change **Settings → Applications → Prepare each new application with AI** to choose when it starts. Reading a form can upload your starting résumé to the employer’s site, including its autofill service.

1. Select **Start application** on a role or add the posting link in **Applications**. You can also record an application you sent elsewhere.
2. Review the tailored résumé, attachments and draft answers, then complete **Needs your input**. Where **Work with AI** appears, you can discuss a written answer and preview a revision. **Use this answer** puts it into your draft. Use **Do a step by hand** for individual actions. Sign in or complete any human verification in the browser yourself.
3. Confirm the exact package. Changes require another confirmation. **Open and fill in the form** checks the live fields against what you approved. Some employers save a step as you advance. The app identifies that behavior before confirmation.
4. Review any differences. On supported Greenhouse forms you can select **Submit application**. On other sites you make the final submission in the browser. If the app can’t handle a form, finish it manually and record the result.

[Applications, form checks and submissions](../packages/student-workspace/docs/applications.md)

## Prepare for an interview

When a role reaches **Interview**, choose **Help me prepare** for questions based on the posting and what you sent. For a recall exercise, open **Files → What you sent → Practice this résumé**. The saved copy lets you practice even if you’ve since changed your main résumé.

## Privacy

**Local files.** The desktop app stores your workspace on your computer. The app has no analytics. Certain profile values use Windows account encryption. Backups are ordinary ZIP files. Store them somewhere private.

**Connected AI.** You can use the app without a model. In **Assistant**, sign in with ChatGPT or choose **Use an API key instead** for OpenAI, Claude, or Gemini. If you connect more than one, select the one you want under **Connection**. The app uses that provider for AI requests and won’t automatically switch to another one. With a free Gemini key, Google may use what you send to improve its products, and people may review it. Read the notice in the app before connecting. Requests can include conversations, attachments, postings, application questions, résumé text, drafts and relevant workspace information. Review what a feature sends before using it. Keep passwords, identity numbers, medical and payment details out of your workspace.

**Automatic evaluation of new roles.** After you connect AI, automatic evaluation is on by default following successful manual or scheduled collection. It can send public posting excerpts and selected screening preferences, use plan limits or incur API charges. Adjust the switch and daily limit in **Settings**. A saved weekly search is a separate opt-in.

**Other services.** Optional Exa web search sends search terms and can incur charges. GitHub evidence reads the public files you choose. When reading an application form, the app may upload your starting résumé before submission. The chat Assistant cannot confirm or submit an application for you.

**Other agents.** In **Settings → Advanced**, set up the folder for Claude Code or Codex if you want to work in another agent. Its own permissions and data practices apply. [Setup instructions](../packages/opportunity-discovery/docs/AI_SETUP.md)

## Maintenance

The app checks for updates at launch when due. Use **Updates → Check for updates** to check manually. You decide when to install. A data migration backs up your workspace first. Older apps may refuse a newer data format. See [backup and recovery](../packages/student-workspace/docs/recovery.md) before downgrading.

Uninstall through Windows Settings. Removing the program leaves your workspace, sign-in and settings in place. To disconnect, open **Assistant** and choose **Disconnect ChatGPT** or **Remove key** for each API key you saved.

**Known limits.** Web discovery can miss companies, and script-only postings can have unknown status. Skill counts cover only the requirements the app recognizes. Review generated text and confirm deadlines on the original posting.

[Home](../README.md) · [Troubleshooting](../packages/student-workspace/docs/troubleshooting.md) · [Architecture](../ARCHITECTURE.md) · [Development](development.md)
