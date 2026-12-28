import { useEffect, useRef, useState, type ClipboardEvent, type ReactNode } from "react";
import { errorText } from "../kit";
import { Link, useLocation } from "react-router";
import {
  draftOf, retry, send, setDraft, settle, stop, useConversation, watch, type Attachment, type Change, type Message,
} from "../conversation";
import { useSectionVisible } from "../sectionVisibility";
import SearchSuggestions from "../SearchSuggestions";
import Markdown from "./Markdown";

const FILES = ".pdf,.docx,.md,.markdown,.txt,.csv,.html,.htm,.png,.jpg,.jpeg,.webp";
const MAX_FILES = 6;
const MAX_BYTES = 10_000_000;

/** The page the student is on, so "this application" means something to the Assistant. */
export function focusOf(path: string): Record<string, string> {
  if (!path || path.startsWith("/assistant")) return {};
  const app = path.match(/^\/applications\/([^/?#]+)/);
  return { page: path, ...(app ? { application: decodeURIComponent(app[1]) } : {}) };
}

function read(file: File): Promise<Attachment> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, data: String(reader.result).split(",", 2)[1] ?? "" });
    reader.onerror = () => reject(new Error(`${file.name} could not be read.`));
    reader.readAsDataURL(file);
  });
}

function Copy({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button type="button" className="chat-tool" onClick={() => {
      void navigator.clipboard?.writeText(text).then(() => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1500);
      }, () => undefined);
    }}>{copied ? "Copied" : "Copy"}</button>
  );
}

const outcome: Record<string, string> = {
  applied: "Saved", reused: "Already there", confirmed: "Done", cancelled: "Dismissed", undone: "Undone", reviewed: "Reviewed",
};

function Changes({ chat, run, changes }: { chat: string; run: string; changes: Change[] }) {
  const [busy, setBusy] = useState(false);
  const act = async (path: string, body?: unknown) => {
    setBusy(true);
    await settle(chat, path, body);
    setBusy(false);
  };
  const waiting = changes.filter((change) => change.status === "proposed" && !change.review_url);
  const settled = changes.filter((change) => !waiting.includes(change));
  return (
    <div className="chat-changes">
      {waiting.map((change) => (
        <div key={change.id} className="chat-ask" role="group" aria-label={change.label}>
          <span className="grow">{change.label}</span>
          <button type="button" className="btn btn-primary btn-small" disabled={busy}
            onClick={() => void act(`${run}/proposals/${change.id}`, { choice: "confirm" })}>Confirm</button>
          <button type="button" className="btn btn-small" disabled={busy}
            onClick={() => void act(`${run}/proposals/${change.id}`, { choice: "cancel" })}>Dismiss</button>
        </div>
      ))}
      {settled.length > 0 && (
        <ul>
          {settled.map((change) => (
            <li key={change.id}>
              <span className="muted">{outcome[change.status] ?? "To review"}: </span>
              {change.review_url ? <Link to={change.review_url}>{change.label}</Link> : change.label}
            </li>
          ))}
        </ul>
      )}
      {changes.some((change) => change.status === "applied") && (
        <button type="button" className="chat-tool" disabled={busy} onClick={() => void act(`${run}/undo`)}>Undo these changes</button>
      )}
    </div>
  );
}

function Reply({ chat, message, last }: { chat: string; message: Message; last: boolean }) {
  const steps = message.steps ?? [];
  return (
    <div className="chat-reply">
      {steps.length > 0 && (
        <details className="chat-steps">
          <summary>{steps.length === 1 ? steps[0].label : `${steps.length} steps`}</summary>
          <ul>{steps.map((step, index) => <li key={index}>{step.label}{!step.ok && <span className="muted"> (didn't work)</span>}</li>)}</ul>
        </details>
      )}
      {message.text && <Markdown text={message.text} />}
      <SearchSuggestions items={message.search_suggestions} />
      {message.stopped && <p className="muted small">Stopped.</p>}
      {message.error && <p className="error-note" role="alert">{message.error}</p>}
      {!!message.changes?.length && message.run_id && (
        <Changes chat={chat} run={message.run_id} changes={message.changes} />
      )}
      <div className="chat-tools">
        {message.text && <Copy text={message.text} />}
        {last && message.error && <button type="button" className="chat-tool" onClick={() => void retry()}>Try again</button>}
      </div>
    </div>
  );
}

const Said = ({ text, files }: { text: string; files?: string[] | null }) => (
  <div className="chat-said">
    {!!files?.length && <div className="chat-files">{files.map((name) => <span key={name}>{name}</span>)}</div>}
    {text}
  </div>
);

/** One conversation: the messages, the reply being worked on and the box to write in. The Assistant
 * page and the floating Assistant both show it. `path` is the page the student is asking from. */
export default function ConversationView({ path, welcome, canSend = true }: {
  path?: string;
  welcome?: ReactNode;
  canSend?: boolean;
}) {
  const state = useConversation();
  const { chats, selected, outgoing, stopping, error } = state;
  const { pathname, search } = useLocation();
  const visible = useSectionVisible();
  const chat = selected ? chats[selected] : undefined;
  const draft = draftOf(state);
  const sending = outgoing && outgoing.chat === selected ? outgoing : null;
  const live = chat?.live;
  const busy = !!outgoing || !!live;
  const [files, setFiles] = useState<File[]>([]);
  const [fileError, setFileError] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const atEnd = useRef(true);

  useEffect(() => (visible ? watch() : undefined), [visible]);
  // A new message or another chat starts at its end. While a reply arrives, the view follows it
  // unless the student has scrolled up to read.
  useEffect(() => { atEnd.current = true; }, [selected, sending]);
  useEffect(() => {
    if (atEnd.current && log.current) log.current.scrollTop = log.current.scrollHeight;
  }, [selected, chat, sending, visible]);
  // The box grows with what's typed.
  useEffect(() => {
    if (!box.current) return;
    box.current.style.height = "auto";
    box.current.style.height = Math.min(box.current.scrollHeight, 220) + "px";
  }, [draft, visible]);

  function attach(chosen: File[]) {
    const wanted = [...files, ...chosen];
    const large = wanted.find((file) => file.size > MAX_BYTES);
    setFileError(large ? `${large.name} is over 10 MB.` : wanted.length > MAX_FILES ? `Attach up to ${MAX_FILES} files at a time.` : "");
    setFiles(wanted.filter((file) => file.size <= MAX_BYTES).slice(0, MAX_FILES));
  }
  function paste(event: ClipboardEvent) {
    const pasted = [...event.clipboardData.files];
    if (!pasted.length) return;
    event.preventDefault();
    attach(pasted);
  }
  async function submit() {
    if (busy || !canSend || (!draft.trim() && !files.length)) return;
    try {
      const attachments = await Promise.all(files.map(read));
      setFileError("");
      if (await send(draft, attachments, focusOf(path ?? pathname + search))) setFiles([]);
    } catch (reason) {
      setFileError((reason as Error).message);
    }
  }

  const empty = !selected && !sending;
  return (
    <div className="chat" onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => { event.preventDefault(); attach([...event.dataTransfer.files]); }}>
      <div className="chat-log" ref={log} role="log" aria-label="Conversation" onScroll={(event) => {
        const { scrollTop, scrollHeight, clientHeight } = event.currentTarget;
        atEnd.current = scrollHeight - scrollTop - clientHeight < 60;
      }}>
        <div className="chat-column">
          {empty && welcome}
          {selected && !chat && !error && <p className="muted">Loading…</p>}
          {chat?.messages.map((message, index) => message.role === "user"
            ? <Said key={index} text={message.text} files={message.files} />
            : <Reply key={index} chat={chat.id} message={message} last={index === chat.messages.length - 1} />)}
          {sending && (sending.text || sending.files.length > 0) && <Said text={sending.text} files={sending.files} />}
          {(live || sending) && (
            <div className="chat-reply">
              {live?.text && <Markdown text={live.text} />}
              <p className="chat-working" role="status">
                {live && stopping === chat?.id ? "Stopping" : live?.steps.length ? live.steps[live.steps.length - 1].replace(/[.…]+$/, "") : live?.text ? "Writing" : "Thinking"}
              </p>
            </div>
          )}
        </div>
      </div>
      <form className="chat-composer" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
        {(error || fileError) && <p className="error-note" role="alert">{errorText(fileError || error || "")}</p>}
        <div className="chat-box">
          {files.length > 0 && (
            <div className="chat-files">
              {files.map((file, index) => (
                <span key={index}>{file.name}
                  <button type="button" className="icon-btn" aria-label={`Remove ${file.name}`}
                    onClick={() => { setFileError(""); setFiles(files.filter((_, at) => at !== index)); }}>×</button>
                </span>
              ))}
            </div>
          )}
          <textarea ref={box} rows={1} value={draft} aria-label="Message" placeholder="Ask anything"
            onChange={(event) => setDraft(event.target.value)} onPaste={paste}
            onKeyDown={(event) => {
              // Enter while choosing a character in an input method picks it, and doesn't send.
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                void submit();
              }
            }} />
          <div className="chat-box-row">
            <input ref={picker} type="file" multiple hidden accept={FILES} aria-label="Attach files"
              onChange={(event) => { attach([...(event.target.files ?? [])]); event.target.value = ""; }} />
            <button type="button" className="icon-btn" aria-label="Attach files" title="Attach files"
              onClick={() => picker.current?.click()}>＋</button>
            <span className="grow" />
            {live && chat ? (
              <button type="button" className="btn btn-small" disabled={stopping === chat.id} onClick={() => void stop(chat.id)}>Stop</button>
            ) : (
              <button type="submit" className="btn btn-primary btn-small" disabled={busy || !canSend || (!draft.trim() && !files.length)}>Send</button>
            )}
          </div>
        </div>
      </form>
    </div>
  );
}
