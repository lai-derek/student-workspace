import { useCallback, useEffect, useState } from "react";
import { api, type WorkspaceStatus } from "../api";
import { ConnectCard, RecentAiWork, useAiSettings } from "../AiConnection";
import { Badge, Button, Card, ErrorNote } from "../kit";
import { setPreferences, usePreferences, type UiPreferences } from "../shell/prefs";
import WebSearchSettings from "./WebSearchSettings";
import WorkspaceSettings from "./WorkspaceSettings";

/** Every setting in one place: what the student is likely to change first, upkeep folded at the end. */
export default function SettingsPage() {
  const { prefs, error } = usePreferences();
  const ai = useAiSettings();
  const choose = (theme: UiPreferences["theme"]) => void setPreferences({ theme });
  return (
    <div className="narrow-page">
      <h1>Settings</h1>
      <ErrorNote error={error ?? ai.error} />
      <ConnectCard {...ai} />
      <WebSearchSettings />
      <WorkspaceSettings advanced={<><RecentAiWork /><WorkspaceCheck /></>}>
        <Card title="Appearance">
          <fieldset className="row plain-fieldset">
            <legend className="sr-only">Theme</legend>
            {(["system", "light", "dark"] as const).map((theme) => (
              <label key={theme} className="check">
                <input type="radio" name="theme" checked={prefs.theme === theme} onChange={() => choose(theme)} />
                {theme === "system" ? "Same as Windows" : theme === "light" ? "Light" : "Dark"}
              </label>
            ))}
          </fieldset>
        </Card>
      </WorkspaceSettings>
    </div>
  );
}

/** Whether the workspace's files are in order. Runs when opened, since it takes a few seconds. */
function WorkspaceCheck() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<WorkspaceStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    api.workspace().then(setStatus, (e: Error) => setError(e.message)).finally(() => setLoading(false));
  }, []);
  useEffect(() => { if (open) load(); }, [open, load]);
  const problems = status ? [...status.findings, ...status.tools.filter((tool) => tool.status !== "ok").flatMap((tool) => tool.detail)] : [];
  return (
    <details className="settings-fold" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Workspace folder and check</summary>
      <div className="section-body">
        <ErrorNote error={error} />
        {status && <p className="small muted">Version {status.version} · {status.root}</p>}
        {loading ? <p className="muted">Checking your files…</p> : status && (
          <>
            {status.status === "error" ? <p><Badge tone="error">Problem found</Badge></p>
              : problems.length ? <p>Your files are fine. Worth knowing:</p> : <p>Everything is in order.</p>}
            {problems.length > 0 && <ul className="small">{problems.map((text) => <li key={text}>{text.replace(/\*\*/g, "")}</li>)}</ul>}
            <Button size="small" onClick={load}>Check again</Button>
          </>
        )}
      </div>
    </details>
  );
}
