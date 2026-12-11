import { useEffect, useState } from "react";
import { api, type DailyCollection } from "../api";
import { Button, Card, ErrorNote } from "../kit";

/** Settings kept with the workspace: files for outside AI agents and daily collection. */
export default function WorkspaceSettings() {
  const [agentFiles, setAgentFiles] = useState<boolean | null>(null);
  const [daily, setDaily] = useState<DailyCollection | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [collects, setCollects] = useState(false);

  useEffect(() => {
    const fail = (e: Error) => setError(e.message);
    api.workspaceSettings().then((s) => setAgentFiles(s.agent_files), fail);
    api.sections().then((sections) => {
      if (!sections.some((section) => section.id === "opportunities" && !section.error)) return;
      setCollects(true);
      api.dailyCollection().then(setDaily, fail);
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
    </Card>
  );
}
