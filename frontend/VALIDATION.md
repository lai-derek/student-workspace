# Validation: frontend

Check results for changes to the React app, as the owner asked for the 1.0.0 rehearsal fixes.
jsdom tests don't verify layout, theme or WebView2 behavior.

## 2026-12-28: Claude and Gemini API keys (1.0.1)

| Command | Result |
| --- | --- |
| `npm run typecheck` | No errors |
| `npm test` | 46 files, 339 tests passed (was 332) |
| `npm run build` | Built; the existing note about the 1 MB chunk |

The AI card connects and removes each key, choosing a connection switches to it with its own model, and
a workspace whose saved connection is gone can choose a model of the one that's left. Its layout in the
installed app wasn't checked.

## 2026-12-23: Find rehearsal follow-up

Run from `frontend/`.

| Command | Result |
| --- | --- |
| `npm run typecheck` | No errors |
| `npm test` | 37 files, 256 tests passed (was 250) |
| `npm run build` | Built; the existing note about the 1 MB chunk |

- **B. Status bar AI state.** The footer read a model choice only Settings or the Assistant had
  loaded, so a cold launch into Opportunities said "AI not connected" while an AI review worked.
  It now loads the shared state itself, reads it again when the window regains focus, and says
  "AI: checking…" while loading, "AI status unavailable" when the read fails, "AI: choose a
  model" when a connection needs one, and "AI not connected" only when there is no connection.
  New `shell/StatusBar.test.tsx` (4): a cold launch into Opportunities with a connected model;
  checking while loading; needs a model, not connected and unreadable told apart; a connection
  change and a window focus refresh the footer.
- **A.** Cards name the hiring board as a source ("via Greenhouse").
- **C.** New test in `finder/FindStage2.test.tsx`: an unnamed search shows its whole request, a
  custom name stays, a very long request shows its start with "Show the whole request"
  (`aria-expanded`), and weekly runs are off.
- **D.** New test in `finder/FindStage2.test.tsx`: two earlier results with different totals and
  lists, a legacy round with only its review (no total, list labeled as everything found so far),
  and Back to the latest, each restoring its own count.

### Not verified (needs Windows)

- The footer on a real cold launch from the Start menu, and after connecting or disconnecting
  in the installed app.
- Long saved search names and the earlier results row at 800×600 in light and dark mode in
  WebView2.

## 2026-12-22 (later): Stage 2

| Command | Result |
| --- | --- |
| `npm run typecheck` | No errors |
| `npm test` | 36 files, 250 tests passed |
| `npm run build` | Built; the existing note about the 1 MB chunk |

New tests: `finder/FindStage2.test.tsx` (companies worth emailing and Add to Outreach; a
follow-up with its reply and the earlier result one click away; saving a search, turning on its
weekly run and seeing only new roles; reading, correcting and clearing learned choices; skills
across recent searches with the roles behind each count).

### Not verified (needs Windows)

- The follow-up box, saved searches, companies and choices panels at 800×600 in light and dark
  mode in WebView2.

## 2026-12-22: Stage 1, AI-led Find

Run from `frontend/`.

| Command | Result |
| --- | --- |
| `npm run typecheck` | No errors |
| `npm test` | 35 files, 245 tests passed |
| `npm run build` | Built; the existing note about the 1 MB chunk |

New or changed tests: `finder/FindPanel.test.tsx` (the notice above Find, chips labeled read by
AI or set by you with Reset, Also wants, the question, the verdict, the "Agree with your
request" fallback) and `finder/FindResult.test.tsx` (posting age and the over-a-month mark,
"Posting date unknown" with first seen, dismiss with and without a reason, Clear reason).
`pages/Home.test.tsx`: the pause test holds progress at "pausing" before it shows paused, which
fixes a timing failure seen on Windows CI.

### Not verified (needs Windows)

- The Find panel, chips and dismiss reasons at 800×600 in light and dark mode in WebView2.

## 2026-12-21 (later): follow-ups on the same branch

| Command | Result |
| --- | --- |
| `npm run typecheck` | No errors |
| `npm test` | 35 files, 241 tests passed |
| `npm run build` | Built; the existing note about the 1 MB chunk |

New or changed tests: `pages/Applications.test.tsx` (the role-link and more forms use the
themed inset card, with no fixed light background) and a case in `studio/AssistantPanel.test.tsx`
(added library items are logged with how many bullets came along).

### Not verified (needs Windows)

- The two Applications forms in dark mode in WebView2.

## 2026-12-21: 1.0.0 rehearsal fixes (branch `claude/1.0.0-rehearsal-fixes`)

Environment: cloud Linux, Node 22, `npm ci` from the lockfile. Run from `frontend/`.

| Command | Result |
| --- | --- |
| `npm run typecheck` | No errors |
| `npm test` | 35 files, 240 tests passed (7bfff40: 30 files, 218 tests) |
| `npm run build` | Built; the existing note about the 1 MB chunk |

New or changed tests: `shell/TopBar.test.tsx` (Back on the first page, sidebar and wrapping
rules), `finder/FindResult.test.tsx` (matches, also worth a look, the no-AI line and warning,
Start application for a new role, a double click, an already saved role, an existing
application, and a start that fails after the save), `finder/FindPanel.test.tsx` (no preflight,
one question), `pages/WebSearchSettings.test.tsx`, `pages/ChangeView.test.tsx`,
`studio/PdfPreview.test.tsx`, and cases in `AssistantPanel.test.tsx`, `ApplicationPage.test.tsx`,
`DraftApplication.test.tsx`, `AppliedChanges.test.tsx`, `Reviews.test.tsx` and `Resumes.test.tsx`.

### Not verified (needs Windows)

- The sidebar and button rows at about 800×600 and narrower, collapsed and expanded, light and
  dark, on each main page.
- Alt+Left and the mouse back button on the app's first page in WebView2.
- Dark mode on Résumés, the preview frame, and the selected-bullet highlight with real pdf.js.
- An installed-app pass of Find and the Résumé Assistant.
