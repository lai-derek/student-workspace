import { useEffect, useState } from "react";
import { Link } from "react-router";
import { home, homeWindows, type HomeSettings, type HomeWindow } from "../opportunities/homeClient";
import { api, type DailyCollection, type DiagnosticsStatus } from "../api";
import { Button, Card, ErrorNote, Field } from "../kit";
import { useOnSectionReturn } from "../sectionVisibility";

function formatDiagnosticsSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Settings kept with the workspace: files for outside AI agents and daily collection. */
export default function WorkspaceSettings() {
  const [agentFiles, setAgentFiles] = useState<boolean | null>(null);
  const [autoPrepare, setAutoPrepare] = useState<boolean | null>(null);
  const [prepNotice, setPrepNotice] = useState<string | null>(null);
  const [daily, setDaily] = useState<DailyCollection | null>(null);
  const [diagnostics, setDiagnostics] = useState<DiagnosticsStatus | null>(null);
  const [diagNotice, setDiagNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [collects, setCollects] = useState(false);
  const [opportunitySettings, setOpportunitySettings] = useState<HomeSettings | null>(null);
  const [draft, setDraft] = useState<HomeSettings | null>(null);
  const [saved, setSaved] = useState(false);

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
      home.settings().then((value) => { setOpportunitySettings(value); setDraft(value); }, fail);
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

  return (
    <div id="settings">
    <Card title="Settings">
      <ErrorNote error={error} />
      <p>
        <strong>Outside AI agents (Claude Code, Codex).</strong>{" "}
        {agentFiles === null
          ? "…"
          : agentFiles
            ? "Set up: WORKSPACE.md tells your agent how to use this workspace, and the app keeps its generated parts current."
            : "Off. Setting up adds WORKSPACE.md, AGENTS.md, CLAUDE.md and skill links to this folder."}
      </p>
      {agentFiles === false && (
        <Button
          disabled={busy}
          onClick={() => run(() => api.setUpAgentFiles().then((s) => setAgentFiles(s.agent_files)))}
        >
          Set up for outside AI agents
        </Button>
      )}
      {collects && (
        <p>
          <label>
            <input
              type="checkbox"
              checked={daily?.enabled ?? false}
              disabled={busy || daily === null}
              onChange={(event) => {
                const enabled = event.target.checked;
                run(() => api.setDailyCollection(enabled).then(setDaily));
              }}
            />{" "}
            Collect new opportunities daily at 7:30 (Windows Task Scheduler)
          </label>
        </p>
      )}
      {collects && daily?.other_workspace && (
        <p className="muted">
          Daily collection is on for another workspace ({daily.other_workspace}). It runs for one workspace
          at a time, so turning it on here moves it to this one.
        </p>
      )}
      {draft && opportunitySettings && (
        <form onSubmit={(event) => {
          event.preventDefault();
          setSaved(false);
          run(() => home.saveSettings(draft).then((value) => {
            setOpportunitySettings(value);
            setDraft(value);
            setSaved(true);
          }));
        }}>
          <h3>Home opportunities</h3>
          <p className="small">
            Automatic evaluation is on by default, including for existing AI connections. After a successful manual
            or scheduled collection, it sends shortlisted public posting excerpts and selected screening preferences
            to OpenAI. This can use ChatGPT plan limits or incur API charges. Collection and local screening work
            without an AI connection.
          </p>
          <p className="small">
            The same switch and daily cap cover Find. When you press Find, the AI reads your request and writes the
            searches, skims what was found, reads the best postings and lists their skills: several AI calls,
            which count once toward the daily cap. Each follow-up and each weekly saved search counts once too.
          </p>
          <label>
            <input type="checkbox" checked={draft.auto_evaluate}
              onChange={(event) => { setSaved(false); setDraft({ ...draft, auto_evaluate: event.target.checked }); }}
            />{" "}Automatically evaluate shortlisted opportunities
          </label>
          <div className="home-settings-fields">
            <Field label="Daily AI evaluation cap" hint="Distinct candidates, plus one for each Find, counted by local calendar day.">
              <input type="number" required min={1} max={50} value={draft.daily_cap || ""}
                onChange={(event) => { setSaved(false); setDraft({ ...draft, daily_cap: Number(event.target.value) }); }} />
            </Field>
            <Field label="Shortlist display count">
              <input type="number" required min={1} max={20} value={draft.shortlist_count || ""}
                onChange={(event) => { setSaved(false); setDraft({ ...draft, shortlist_count: Number(event.target.value) }); }} />
            </Field>
            <Field label="Default freshness">
              <select value={draft.freshness}
                onChange={(event) => { setSaved(false); setDraft({ ...draft, freshness: event.target.value as HomeWindow }); }}>
                {Object.entries(homeWindows).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </Field>
          </div>
          <div className="row home-actions">
            <Button type="submit" disabled={busy || JSON.stringify(draft) === JSON.stringify(opportunitySettings)}>Save Home settings</Button>
            <Link to="/opportunities?view=outreach">Manage watched companies in Outreach</Link>
            {saved && <span role="status">Home settings saved.</span>}
          </div>
        </form>
      )}
      <section style={{ marginTop: 16 }}>
        <h3>Application preparation</h3>
        <p className="small">
          When enabled, starting an application automatically prepares a tailored résumé, requested cover letter draft,
          and form answers once AI is connected. Nothing is confirmed or sent without your review.
        </p>
        <p>
          <label>
            <input
              type="checkbox"
              checked={autoPrepare ?? false}
              disabled={busy || autoPrepare === null}
              onChange={(event) => {
                const enabled = event.target.checked;
                setPrepNotice(null);
                run(() =>
                  api.setPreparationSettings(enabled).then((next) => {
                    setAutoPrepare(next.auto_prepare);
                    setPrepNotice(
                      next.auto_prepare
                        ? "Automatic application preparation enabled."
                        : "Automatic application preparation disabled.",
                    );
                  }),
                );
              }}
            />{" "}
            Automatically prepare new applications
          </label>
        </p>
        {prepNotice && (
          <p className="small" role="status">
            {prepNotice}
          </p>
        )}
      </section>
      <section style={{ marginTop: 16 }}>
        <h3>Local application diagnostics</h3>
        <p className="small">
          Opt-in and off by default. When enabled, Student Workspace records compact local workflow steps,
          answer counts, browser fill/mismatch states, sanitized failure categories, and application-linked AI
          run metadata (plus safe superseded generated drafts) under <code>.student-workspace/diagnostics/</code> so
          you can copy debug context for an application. Personal details, prohibited data, raw form values,
          cookies, credentials, full prompts, and unrelated assistant threads are excluded. All diagnostic records
          automatically expire after {diagnostics?.retention_days ?? 7} days (even when turned off), are capped at{" "}
          {diagnostics?.cap_mb ?? 100} MB per workspace, and are excluded from workspace backups.
        </p>
        <p>
          <label>
            <input
              type="checkbox"
              checked={diagnostics?.enabled ?? false}
              disabled={busy || diagnostics === null}
              onChange={(event) => {
                const enabled = event.target.checked;
                setDiagNotice(null);
                run(() => api.setDiagnostics(enabled).then((next) => {
                  setDiagnostics(next);
                  setDiagNotice(enabled ? "Local diagnostics enabled." : "Local diagnostics disabled.");
                }));
              }}
            />{" "}
            Enable local application diagnostics
          </label>
        </p>
        <div className="row">
          <Button
            size="small"
            disabled={busy || diagnostics === null}
            onClick={() => {
              setDiagNotice(null);
              run(() => api.clearDiagnostics().then((cleared) => {
                setDiagnostics(cleared);
                setDiagNotice(
                  cleared.cleared_apps > 0
                    ? `Cleared diagnostics for ${cleared.cleared_apps} application(s).`
                    : "Diagnostics cleared.",
                );
              }));
            }}
          >
            Clear diagnostics now
          </Button>
          {diagnostics && (
            <span className="small muted">
              {formatDiagnosticsSize(diagnostics.total_bytes)} used across {diagnostics.application_count}{" "}
              application(s)
            </span>
          )}
          {diagNotice && <span className="small" role="status">{diagNotice}</span>}
        </div>
      </section>
    </Card>
    </div>
  );
}
