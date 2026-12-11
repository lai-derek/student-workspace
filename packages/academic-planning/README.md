# Academic Planning

Planning UCLA courses means cross-checking a degree audit, transfer and AP
credit, and each quarter's section times. Academic Planning keeps those records
together in your private student workspace and works with your AI agent (Claude
Code or Codex) to plan terms and build ranked section schedules. It generates an
Excel planner, an advising PDF and a readable academic record. It never enrolls
you or changes MyUCLA on its own.

## Install

Academic Planning is part of the [Student Workspace](https://github.com/lai-derek/student-workspace)
app for Windows. You also need an AI agent that can read files, run commands and
browse the web.

1. Install the app with `Student-Workspace_<version>_x64-setup.exe` from the
   [latest release](https://github.com/lai-derek/student-workspace/releases/latest)
   and create a workspace.
2. In **Workspace**, select **Set up for outside AI agents**. Academic Planning
   creates no records until you first use it.

The app offers updates itself.

## Use

Open your workspace in your AI agent. To start, give it your degree audit (DARS)
and ask it to set up your academic records. It saves the original audit, shows
you what it read and what's unclear, and adds the records only after you've
reviewed them. After that, ask things like "plan winter" or "build me a
schedule".

The generated files are in `artifacts/academic-planning/`:
`Academic-Planner.xlsx`, `Academic-Advising.pdf` and `Current-Academic-Record.md`
(plus `Abroad-Brief.pdf` if you plan study abroad). To see what they look like
first, open the [sample outputs](examples/) made from a fictional student.

More: [record formats](docs/records.md) (mostly for your agent),
[how it fits the workspace](docs/integration.md).

## License

MIT; see [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
