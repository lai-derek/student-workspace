import { Card, ErrorNote } from "../kit";
import { setPreferences, usePreferences, type UiPreferences } from "../shell/prefs";
import WebSearchSettings from "./WebSearchSettings";
import WorkspaceSettings from "./WorkspaceSettings";

/** Settings: appearance here; collection, privacy and diagnostics as the workspace settings. */
export default function SettingsPage() {
  const { prefs, error } = usePreferences();
  const choose = (theme: UiPreferences["theme"]) => void setPreferences({ theme });
  return (
    <>
      <h1>Settings</h1>
      <ErrorNote error={error} />
      <Card title="Appearance">
        <fieldset className="row" style={{ border: 0, padding: 0, margin: 0 }}>
          <legend className="field-label">Theme</legend>
          {(["system", "light", "dark"] as const).map((theme) => (
            <label key={theme} className="row">
              <input type="radio" name="theme" checked={prefs.theme === theme} onChange={() => choose(theme)} />
              {theme === "system" ? "System (follows Windows)" : theme === "light" ? "Light" : "Dark"}
            </label>
          ))}
        </fieldset>
        <p className="small muted">Résumé pages stay white in every theme, as they print.</p>
      </Card>
      <WebSearchSettings />
      <WorkspaceSettings />
    </>
  );
}
