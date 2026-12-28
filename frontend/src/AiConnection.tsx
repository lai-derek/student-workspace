import { useEffect, useState } from "react";
import { Link } from "react-router";
import { request } from "./api";
import { Button, Card, ErrorNote, Field, NoticeList, sentence, words } from "./kit";
import { ModelChooser, refreshModelChoice } from "./modelChoice";
import { useOnSectionReturn, useSectionVisible } from "./sectionVisibility";

export interface AiSettings {
  chatgpt: boolean;
  chatgpt_signed_in: boolean;
  api_key: boolean;
  pending: boolean;
  autosave: boolean;
  notice: string;
  error?: string;
}
interface RecentRun {
  id: string;
  kind: string;
  status: string;
  created_at: string;
}

const get = <T,>(endpoint: string) => request<T>("GET", "/api/ai" + endpoint);
const post = <T,>(endpoint: string, body: unknown = {}) => request<T>("POST", "/api/ai" + endpoint, body);

/** The AI connection, read again when the page is shown and while a sign-in is under way. */
export function useAiSettings() {
  const [settings, setSettings] = useState<AiSettings>();
  const [error, setError] = useState<string | null>(null);
  const visible = useSectionVisible();
  const load = () => get<AiSettings>("/settings").then(setSettings, (reason: Error) => setError(reason.message));
  useEffect(() => { void load(); }, []);
  useOnSectionReturn(() => void load());
  useEffect(() => {
    if (!visible || !settings?.pending) return;
    const timer = window.setInterval(() => void load(), 1200);
    return () => window.clearInterval(timer);
  }, [settings?.pending, visible]);
  // A connection that appears or goes away can change what the next run uses.
  useEffect(() => {
    if (settings) void refreshModelChoice();
  }, [settings?.chatgpt, settings?.api_key]); // eslint-disable-line react-hooks/exhaustive-deps
  return { settings, setSettings, error, connected: !!settings && (settings.chatgpt || settings.api_key) };
}

type Shared = Pick<ReturnType<typeof useAiSettings>, "settings" | "setSettings">;

/** Connect or disconnect AI. What a request may send is shown before connecting. */
export function ConnectCard({ settings, setSettings }: Shared) {
  const [key, setKey] = useState("");
  const [activity, setActivity] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);

  const connected = !!settings && (settings.chatgpt || settings.api_key);

  async function perform(label: string, action: () => Promise<void>) {
    setActivity(label);
    setError(null);
    setStatus("");
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The action could not be completed.");
    } finally {
      setActivity("");
    }
  }
  function signIn() {
    // A browser allows a new tab only during the click. The installed app has no tabs: it refuses the
    // blank one, and opens the real address in the default browser instead.
    const tab = window.open("about:blank", "_blank");
    if (tab) tab.opener = null;
    void perform("Starting sign-in…", async () => {
      try {
        const { url } = await post<{ url: string }>("/sign-in");
        if (tab) tab.location.href = url;
        else window.open(url, "_blank", "noopener");
        setSettings(await get<AiSettings>("/settings"));
      } catch (reason) {
        tab?.close();
        throw reason;
      }
    });
  }
  function disconnect(source: "chatgpt" | "api_key", label: string) {
    void perform(label, async () => {
      const result = await post<{ message: string }>("/disconnect/" + source);
      setSettings(await get<AiSettings>("/settings"));
      setStatus(result.message);
    });
  }

  return (
    <Card title={connected ? "AI" : "Connect AI"}>
      {!connected && (
        <p>
          AI finds roles, tailors résumés and prepares applications for you. Your requests go to OpenAI with what they
          need: the posting, your résumé, drafts, related notes and files you attach. Saved private details are swapped
          for placeholders first. It uses your ChatGPT plan, or an API key that OpenAI bills.
        </p>
      )}
      <ErrorNote error={error ?? settings?.error ?? null} />
      {activity && <p role="status">{activity}</p>}
      {status && <p role="status">{status}</p>}
      <div className="row">
        {settings?.chatgpt ? (
          <>
            <span>Connected with ChatGPT.</span>
            <Button size="small" disabled={!!activity} onClick={() => disconnect("chatgpt", "Disconnecting…")}>Disconnect</Button>
          </>
        ) : settings?.pending ? (
          <>
            <span>Finish signing in with OpenAI in your browser.</span>
            <Button size="small" disabled={!!activity} onClick={signIn}>Open it again</Button>
          </>
        ) : (
          <Button variant={connected ? "secondary" : "primary"} disabled={!settings || !!activity} onClick={signIn}>{settings?.chatgpt_signed_in ? "Use my ChatGPT plan" : "Sign in with ChatGPT"}</Button>
        )}
        {settings?.chatgpt_signed_in && !settings.chatgpt && !settings.pending && (
          <Button size="small" disabled={!!activity} onClick={() => disconnect("chatgpt", "Disconnecting…")}>Disconnect ChatGPT</Button>
        )}
      </div>
      {settings && connected && <ModelChooser connected={{ chatgpt: settings.chatgpt, api_key: settings.api_key }} />}
      {settings && connected && (
        <label className="check">
          <input type="checkbox" checked={settings.autosave} disabled={!!activity}
            onChange={(event) => { const enabled = event.target.checked;
              void perform("Saving…", async () => setSettings(await post<AiSettings>("/autosave", { enabled })));
            }} />
          Save small changes from AI tasks without asking me first
        </label>
      )}
      {settings?.api_key ? (
        <div className="row">
          <span>Connected with an OpenAI API key.</span>
          <Button size="small" disabled={!!activity} onClick={() => disconnect("api_key", "Removing key…")}>Remove key</Button>
        </div>
      ) : (
        <details className="small">
          <summary>Use an OpenAI API key instead</summary>
          <form className="row field-row" onSubmit={(event) => event.preventDefault()}>
            <Field label="OpenAI API key">
              <input type="password" value={key} autoComplete="off" onChange={(event) => setKey(event.target.value)} />
            </Field>
            <Button type="submit" disabled={!key || !!activity} onClick={() => void perform("Connecting…", async () => {
              setSettings(await post<AiSettings>("/connect-key", { key }));
              setKey("");
            })}>Connect key</Button>
          </form>
        </details>
      )}
      <details className="small">
        <summary>Exactly what is sent</summary>
        <NoticeList text={settings?.notice} />
      </details>
    </Card>
  );
}

/** What earlier AI tasks did, for looking back. Shown only once there are some. */
export function RecentAiWork() {
  const [runs, setRuns] = useState<RecentRun[]>([]);
  useEffect(() => { get<RecentRun[]>("/runs").then((list) => setRuns(Array.isArray(list) ? list : []), () => undefined); }, []);
  if (!runs.length) return null;
  return (
    <details className="settings-fold">
      <summary>Recent AI work</summary>
      <ul className="section-body">{runs.map((run) => (
        <li key={run.id}><Link to={"/assistant/runs/" + run.id}>{sentence(words(run.kind)).replace(/\bresume\b/gi, (word) => (word[0] === "R" ? "Résumé" : "résumé"))} · {new Date(run.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</Link>{run.status !== "completed" && ` · ${run.status === "error" ? "failed" : words(run.status)}`}</li>
      ))}</ul>
    </details>
  );
}
