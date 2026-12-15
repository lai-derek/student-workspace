import { useEffect, useState } from "react";
import { Link } from "react-router";
import { home, homeWindows, type HomeSettings, type HomeWindow } from "../opportunities/homeClient";
import { api, type DailyCollection } from "../api";
import { Button, Card, ErrorNote, Field } from "../kit";

/** Settings kept with the workspace: files for outside AI agents and daily collection. */
export default function WorkspaceSettings() {
  const [agentFiles, setAgentFiles] = useState<boolean | null>(null);
  const [daily, setDaily] = useState<DailyCollection | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [collects, setCollects] = useState(false);
  const [opportunitySettings, setOpportunitySettings] = useState<HomeSettings | null>(null);
  const [draft, setDraft] = useState<HomeSettings | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    const fail = (e: Error) => setError(e.message);
    api.workspaceSettings().then((s) => setAgentFiles(s.agent_files), fail);
    api.sections().then((sections) => {
      if (!sections.some((section) => section.id === "opportunities" && !section.error)) return;
      setCollects(true);
      api.dailyCollection().then(setDaily, fail);
      home.settings().then((value) => { setOpportunitySettings(value); setDraft(value); }, fail);
    }, fail);
  }, []);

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
          <label>
            <input type="checkbox" checked={draft.auto_evaluate}
              onChange={(event) => { setSaved(false); setDraft({ ...draft, auto_evaluate: event.target.checked }); }}
            />{" "}Automatically evaluate shortlisted opportunities
          </label>
          <div className="home-settings-fields">
            <Field label="Daily AI evaluation cap" hint="Distinct candidates, counted by local calendar day.">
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
    </Card>
    </div>
  );
}
