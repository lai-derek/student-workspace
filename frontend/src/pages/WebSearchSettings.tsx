import { useEffect, useState, type FormEvent } from "react";
import { finder, type Settings } from "../finder/client";
import { Button, Card, ErrorNote, Field } from "../kit";

/**
 * Settings → Web search: the Exa key, with Test and Remove, and what web search sends. The key is saved on this device outside the workspace, the way the AI connection
 * is, and is used from the next Find on. EXA_API_KEY, when set, overrides it.
 */
export default function WebSearchSettings() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    finder.settings(controller.signal).then(setSettings, (e) => setError((e as Error).message));
    return () => controller.abort();
  }, []);

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const save = (event: FormEvent) => {
    event.preventDefault();
    void act(async () => {
      setSettings(await finder.saveKey(key.trim()));
      setKey("");
      setNote("Key saved on this computer. Find uses it from the next search.");
    });
  };

  return (
    <section id="web-search">
      <Card title="Web search">
        <p className="small muted">
          Lets Find look beyond the job sites the app already checks. It uses Exa, which needs its own key.
        </p>
        {settings?.configured && (
          <>
            <label className="check">
              <input
                type="checkbox"
                checked={settings.external_search}
                disabled={busy}
                onChange={(e) => {
                  const on = e.target.checked;
                  void act(async () => setSettings(await finder.setExternal(on)));
                }}
              />
              Search the web in Find
            </label>
            <div className="row">
              <span className="small muted">{settings.key_source === "environment"
                ? "Using the Exa key set in Windows (EXA_API_KEY)." : "An Exa key is saved on this computer."}</span>
              <Button size="small" disabled={busy} onClick={() => void act(async () => setNote((await finder.testKey()).message))}>Test key</Button>
              {settings.key_source === "settings" && (
                <Button size="small" disabled={busy} onClick={() => void act(async () => {
                  setSettings(await finder.removeKey());
                  setNote("Key removed from this computer.");
                })}>Remove key</Button>
              )}
            </div>
          </>
        )}
        {settings && !settings.configured && (
          <form onSubmit={save} className="row field-row">
            <Field label="Exa API key">
              <input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
            </Field>
            <Button type="submit" variant="primary" disabled={busy || !key.trim()}>Save key</Button>
            <a href="https://dashboard.exa.ai/api-keys" target="_blank" rel="noreferrer">Get a key</a>
          </form>
        )}
        {note && <p className="small" role="status">{note}</p>}
        {settings?.explanation && (
          <details className="small muted">
            <summary>What Exa receives</summary>
            <p>{settings.explanation} {settings.price_note}</p>
          </details>
        )}
        <ErrorNote error={error} onClose={() => setError(null)} />
      </Card>
    </section>
  );
}
