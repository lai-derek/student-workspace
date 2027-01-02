import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { request } from "./api";
import { ConnectCard, useAiSettings } from "./AiConnection";
import { draftOf, loadList, newChat, openChat, remove, rename, send, setDraft, useConversation, type Row } from "./conversation";
import { useOnSectionReturn, useSectionVisible } from "./sectionVisibility";
import { dismissReadyAssistantRun, publishReadyAssistantRun } from "./assistantStore";
import { Badge, Button, Card, ErrorNote, Field, sentence, words } from "./kit";
import { effectiveLabel, useModelChoice } from "./modelChoice";
import ConversationView from "./shell/ConversationView";
import ChangeView from "./pages/ChangeView";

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

type TaskKind = "wording" | "comments" | "posting" | "opportunity_profile" | "opportunity_refresh";
const TASKS: readonly string[] = ["wording", "comments", "posting", "opportunity_profile", "opportunity_refresh"];

/** The Assistant: a chat, or the form of one task that another screen links to. */
export default function Assistant() {
  const [query] = useSearchParams();
  const task = query.get("task") ?? "";
  return TASKS.includes(task) ? <AssistantTask kind={task as TaskKind} /> : <AssistantChat />;
}

const starters: [string, string][] = [
  ["What should I work on next?", "What's due soon, and what should I work on next?"],
  ["Find opportunities for me", "Find new internships that fit my résumé and profile."],
  ["Improve my résumé", "Look at my résumé and tell me what to improve. Then make the changes I agree with."],
  ["Get an application ready", "Get my next application ready: "],
];

function ChatRow({ row, current }: { row: Row; current: boolean }) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(row.title);
  const save = () => {
    setEditing(false);
    if (title.trim() && title.trim() !== row.title) void rename(row.id, title.trim());
  };
  if (editing) {
    return (
      <li>
        <input autoFocus type="text" aria-label="Chat name" value={title} maxLength={120}
          onChange={(event) => setTitle(event.target.value)} onBlur={save}
          onKeyDown={(event) => {
            if (event.key === "Enter") save();
            if (event.key === "Escape") { setTitle(row.title); setEditing(false); }
          }} />
      </li>
    );
  }
  return (
    <li className={current ? "current" : undefined}>
      <button type="button" className="chat-open" aria-current={current || undefined} title={row.title}
        onClick={() => void openChat(row.id)}>{row.title}{row.working && <span className="muted"> …</span>}</button>
      <button type="button" className="icon-btn" aria-label={`Rename ${row.title}`} title="Rename"
        onClick={() => { setTitle(row.title); setEditing(true); }}>✎</button>
      <button type="button" className="icon-btn" aria-label={`Delete ${row.title}`} title="Delete"
        onClick={() => { if (window.confirm(`Delete “${row.title}”? What it changed in your workspace stays.`)) void remove(row.id); }}>×</button>
    </li>
  );
}

function AssistantChat() {
  const ai = useAiSettings();
  const { view } = useModelChoice();
  const conversation = useConversation();
  const { list, selected } = conversation;
  const draft = draftOf(conversation).trim();
  const [query, setQuery] = useSearchParams();
  const { state } = useLocation();
  const [panel, setPanel] = useState(false);
  const visible = useSectionVisible();
  useEffect(() => {
    if (!visible || query.get("settings") !== "ai") return;
    setPanel(true);
    setQuery((now) => { now.delete("settings"); return now; }, { replace: true });
  }, [visible, query, setQuery]);
  useEffect(() => { void loadList(); }, []);
  useOnSectionReturn(() => void loadList());

  // Another screen can link to a chat, or bring a request to finish here.
  const chat = query.get("chat");
  const ask = query.get("ask");
  useEffect(() => {
    if (!visible || (!chat && !ask) || (ask && !ai.settings && !ai.error)) return;
    if (chat) void openChat(chat);
    else if (ask) {
      newChat();
      // Typed on Home it was already sent; a link only fills in the box.
      if (state?.send && ai.connected) void send(ask, [], {});
      else setDraft(ask);
    }
    setQuery((now) => { now.delete("chat"); now.delete("ask"); return now; }, { replace: true });
  }, [visible, chat, ask, ai.settings]); // eslint-disable-line react-hooks/exhaustive-deps

  const disconnected = !!ai.settings && !ai.connected;
  const pick = (text: string) => {
    setDraft(text);
    document.querySelector<HTMLTextAreaElement>(".chat-page .chat-composer textarea")?.focus();
  };
  return (
    <div className="chat-page">
      <nav className="chat-side" aria-label="Chats">
        <button type="button" className="btn" onClick={() => { newChat(); setPanel(false); }}>New chat</button>
        <ul onClick={() => setPanel(false)}>
          {list?.map((row) => <ChatRow key={row.id} row={row} current={row.id === selected && !panel} />)}
        </ul>
      </nav>
      <section className="chat-main" aria-label="Chat">
        <header className="row">
          <h1 className="grow">Assistant</h1>
          {!disconnected && (
            <button type="button" className="btn btn-small" aria-expanded={panel} onClick={() => setPanel(!panel)}>
              {panel ? "Back to chat" : effectiveLabel(view) || "AI settings"}
            </button>
          )}
        </header>
        <ErrorNote error={ai.error} />
        {panel || disconnected ? (
          <div className="chat-settings">
            {disconnected && draft && <p>Connect AI to send “{draft}”. It’s kept until then.</p>}
            <ConnectCard {...ai} />
          </div>
        ) : (
          <ConversationView path={query.get("focus") ?? ""} canSend={ai.connected} welcome={
            <div className="chat-welcome">
              <h2>What can I help with?</h2>
              <p className="muted">Ask anything, or ask for something to be done. I know your workspace and can use the whole app for you.</p>
              <div className="row">
                {starters.map(([label, text]) => (
                  <button key={label} type="button" className="btn" onClick={() => pick(text)}>{label}</button>
                ))}
              </div>
            </div>
          } />
        )}
      </section>
    </div>
  );
}

function AssistantTask({ kind }: { kind: TaskKind }) {
  const { settings, connected, error: settingsError } = useAiSettings();
  const choice = useModelChoice();
  const [activity, setActivity] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [input, setInput] = useState<"text" | "url" | "image">("text");
  const [employerDomain, setEmployerDomain] = useState("");
  const location = useLocation();
  const visible = useSectionVisible();
  const [prompt, setPrompt] = useState("");
  const [image, setImage] = useState<File>();
  const [query] = useSearchParams();
  const navigate = useNavigate();
  const focus = Object.fromEntries(query.entries());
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

  function start() {
    const startScreen = currentScreenRef.current;
    const startKind = kind;
    const stillHere = () => mountedRef.current && visibleRef.current && currentScreenRef.current === startScreen;
    void (async () => {
      setActivity("Running assistant…");
      setError(null);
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
      <p><Link to="/assistant">Back to chat</Link></p>
      <ErrorNote error={error ?? settingsError ?? settings?.error ?? null} />
      {activity && <p role="status">{activity}</p>}
      {settings && !connected && <p><Link to="/assistant">Connect AI</Link> to use this.</p>}
      <Card title={kind === "posting" ? "Read a posting" : kind === "wording" ? "Suggest bullet wording" : kind === "comments" ? "Review document" : opportunityTasks[kind]}>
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

function runLabel(runKind: string): string {
  if (runKind === "posting") return "Read a posting";
  if (runKind === "wording") return "Suggest bullet wording";
  if (runKind === "comments") return "Review document";
  return opportunityTasks[runKind] ?? sentence(words(runKind));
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
      <h1>What the AI did</h1>
      <Link to="/assistant">Assistant</Link>
      <ErrorNote error={error ?? run?.error ?? null} />
      {run && (
        <>
          <Card title={runLabel(run.kind)}>
            {run.status !== "completed" && <p>{sentence(words(run.status))}</p>}
            {typeof run.output === "string" ? <p>{run.output}</p> :
              run.kind === "posting" && run.output != null && <PostingReadout result={run.output as Posting} />}
            {run.kind === "opportunity_profile" && run.status === "completed" && (
              <Link to={"/assistant?task=opportunity_profile&previous=" + run.id}>Answer questions or update profile</Link>
            )}
            {run.kind === "opportunity_refresh" && <Link to="/opportunities">See Opportunities</Link>}
          </Card>
          {run.proposals.length > 0 && <Card title={"Suggestions (" + run.proposals.length + ")"}>
            {run.proposals.map((proposal) => (
              <section key={proposal.id} className="card">
                <h3>{proposal.label}</h3>
                {proposal.status !== "proposed" && <p>{sentence(words(proposal.status))}</p>}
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
            {run.proposals.some((p) => p.status === "applied") && <Button disabled={busy}
              onClick={() => void perform(async () => {
                const result = await post<{ run: Run; skipped: string[] }>(endpoint + "/undo");
                setSkipped(result.skipped);
                return result.run;
              })}>Undo these changes</Button>}
            {!!skipped.length && <div role="status"><p>Not undone, because you changed them since:</p><ul>{skipped.map((item) => <li key={item}>{item}</li>)}</ul></div>}
          </Card>}
        </>
      )}
    </>
  );
}
