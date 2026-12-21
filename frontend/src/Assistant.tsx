import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { request } from "./api";
import { useOnSectionReturn, useSectionVisible } from "./sectionVisibility";
import { dismissReadyAssistantRun, publishReadyAssistantRun } from "./assistantStore";
import { Badge, Button, Card, ErrorNote, Field, words } from "./kit";
import { ModelChooser, refreshModelChoice, useModelChoice } from "./modelChoice";
import ConversationView from "./shell/ConversationView";
import CurrentSearch from "./finder/CurrentSearch";
import ChangeView from "./pages/ChangeView";

interface Settings {
  chatgpt: boolean;
  chatgpt_signed_in: boolean;
  api_key: boolean;
  pending: boolean;
  autosave: boolean;
  notice: string;
  error?: string;
}
interface Proposal {
  id: string;
  kind: string;
  label: string;
  status: string;
  output?: string;
  diff?: string;
  before?: unknown;
  after?: unknown;
  url?: string;
  inbox_path?: string;
  related_run?: string;
  review_url?: string;
}
interface Run {
  id: string;
  kind: string;
  status: string;
  created_at: string;
  output?: unknown;
  error?: string;
  proposals: Proposal[];
}
interface Tools {
  tasks?: { kind: string; title: string }[];
  errors: Record<string, string>;
}
interface Posting {
  fields: Record<string, string>;
  requirements?: string[];
  applicant_instructions?: string[];
  ai_instructions?: string[];
  warnings?: string[];
  rule_warnings?: string[];
}

const opportunityTasks: Record<string, string> = {
  opportunity_profile: "Set up my opportunity profile",
  opportunity_refresh: "Refresh recommendations",
};
const path = "/api/ai";
const get = <T,>(endpoint: string) => request<T>("GET", path + endpoint);
const post = <T,>(endpoint: string, body: unknown = {}) => request<T>("POST", path + endpoint, body);

// `previous` is the Assistant page's last URL parameters, so its open task comes back.
export function assistantHref(previous: string | undefined, here: string): string {
  const query = new URLSearchParams(previous);
  // A restored task keeps the page it was about; plain chat follows the current page.
  if (!query.has("task") || !query.has("focus")) query.set("focus", here);
  return "/assistant?" + query;
}

export function AssistantLink({ previous }: { previous?: string }) {
  const { pathname, search } = useLocation();
  return <Link to={assistantHref(previous, pathname + search)} state={previous ? { restored: true } : undefined}>Assistant</Link>;
}

export default function Assistant() {
  const [settings, setSettings] = useState<Settings>();
  const choice = useModelChoice();
  const [key, setKey] = useState("");
  const [signInUrl, setSignInUrl] = useState("");
  const [activity, setActivity] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [tools, setTools] = useState<Tools>();
  const [history, setHistory] = useState<Run[]>([]);
  const [input, setInput] = useState<"text" | "url" | "image">("text");
  const [employerDomain, setEmployerDomain] = useState("");
  const location = useLocation();
  const visible = useSectionVisible();
  const [prompt, setPrompt] = useState<string>(location.state?.instruction ?? "");
  // The page stays mounted, so a later link can bring a new instruction.
  const [linkKey, setLinkKey] = useState(location.key);
  if (location.key !== linkKey) {
    setLinkKey(location.key);
    if (location.state?.instruction) setPrompt(location.state.instruction);
  }
  const [image, setImage] = useState<File>();
  const [query] = useSearchParams();
  const navigate = useNavigate();
  const task = query.get("task");
  const kind = task === "wording" || task === "comments" || task === "posting" || task === "opportunity_profile" || task === "opportunity_refresh" ? task : "chat";
  const focus = Object.fromEntries(query.entries());
  // Runs use the saved model choice (or Sol when nothing is saved); the chooser is at the top.
  const connected = !!settings && (settings.chatgpt || settings.api_key);
  const effective = choice.view?.effective;

  const currentScreen = `${location.pathname}|${kind}`;
  const currentScreenRef = useRef(currentScreen);
  currentScreenRef.current = currentScreen;
  const visibleRef = useRef(visible);
  visibleRef.current = visible;
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    get<Settings>("/settings").then(setSettings, (reason: Error) => setError(reason.message));
    get<Tools>("/tools").then(setTools, (reason: Error) => setError(reason.message));
    get<Run[]>("/runs").then(setHistory, (reason: Error) => setError(reason.message));
  }, []);

  useOnSectionReturn(() => {
    get<Settings>("/settings").then(setSettings, (reason: Error) => setError(reason.message));
    get<Tools>("/tools").then(setTools, (reason: Error) => setError(reason.message));
    get<Run[]>("/runs").then(setHistory, (reason: Error) => setError(reason.message));
  });

  useEffect(() => {
    if (!visible || !settings?.pending) return;
    const timer = window.setInterval(() => {
      get<Settings>("/settings").then(setSettings, (reason: Error) => setError(reason.message));
    }, 1200);
    return () => window.clearInterval(timer);
  }, [settings?.pending, visible]);

  // A connection that appears or goes away can change what the next run uses.
  useEffect(() => {
    if (settings) void refreshModelChoice();
  }, [settings?.chatgpt, settings?.api_key]); // eslint-disable-line react-hooks/exhaustive-deps

  async function perform(label: string, action: () => Promise<void>, originScreen = currentScreenRef.current) {
    setActivity(label);
    setError(null);
    setStatus("");
    try {
      await action();
    } catch (reason) {
      if (mountedRef.current && currentScreenRef.current === originScreen) {
        setError(reason instanceof Error ? reason.message : "The action could not be completed.");
      }
    } finally {
      setActivity("");
    }
  }

  function disconnectChatGPT() {
    void perform("Disconnecting…", async () => {
      const result = await post<{ message: string }>("/disconnect/chatgpt");
      setSettings(await get<Settings>("/settings"));
      setSignInUrl("");
      setStatus(result.message);
    });
  }

  function runLabel(runKind: string): string {
    if (runKind === "posting") return "Read a posting";
    if (runKind === "wording") return "Suggest bullet wording";
    if (runKind === "comments") return "Review document";
    return opportunityTasks[runKind] ?? "Assistant";
  }

  function start() {
    const startScreen = currentScreenRef.current;
    const startKind = kind;
    const stillHere = () => mountedRef.current && visibleRef.current && currentScreenRef.current === startScreen;
    void (async () => {
      setActivity("Running assistant…");
      setError(null);
      setStatus("");
      try {
        const body: Record<string, unknown> = { kind: startKind, focus };
        if (startKind === "posting") {
          body.employer_domain = employerDomain;
          if (input === "image") {
            if (!image || image.size > 10_000_000) throw new Error("Choose a posting image under 10 MB.");
            body.image = await new Promise<string>((resolve, reject) => {
              const reader = new FileReader();
              reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
              reader.onerror = () => reject(new Error("The image could not be read."));
              reader.readAsDataURL(image);
            });
          } else {
            body[input] = prompt;
          }
        } else {
          body.prompt = prompt;
          if (startKind === "opportunity_profile") body.previous_run_id = query.get("previous") ?? "";
        }
        const run = await post<Run>("/runs", body);
        // The page stays mounted: clear the sent request, not one typed since.
        setPrompt((current) => (current === prompt ? "" : current));
        if (stillHere()) {
          navigate("/assistant/runs/" + run.id);
        } else {
          publishReadyAssistantRun({ id: run.id, label: runLabel(startKind) });
        }
      } catch (reason) {
        const message = reason instanceof Error ? reason.message : "The action could not be completed.";
        if (stillHere()) {
          setError(message);
        } else {
          publishReadyAssistantRun({ id: `error-${Date.now()}`, label: runLabel(startKind), error: message });
        }
      } finally {
        setActivity("");
      }
    })();
  }

  return (
    <>
      <h1>Assistant</h1>
      {settings && <ModelChooser connected={{ chatgpt: settings.chatgpt, api_key: settings.api_key }} />}
      {/* The same conversation as the floating Assistant opened from the status bar. */}
      {connected && (
        <Card title="Conversation">
          <div style={{ display: "flex", flexDirection: "column", minHeight: 240 }}><ConversationView /></div>
        </Card>
      )}
      <CurrentSearch />
      <ErrorNote error={error ?? settings?.error ?? null} />
      {activity && <p role="status">{activity}</p>}
      {status && <p role="status">{status}</p>}
      <Card title="Connect AI">
        <p>{settings?.notice}</p>
        {settings?.chatgpt ? (
          <Button disabled={!!activity} onClick={disconnectChatGPT}>Disconnect ChatGPT</Button>
        ) : settings?.pending ? (
          <p>Complete sign-in with OpenAI. {signInUrl && <a href={signInUrl} target="_blank" rel="noreferrer">Open sign-in</a>}</p>
        ) : (
          <Button disabled={!settings || !!activity} onClick={() => {
            const tab = window.open("about:blank", "_blank");
            if (tab) tab.opener = null;
            void perform("Starting sign-in…", async () => {
              try {
                const result = await post<{ url: string }>("/sign-in");
                setSignInUrl(result.url);
                if (tab) tab.location.href = result.url;
                setSettings(await get<Settings>("/settings"));
              } catch (reason) {
                tab?.close();
                throw reason;
              }
            });
          }}>{settings?.chatgpt_signed_in ? "Enable ChatGPT plan usage" : "Sign in with ChatGPT"}</Button>
        )}
        {settings?.chatgpt_signed_in && !settings.chatgpt && !settings.pending && (
          <Button disabled={!!activity} onClick={disconnectChatGPT}>Disconnect ChatGPT</Button>
        )}
        {settings?.api_key ? (
          <Button disabled={!!activity} onClick={() => void perform("Removing key…", async () => {
            const result = await post<{ message: string }>("/disconnect/api_key");
            setSettings(await get<Settings>("/settings"));
            setStatus(result.message);
          })}>Remove API key</Button>
        ) : (
          <div className="row">
            <Field label="OpenAI API key">
              <input type="password" value={key} autoComplete="off" onChange={(event) => setKey(event.target.value)} />
            </Field>
            <Button disabled={!key || !!activity} onClick={() => void perform("Connecting…", async () => {
              setSettings(await post<Settings>("/connect-key", { key }));
              setKey("");
            })}>Connect key</Button>
          </div>
        )}
        {settings && (
          <label>
            <input type="checkbox" checked={settings.autosave} disabled={!!activity}
              onChange={(event) => { const enabled = event.target.checked;
                void perform("Saving preference…", async () => setSettings(await post<Settings>("/autosave", { enabled })));
              }} />
            Apply low-stakes changes automatically
          </label>
        )}
      </Card>
      {Object.values(tools?.errors ?? {}).map((message) => <ErrorNote key={message} error={message} />)}
      <Card title={kind === "posting" ? "Read a posting" : kind === "wording" ? "Suggest bullet wording" : kind === "comments" ? "Review document" : opportunityTasks[kind] ?? "Ask the assistant"}>
        {kind === "chat" && (
          <>
            <div className="row">
              <Link to="/assistant?task=posting">Read a posting</Link>
              {tools?.tasks?.map((task) => (
                <Link key={task.kind} to={"/assistant?task=" + task.kind}>{task.title}</Link>
              ))}
            </div>
            {focus.focus && focus.focus !== "/assistant" && <p>Focus {focus.focus}</p>}
          </>
        )}
        {kind === "posting" && (
          <Field label="Posting source">
            <select value={input} onChange={(event) => { setInput(event.target.value as typeof input); setPrompt(""); }}>
              <option value="text">Pasted text</option><option value="image">Image</option><option value="url">Public link</option>
            </select>
          </Field>
        )}
        {kind === "opportunity_profile" && (
          <p>Put your résumé or notes in <code>inbox/</code>, or describe what you are looking for below.</p>
        )}
        {kind === "opportunity_refresh" && (
          <p>The assistant checks the collection and up to 15 official pages, then recommends or defers leads.</p>
        )}
        {kind === "posting" && input === "image" ? (
          <Field label="Posting image">
            <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(event) => setImage(event.target.files?.[0])} />
          </Field>
        ) : kind !== "opportunity_refresh" && (
          <Field label={kind === "posting" ? (input === "url" ? "Full posting URL" : "Posting text") :
            kind === "opportunity_profile" ? (query.has("previous") ? "Your answers" : "Anything to add? (optional)") : "Request"}>
            <textarea value={prompt} rows={5} onChange={(event) => setPrompt(event.target.value)} />
          </Field>
        )}
        {kind === "posting" && input === "url" && (
          <Field label="Employer domain (optional)">
            <input value={employerDomain} onChange={(event) => setEmployerDomain(event.target.value)} />
          </Field>
        )}
        <Button variant="primary" onClick={start} disabled={!connected || !effective || !!activity}>
          {kind === "posting" && input === "url" ? "Fetch and read this URL" : "Start run"}
        </Button>
      </Card>
      {!!history.length && (
        <Card title="Recent runs">
          <ul>{history.map((run) => (
            <li key={run.id}><Link to={"/assistant/runs/" + run.id}>{opportunityTasks[run.kind] ?? run.kind} · {run.created_at}</Link> · {run.status}</li>
          ))}</ul>
        </Card>
      )}
    </>
  );
}

function PostingReadout({ result }: { result: Posting }) {
  const lists = [
    ["Rule warnings", result.rule_warnings], ["AI warnings", result.warnings],
    ["Applicant instructions", result.applicant_instructions], ["AI-directed text", result.ai_instructions],
    ["Requirements", result.requirements],
  ] as const;
  return (
    <>
      <Badge tone="neutral">Read by AI</Badge>
      <dl>{Object.entries(result.fields).filter(([, value]) => value.trim()).map(([name, value]) => (
        <div key={name}><dt>{words(name)}</dt><dd>{value}</dd></div>
      ))}</dl>
      {lists.map(([label, items]) => !!items?.length && (
        <section key={label}><h3>{label}</h3><ul>{items.map((item, index) => <li key={index}>{item}</li>)}</ul></section>
      ))}
    </>
  );
}

/** A proposed or original value as plain text: strings as they are, anything else as indented JSON. */
function readable(value: unknown) {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function ProfileFields({ before, after }: { before?: unknown; after: unknown }) {
  type Profile = Record<string, unknown> & { custom?: { assistant_evidence?: Record<string, string> } };
  const current = (before ?? {}) as Profile;
  const proposed = after as Profile;
  const evidence = proposed.custom?.assistant_evidence ?? {};
  const format = (value: unknown) => value == null ? "Unknown" : typeof value === "string" ? words(value) :
    JSON.stringify(value);
  return (
    <dl>
      {Object.entries(proposed).filter(([key]) => key !== "custom" && key !== "schema_version").map(([key, value]) => (
        <div key={key}>
          <dt>{words(key)}</dt>
          <dd>{key === "location_regions" && Array.isArray(value)
            ? value.map((region) => region.label).join(", ") || "Unknown" : format(value)}</dd>
          {current[key] !== undefined && JSON.stringify(current[key]) !== JSON.stringify(value) &&
            <dd className="muted small">Previously {format(current[key])}</dd>}
          {evidence[key] && <dd className="muted">{evidence[key]}</dd>}
        </div>
      ))}
    </dl>
  );
}

export function RunReview() {
  const { runId } = useParams();
  const [run, setRun] = useState<Run>();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [skipped, setSkipped] = useState<string[]>([]);
  const endpoint = "/runs/" + runId;
  useEffect(() => {
    if (runId) dismissReadyAssistantRun(runId);
    setRun(undefined);
    get<Run>(endpoint).then(setRun, (e: Error) => setError(e.message));
  }, [endpoint, runId]);
  async function perform(action: () => Promise<Run>) {
    setError(null);
    setBusy(true);
    try { setRun(await action()); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "This action failed."); }
    finally { setBusy(false); }
  }
  return (
    <>
      <h1>Run review</h1>
      <Link to="/assistant">Assistant</Link>
      <ErrorNote error={error ?? run?.error ?? null} />
      {run && (
        <>
          <Card title={opportunityTasks[run.kind] ?? run.kind}>
            <p>{run.status}</p>
            {typeof run.output === "string" ? <p>{run.output}</p> :
              run.kind === "posting" && run.output != null && <PostingReadout result={run.output as Posting} />}
            {run.kind === "opportunity_profile" && run.status === "completed" && (
              <Link to={"/assistant?task=opportunity_profile&previous=" + run.id}>Answer questions or update profile</Link>
            )}
            {run.kind === "opportunity_refresh" && <Link to="/opportunities">See Opportunities</Link>}
          </Card>
          <Card title={"Proposals (" + run.proposals.length + ")"}>
            {run.proposals.map((proposal) => (
              <section key={proposal.id} className="card">
                <h3>{proposal.label}</h3>
                <p>{proposal.status}</p>
                {proposal.inbox_path && <p><code>{proposal.inbox_path}</code></p>}
                {proposal.output && <p><code>{proposal.output}</code></p>}
                {proposal.after != null ? (
                  proposal.label === "Opportunity screening profile"
                    ? <ProfileFields before={proposal.before} after={proposal.after} />
                    : <ChangeView
                        proposed={<pre className="prewrap">{readable(proposal.after)}</pre>}
                        changes={proposal.diff && <pre className="prewrap">{proposal.diff}</pre>}
                        original={proposal.before !== undefined ? <pre className="prewrap">{readable(proposal.before)}</pre> : undefined}
                      />
                ) : proposal.diff && <pre style={{ whiteSpace: "pre-wrap" }}>{proposal.diff}</pre>}
                {proposal.url && <p style={{ overflowWrap: "anywhere" }}>{proposal.url}</p>}
                {proposal.related_run && <Link to={"/assistant/runs/" + proposal.related_run}>Posting result</Link>}
                {proposal.review_url && <Link to={proposal.review_url}>Open review</Link>}
                {(proposal.status === "proposed" || proposal.status === "applying") && !proposal.review_url && (
                  <>
                    <Button disabled={busy} onClick={() => void perform(() => post<Run>(
                      endpoint + "/proposals/" + proposal.id, { choice: "confirm" }
                    ))}>{proposal.kind === "link" ? "Fetch this URL" : "Confirm"}</Button>
                    <Button disabled={busy || proposal.status === "applying"} onClick={() => void perform(() => post<Run>(
                      endpoint + "/proposals/" + proposal.id, { choice: "cancel" }
                    ))}>Dismiss</Button>
                  </>
                )}
              </section>
            ))}
            <Button disabled={busy || !run.proposals.some((p) => p.status === "applied")}
              onClick={() => void perform(async () => {
                const result = await post<{ run: Run; skipped: string[] }>(endpoint + "/undo");
                setSkipped(result.skipped);
                return result.run;
              })}>Undo run</Button>
            {!!skipped.length && <div role="status"><p>Changed since this run</p><ul>{skipped.map((item) => <li key={item}>{item}</li>)}</ul></div>}
          </Card>
        </>
      )}
    </>
  );
}
