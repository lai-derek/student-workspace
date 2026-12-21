import { useEffect, useState, type FormEvent } from "react";
import { finder, type Settings } from "../finder/client";
import { Button, Card, ErrorNote, Field } from "../kit";

/**
 * Settings → Web search: the Exa key, with Test and Remove, and the one explanation of what web
 * search sends. The key is saved on this device outside the workspace, the way the AI connection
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
      setNote("Key saved on this device. Find uses it from the next search.");
    });
  };

  return (
    <section id="web-search">
      <Card title="Web search">
        <p className="small">
          {settings?.explanation ??
            "When you press Find, web search sends Exa only short generic searches built from the fields, never your name, contact details, résumé or your own words."}
        </p>
        {settings?.key_source === "environment" && (
          <p className="small muted">An Exa key is set in the EXA_API_KEY environment variable, and it's used instead of a saved key.</p>
        )}
        {settings?.key_source === "settings" && <p className="small">An Exa key is saved on this device.</p>}
        {settings && !settings.configured && <p className="small muted">No Exa key yet, so Find searches only what's collected.</p>}
        <form onSubmit={save} className="row">
          <Field label={settings?.key_source === "settings" ? "Replace the Exa API key" : "Exa API key"}>
            <input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
          </Field>
          <Button type="submit" size="small" variant="primary" disabled={busy || !key.trim()}>Save key</Button>
        </form>
        <div className="row">
          <Button size="small" disabled={busy || !settings?.configured} onClick={() => void act(async () => setNote((await finder.testKey()).message))}>
            Test
          </Button>
          <Button
            size="small"
            variant="ghost"
            disabled={busy || settings?.key_source !== "settings"}
            onClick={() => void act(async () => {
              setSettings(await finder.removeKey());
              setNote("Key removed from this device.");
            })}
          >
            Remove
          </Button>
          {settings?.configured && (
            <label className="small">
              <input
                type="checkbox"
                checked={settings.external_search}
                disabled={busy}
                onChange={(e) => {
                  const on = e.target.checked;
                  void act(async () => setSettings(await finder.setExternal(on)));
                }}
              />{" "}
              Use web search in Find
            </label>
          )}
        </div>
        {note && <p className="small" role="status">{note}</p>}
        <p className="small muted">{settings?.price_note}</p>
        <ErrorNote error={error} onClose={() => setError(null)} />
      </Card>
    </section>
  );
}
