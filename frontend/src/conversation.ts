import { useSyncExternalStore } from "react";
import { request } from "./api";
import { notify } from "./notifications";

/**
 * The one Assistant conversation controller, shared by the full Assistant tab and the floating
 * Assistant. Conversations are explicit: navigation never creates or switches one. Each send
 * captures its conversation and its target (the page it is about) before waiting, so a late
 * reply lands in the conversation it belongs to, never in the one shown now.
 *
 * Conversation text is kept for this app session only (sessionStorage), because a durable
 * transcript would be a new privacy choice. Only the selected conversation's earlier turns are
 * sent with a follow-up, as plain text; the server bounds and privacy-filters them.
 */
export interface Target {
  path: string;
  label: string;
  application?: string;
}
export interface Message {
  role: "user" | "assistant";
  text: string;
  runId?: string;
  error?: boolean;
}
export interface Conversation {
  id: string;
  title: string;
  target: Target | null;
  messages: Message[];
}
interface State {
  conversations: Conversation[];
  selected: string | null;
  draft: string;
  pending: { conversation: string; target: Target | null } | null;
}

const KEY = "student-workspace.conversation";
function load(): State {
  try {
    const saved = JSON.parse(sessionStorage.getItem(KEY) ?? "null");
    if (saved && Array.isArray(saved.conversations)) return { ...saved, pending: null };
  } catch {
    // unreadable: start empty
  }
  return { conversations: [], selected: null, draft: "", pending: null };
}

let state: State = load();
const listeners = new Set<() => void>();
function set(next: Partial<State>) {
  state = { ...state, ...next };
  try { sessionStorage.setItem(KEY, JSON.stringify({ ...state, pending: null })); } catch { /* full or blocked */ }
  listeners.forEach((listener) => listener());
}

export function useConversation() {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    () => state,
  );
}

export function conversationState(): State { return state; }
export function setDraft(draft: string) { set({ draft }); }
export function selectConversation(id: string) { set({ selected: id }); }

export function newConversation(target: Target | null): string {
  const id = "c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  const title = target ? `About ${target.label}` : "General chat";
  set({ conversations: [{ id, title, target, messages: [] }, ...state.conversations].slice(0, 20), selected: id });
  return id;
}

function update(id: string, change: (conversation: Conversation) => Conversation) {
  set({ conversations: state.conversations.map((item) => (item.id === id ? change(item) : item)) });
}

/** Send the draft in the selected conversation (made general if none is selected). */
export async function send(prompt: string, target: Target | null): Promise<void> {
  const text = prompt.trim();
  if (!text || state.pending) return;
  const id = state.selected && state.conversations.some((item) => item.id === state.selected)
    ? state.selected : newConversation(target);
  const conversation = state.conversations.find((item) => item.id === id)!;
  const captured = conversation.target ?? target; // captured now, never read again after waiting
  const history = conversation.messages.filter((item) => !item.error).map(({ role, text: said }) => ({ role, text: said }));
  update(id, (item) => ({ ...item, messages: [...item.messages, { role: "user", text }] }));
  set({ draft: state.draft.trim() === text ? "" : state.draft, pending: { conversation: id, target: captured } });
  const focus: Record<string, string> = captured ? { focus: captured.path } : {};
  if (captured?.application) focus.application = captured.application;
  try {
    const run = await request<{ id: string; output?: unknown; error?: string; status: string }>(
      "POST", "/api/ai/runs", { kind: "chat", prompt: text, focus, history },
    );
    const reply = run.error ? run.error : typeof run.output === "string" ? run.output : "The Assistant finished. Open the run to review it.";
    update(id, (item) => ({ ...item, messages: [...item.messages, { role: "assistant", text: reply, runId: run.id, error: !!run.error }] }));
    notify(run.error ? "The Assistant couldn't finish." : "The Assistant replied.", {
      key: "assistant-" + id, tone: run.error ? "error" : "info", href: "/assistant/runs/" + run.id,
    });
  } catch (reason) {
    const message = reason instanceof Error ? reason.message : "The Assistant couldn't be reached.";
    update(id, (item) => ({ ...item, messages: [...item.messages, { role: "assistant", text: message, error: true }] }));
    notify(message, { key: "assistant-" + id, tone: "error" });
  } finally {
    set({ pending: null });
  }
}

export function resetConversationForTests() {
  state = { conversations: [], selected: null, draft: "", pending: null };
  try { sessionStorage.removeItem(KEY); } catch { /* ignore */ }
  listeners.forEach((listener) => listener());
}
