# Opportunity Discovery

Internship, research, program and event listings are spread across hundreds of
company job boards and community lists. Opportunity Discovery collects them in
one place, tracks what changed, ranks them against your interests, and lets you
review leads in the Student Workspace app. It's meant for
undergraduate students. Your own AI agent (Claude Code or Codex) builds your
profile and looks into promising leads; collection and ranking run on your
computer.

## Install

Opportunity Discovery is part of the [Student Workspace](https://github.com/lai-derek/student-workspace)
app for Windows. AI recommendations use the app's assistant or your own agent
that can read files, run commands and browse the web.

1. Install the app with `Student-Workspace_<version>_x64-setup.exe` from the
   [latest release](https://github.com/lai-derek/student-workspace/releases/latest)
   and create a workspace.
2. Daily collection at 7:30 a.m. is off until you turn it on in **Workspace**.
3. Follow [set up your profile and first recommendations](docs/AI_SETUP.md).
   The first collection takes about 10 minutes.

The app offers updates itself.

## Use

Open **Student Workspace** from the Start menu and choose
**Opportunities**. **Consider first** shows the opportunities your AI has
reviewed and recommends; **Explore** lets you search every collected lead. Mark
items done or hide them as you go, and use **Add a posting** for one you found
yourself.

To refresh recommendations, send the step 2 prompt from the
[setup guide](docs/AI_SETUP.md) again. To apply, choose **Start application** on
an opportunity; the application opens in **Applications**.

### Track outreach

In **Opportunities → Outreach**, choose **Add company**, save the company, then
choose **Add contact** and save the contact. Under **Email draft**, pick the
recipient, write the message, and choose **Save draft** to keep it in Outreach.
**Open in Gmail** passes the recipient, subject and message in a browser URL
that may remain in browser history. Review and send the message in Gmail. Use
**Open in mail client** for your system mail client or **Copy draft** to paste
it yourself, including when the draft is too long to open in Gmail.

After sending, choose **Record as sent…**, check the date and details, and choose
**Record message** to add it to **Contact history**. A newly recorded sent
message usually sets a follow-up 14 days after its message date, unless you
enter a different date. To backfill earlier correspondence, enter the original
message date in **Contact history**. Messages older than the latest recorded
message leave the current status and follow-up in place.

## More

- [Collection on Windows](docs/OPERATIONS_WINDOWS.md): where data lives, manual and daily runs.
- [Troubleshooting](docs/TROUBLESHOOTING.md).
- [Review commands](docs/PRIVATE_WORKSPACE_OPERATIONS.md) and [integration contract](docs/INTEGRATION_CONTRACT.md), mostly for your AI agent.
- [Architecture](docs/ARCHITECTURE.md), [data model](docs/DATA_MODEL.md), [adapters](docs/ADAPTERS.md).
- Contributors: read `AGENTS.md`; checks are in the repository's `.github/workflows/ci.yml`.

MIT license; see [LICENSE](LICENSE).
