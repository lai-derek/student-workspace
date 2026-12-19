import { useEffect, useRef } from "react";
import { Link, useLocation } from "react-router";
import { effectiveLabel, useModelChoice } from "../modelChoice";
import {
  newConversation, selectConversation, send, setDraft, useConversation, type Target,
} from "../conversation";

/** The page a new message would be about. Captured when sending, never followed afterwards. */
export function targetOf(pathname: string, search: string): Target | null {
  const app = pathname.match(/^\/applications\/([^/]+)/);
  if (app) return { path: pathname + search, label: "this application", application: decodeURIComponent(app[1]) };
  if (pathname.startsWith("/resumes/")) return { path: pathname, label: "this résumé" };
  if (pathname.startsWith("/opportunities")) return { path: pathname + search, label: "Opportunities" };
  return null;
}

/** One conversation view for both the Assistant tab and the floating Assistant. */
export default function ConversationView({ compact = false }: { compact?: boolean }) {
  const { conversations, selected, draft, pending } = useConversation();
  const { view } = useModelChoice({ load: false });
  const { pathname, search } = useLocation();
  const here = targetOf(pathname, search);
  const current = conversations.find((item) => item.id === selected) ?? null;
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "nearest" }); }, [current?.messages.length]);
  const busy = !!pending;
  const target = current?.target ?? here;

  return (
    <div className="conversation" style={{ display: "flex", flexDirection: "column", minHeight: 0, flex: 1 }}>
      <div className="row small" style={{ padding: compact ? "6px 12px" : 0, flexWrap: "wrap" }}>
        <label className="row">
          <span className="muted">Chat</span>
          <select value={selected ?? ""} onChange={(event) => selectConversation(event.target.value)} aria-label="Conversation">
            {!current && <option value="">No conversation yet</option>}
            {conversations.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select>
        </label>
        <button type="button" className="link" onClick={() => newConversation(null)}>New chat</button>
        {here && <button type="button" className="link" onClick={() => newConversation(here)}>Ask about {here.label}</button>}
      </div>
      <div className="assistant-messages" aria-live="polite">
        {!current?.messages.length && (
          <p className="muted small">
            {current?.target ? `Questions here are about ${current.target.label}.` : "Ask anything about your workspace."}
          </p>
        )}
        {current?.messages.map((message, index) => (
          <div key={index} className={`assistant-message ${message.role}`} role={message.error ? "alert" : undefined}>
            {message.text}
            {message.runId && (
              <div className="small"><Link to={"/assistant/runs/" + message.runId}>Review changes</Link></div>
            )}
          </div>
        ))}
        {busy && pending?.conversation === selected && <p className="muted small" role="status">Working…</p>}
        <div ref={end} />
      </div>
      <form className="assistant-composer" onSubmit={(event) => { event.preventDefault(); void send(draft, target); }}>
        <textarea value={draft} aria-label="Message" placeholder={target ? `Ask about ${target.label}` : "Ask the Assistant"}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(draft, target); }
          }} />
        <div className="row small">
          <span className="muted">{effectiveLabel(view) || "Choose a model in Assistant"}</span>
          <span className="grow" />
          <button type="submit" className="btn btn-primary btn-small" disabled={busy || !draft.trim()}>Send</button>
        </div>
      </form>
    </div>
  );
}
