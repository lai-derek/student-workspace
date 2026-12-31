# Student Workspace

Find internships by describing the work you want to do, even if you don’t know which companies to search for.

Student Workspace is a Windows app for tailoring résumés, tracking applications, and practicing for interviews with the exact materials you sent.

[**Windows x64 releases**](https://github.com/lai-derek/student-workspace/releases) · [User guide](docs/guide.md) · [Privacy](docs/guide.md#privacy) · [Run from source](docs/development.md#run-from-source)

## Demo

[![Find small robotics teams near Los Angeles](media/preview.gif)](media/demo.mp4)

[Full walkthrough · 52 seconds](media/demo.mp4) · Interface preview with sample data and scripted AI responses.

## Get started

1. To try the 1.0.1 workflow, [run from source](docs/development.md#run-from-source). For a [published Windows build](docs/guide.md#install), run the installer ending in `_x64-setup.exe` and choose **Create a workspace**.
2. Select **Opportunities → Check for new roles**. While it runs, import your résumé under **Résumés**.
3. For the demo’s AI features, open **Assistant** and sign in with ChatGPT or enter an OpenAI, Claude, or Gemini API key. Review the [privacy notice](docs/guide.md#privacy) before connecting, especially if you use a free Gemini key.
4. In **Opportunities → Find**, try *What summer internships are near LA?* Then ask *Any smaller teams working on robots?*

Local search, résumé editing, and application tracking work without AI. [See what connected features share](docs/guide.md#privacy).

## Find roles and companies

**Find** searches postings from about 250 public sources. Select **Save this search → Run weekly** for new matches. To look beyond those sources, add an Exa API key in **Settings → Web search** and enable **Search the web in Find**.

## Tailor a résumé and track applications

Open a résumé and select **⋯ → Use as a starting point for AI**. Under **GitHub evidence** on a project, review and approve results from its README or benchmarks.

Before choosing **Start application**, check [automatic preparation settings](docs/guide.md#prepare-an-application). Reading a form can upload your starting résumé to the employer before you confirm submission. Open the application’s linked résumé to edit a copy alongside the live PDF.

On the **Applications** board, drag a card from **Submitted** to **Interview**. Enter the date, select **Move**, then open the card and choose **Help me prepare**.

## Architecture and performance

- **Desktop and AI.** A Tauri shell hosts the React and TypeScript frontend. The frontend and AI assistant share a local FastAPI backend. The assistant derives its tools from the OpenAPI schema. The server enforces permissions and supports rollback by run ID.
- **Opportunity discovery.** A concurrent Python pipeline deduplicates postings and tracks changes in SQLite. One [live run](https://github.com/lai-derek/student-workspace/blob/a7da11aab859a2db90de67e57045c755415d7a3b/packages/opportunity-discovery/docs/VALIDATION.md#L39-L41) collected **22,020 listings from 240 sources**. Caching validated results cut median [screening refresh time](docs/benchmarks.md#refresh-with-nothing-changed-2026-12-21) from **149 ms to 7.5 ms** on 5,000 unchanged synthetic postings.
- **Résumé editor.** A separate SQLite database stores reusable entries and résumé versions. Saving an edit and rendering the new Typst PDF preview took a [median of **26.7 ms**](docs/benchmarks.md#results-2026-11-22) across 300 edits to a one-page résumé on Windows 11.

[Architecture](ARCHITECTURE.md) · [Benchmarks](docs/benchmarks.md) · [Development](docs/development.md) · [License](LICENSE)
