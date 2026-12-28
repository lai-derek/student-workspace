import { useEffect, useState, type ReactNode } from "react";
import { home, homeWindows, type HomeSettings, type HomeWindow } from "../opportunities/homeClient";
import { api, type DailyCollection, type DiagnosticsStatus } from "../api";
import { Button, Card, ErrorNote, Field } from "../kit";
import { useOnSectionReturn } from "../sectionVisibility";

function formatDiagnosticsSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Settings kept with the workspace: opportunities, applications, and the rarely needed ones. */
export default function WorkspaceSettings({ children, advanced }: { children?: ReactNode; advanced?: ReactNode }) {
  const [agentFiles, setAgentFiles] = useState<boolean | null>(null);
  const [autoPrepare, setAutoPrepare] = useState<boolean | null>(null);
  const [daily, setDaily] = useState<DailyCollection | null>(null);
  const [diagnostics, setDiagnostics] = useState<DiagnosticsStatus | null>(null);
  const [diagNotice, setDiagNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [collects, setCollects] = useState(false);
  const [kept, setKept] = useState<HomeSettings | null>(null);
  const [draft, setDraft] = useState<HomeSettings | null>(null);

  useEffect(() => {
    const fail = (e: Error) => setError(e.message);
    api.workspaceSettings().then((s) => setAgentFiles(s.agent_files), fail);
    api.preparationSettings().then(
      (s) => setAutoPrepare(s.auto_prepare),
      (e: unknown) => {
        if (e instanceof TypeError && /URL/i.test(e.message)) return;
        setError(e instanceof Error ? e.message : "Could not load preparation settings.");
      },
    );
    api.diagnostics().then(setDiagnostics, fail);
    api.sections().then((sections) => {
      if (!sections.some((section) => section.id === "opportunities" && !section.error)) return;
      setCollects(true);
      api.dailyCollection().then(setDaily, fail);
      home.settings().then((value) => { setKept(value); setDraft(value); }, fail);
    }, fail);
  }, []);

  // Diagnostics grow as applications are worked on elsewhere. The settings
  // themselves change only here, and unsaved edits stay.
  useOnSectionReturn(() => {
    api.diagnostics().then(setDiagnostics, (e: Error) => setError(e.message));
  });

  const run = (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    action()
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };

  // Each setting saves as it's changed; a number is saved once typed, brought into range, and an emptied one returns.
  const change = (typed: HomeSettings, save = true) => {
    const within = (value: number, max: number, before: number) => value ? Math.min(max, Math.max(1, Math.round(value))) : before;
    const next = !save || !kept ? typed : {
      ...typed,
      daily_cap: within(typed.daily_cap, 50, kept.daily_cap),
      shortlist_count: within(typed.shortlist_count, 20, kept.shortlist_count),
    };
    setDraft(next);
    if (!save || JSON.stringify(next) === JSON.stringify(kept)) return;
    run(() => home.saveSettings(next).then((value) => { setKept(value); setDraft(value); }));
  };

  return (
    <>
      <ErrorNote error={error} />
      {collects && (
        <Card title="Opportunities">
          <label className="check">
            <input
              type="checkbox"
              checked={daily?.enabled ?? false}
              disabled={busy || daily === null}
              onChange={(event) => {
                const enabled = event.target.checked;
                run(() => api.setDailyCollection(enabled).then(setDaily));
              }}
            />
            Look for new opportunities every day at 7:30
          </label>
          {daily?.other_workspace && (
            <p className="muted small">
              This is on for another workspace ({daily.other_workspace}). Turning it on here moves it to this one.
            </p>
          )}
          {draft && (
            <>
              <label className="check">
                <input type="checkbox" checked={draft.auto_evaluate} disabled={busy}
                  onChange={(event) => change({ ...draft, auto_evaluate: event.target.checked })} />
                Let AI pick the ones that fit me
              </label>
              <details className="settings-fold">
                <summary>Limits</summary>
                <div className="home-settings-fields">
                  <Field label="AI checks per day" hint="Up to 50. Each Find counts as one.">
                    <input type="number" min={1} max={50} value={draft.daily_cap || ""}
                      onChange={(event) => change({ ...draft, daily_cap: Number(event.target.value) }, false)}
                      onBlur={() => change(draft)} />
                  </Field>
                  <Field label="How many to show on Home" hint="Up to 20.">
                    <input type="number" min={1} max={20} value={draft.shortlist_count || ""}
                      onChange={(event) => change({ ...draft, shortlist_count: Number(event.target.value) }, false)}
                      onBlur={() => change(draft)} />
                  </Field>
                  <Field label="Show roles found in the last">
                    <select value={draft.freshness} disabled={busy}
                      onChange={(event) => change({ ...draft, freshness: event.target.value as HomeWindow })}>
                      {Object.entries(homeWindows).map(([key, label]) => (
                        <option key={key} value={key}>{key === "visit" ? "since I last looked" : label}</option>
                      ))}
                    </select>
                  </Field>
                </div>
              </details>
            </>
          )}
        </Card>
      )}
      <Card title="Applications">
        <label className="check">
          <input
            type="checkbox"
            checked={autoPrepare ?? false}
            disabled={busy || autoPrepare === null}
            onChange={(event) => {
              const enabled = event.target.checked;
              run(() => api.setPreparationSettings(enabled).then((next) => setAutoPrepare(next.auto_prepare)));
            }}
          />
          Prepare each new application with AI
        </label>
        <p className="small muted">A tailored résumé, the documents it asks for and form answers. Nothing is sent without your review.</p>
      </Card>
      {children}
      <details className="card section">
        <summary className="disclosure-summary">Advanced</summary>
        <div className="section-body">
          <h3>Use this folder with Claude Code or Codex</h3>
          {agentFiles ? <p className="small muted">Set up. The app keeps the instruction files current.</p> : (
            <>
              <p className="small muted">Adds instruction files (WORKSPACE.md, AGENTS.md, CLAUDE.md) so an outside AI agent knows how to work here.</p>
              <Button size="small" disabled={busy || agentFiles === null}
                onClick={() => run(() => api.setUpAgentFiles().then((s) => setAgentFiles(s.agent_files)))}>Set up</Button>
            </>
          )}
          <h3 style={{ marginTop: 16 }}>Troubleshooting log</h3>
          <label className="check">
            <input
              type="checkbox"
              checked={diagnostics?.enabled ?? false}
              disabled={busy || diagnostics === null}
              onChange={(event) => {
                const enabled = event.target.checked;
                setDiagNotice(null);
                run(() => api.setDiagnostics(enabled).then(setDiagnostics));
              }}
            />
            Keep a log of what the app does with my applications
          </label>
          <p className="small muted">
            Stays on this computer for {diagnostics?.retention_days ?? 7} days, without your answers or personal details.
            {diagnostics && diagnostics.total_bytes > 0 && ` ${formatDiagnosticsSize(diagnostics.total_bytes)} so far.`}
          </p>
          {diagnostics && diagnostics.total_bytes > 0 && (
            <Button
              size="small"
              disabled={busy}
              onClick={() => run(() => api.clearDiagnostics().then((cleared) => {
                setDiagnostics(cleared);
                setDiagNotice("Log cleared.");
              }))}
            >
              Clear log
            </Button>
          )}
          {diagNotice && <span className="small" role="status">{diagNotice}</span>}
          {advanced}
        </div>
      </details>
    </>
  );
}
