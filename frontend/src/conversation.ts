import { useSyncExternalStore } from "react";
import { request } from "./api";
import { notify } from "./notifications";
import { workspaceChanged } from "./sectionVisibility";

/**
 * The Assistant's conversations, shared by the Assistant page and the floating Assistant. The app
 * keeps them in the workspace and works on a reply in the background; this store shows one and
 * follows the replies being worked on. Moving around the app never starts, stops or switches one.
 */
export interface Change {
  id: string;
  kind: string;
  label: string;
  status: string;
  review_url?: string | null;
}
export interface Message {
  role: "user" | "assistant";
  text: string;
  files?: string[] | null;
  error?: string | null;
  stopped?: boolean | null;
  run_id?: string | null;
  steps?: { label: string; ok: boolean }[];
  changes?: Change[];
  /** Google's suggestions for what a Gemini model searched, as HTML. */
  search_suggestions?: string[];
}
export interface Row {
  id: string;
  title: string;
  updated_at: string;
  working?: boolean;
}
export interface Chat {
  id: string;
  title: string;
  updated_at: string;
  messages: Message[];
  live: { text: string; steps: string[] } | null;
}
export interface Attachment {
  name: string;
  data: string;
}
interface State {
  list: Row[] | null;
  chats: Record<string, Chat>;
  selected: string | null; // null is a new chat
  drafts: Record<string, string>;
  outgoing: { chat: string | null; text: string; files: string[] } | null;
  stopping: string | null;
  error: string | null;
}

const PATH = "/api/ai/conversations";
const NEW = "new";
const EMPTY: State = {
  list: null, chats: {}, selected: null, drafts: {}, outgoing: null, stopping: null, error: null,
};
let state: State = EMPTY;
const listeners = new Set<() => void>();
function set(next: Partial<State>) {
  state = { ...state, ...next };
  listeners.forEach((listener) => listener());
}
const reason = (error: unknown) => (error instanceof Error ? error.message : "The Assistant couldn't be reached.");

export function useConversation() {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    () => state,
  );
}
export function conversationState(): State { return state; }

/** How many replies are being worked on. */
export function working({ chats, outgoing }: State): number {
  return Object.values(chats).filter((chat) => chat.live).length + (outgoing ? 1 : 0);
}

export const draftOf = ({ drafts, selected }: State) => drafts[selected ?? NEW] ?? "";
export function setDraft(text: string) {
  set({ drafts: { ...state.drafts, [state.selected ?? NEW]: text } });
}

export async function loadList(): Promise<void> {
  try {
    const list = await request<Row[]>("GET", PATH);
    set({ list: Array.isArray(list) ? list : [] });
  } catch (error) {
    set({ list: state.list ?? [], error: reason(error) });
  }
}

export function newChat() { set({ selected: null, error: null }); }

export async function openChat(id: string): Promise<void> {
  set({ selected: id, error: null });
  try {
    keep(await request<Chat>("GET", `${PATH}/${id}`));
  } catch (error) {
    if (state.selected === id) set({ error: reason(error) });
  }
}

function keep(chat: Chat) {
  set({ chats: { ...state.chats, [chat.id]: chat } });
  if (chat.live) follow(chat.id);
}

// The screens showing a conversation now: a reply that finishes elsewhere is announced.
let watching = 0;
export function watch(): () => void {
  watching += 1;
  return () => { watching -= 1; };
}

const followed = new Set<string>();
function follow(id: string) {
  if (followed.has(id)) return;
  followed.add(id);
  let misses = 0;
  const next = async () => {
    try {
      const chat = await request<Chat>("GET", `${PATH}/${id}`);
      misses = 0;
      set({ chats: { ...state.chats, [id]: chat } });
      if (!chat.live) {
        followed.delete(id);
        finished(chat);
        return;
      }
    } catch (error) {
      misses += 1;
      if (misses >= 8) { // the app's server is gone, or the conversation is
        followed.delete(id);
        const chat = state.chats[id];
        set({ error: reason(error), chats: { ...state.chats, [id]: { ...chat, live: null } } });
        return;
      }
    }
    window.setTimeout(() => void next(), misses ? 1500 : 350);
  };
  window.setTimeout(() => void next(), 350);
}

function finished(chat: Chat) {
  if (state.stopping === chat.id) set({ stopping: null });
  const last = chat.messages[chat.messages.length - 1];
  if (last?.steps?.length) workspaceChanged();
  if (!watching || state.selected !== chat.id) {
    notify(last?.error ? `The Assistant couldn't finish “${chat.title}”.` : `The Assistant replied in “${chat.title}”.`, {
      key: "assistant-" + chat.id, tone: last?.error ? "error" : "info", href: "/assistant?chat=" + chat.id,
    });
  }
  void loadList();
}

async function submit(body: Record<string, unknown>, text: string, files: Attachment[]): Promise<boolean> {
  const chat = state.selected;
  if (state.outgoing || (chat && state.chats[chat]?.live)) return false;
  set({ outgoing: { chat, text, files: files.map((file) => file.name) }, error: null });
  try {
    const sent = await request<Chat>("POST", PATH, { ...body, text, files, conversation: chat });
    // The student may have opened another chat while this was being sent.
    set({ outgoing: null, ...(state.selected === chat ? { selected: sent.id } : {}) });
    keep(sent);
    void loadList();
    return true;
  } catch (error) {
    set({ outgoing: null, error: reason(error) });
    return false;
  }
}

/** Send a message in the chat shown. `focus` is the page the student is on. False if it wasn't sent. */
export async function send(text: string, files: Attachment[], focus: Record<string, string>): Promise<boolean> {
  const from = state.selected ?? NEW;
  const said = text.trim();
  if (!said && !files.length) return false;
  set({ drafts: { ...state.drafts, [from]: "" } });
  const sent = await submit({ focus }, said, files);
  // Nothing typed is lost when it couldn't be sent.
  if (!sent && !state.drafts[from]) set({ drafts: { ...state.drafts, [from]: text } });
  return sent;
}

export const retry = () => submit({ retry: true }, "", []);

export async function stop(id: string): Promise<void> {
  set({ stopping: id });
  try {
    keep(await request<Chat>("POST", `${PATH}/${id}/stop`));
  } catch (error) {
    set({ stopping: null, error: reason(error) });
  }
}

export async function rename(id: string, title: string): Promise<void> {
  try {
    keep(await request<Chat>("POST", `${PATH}/${id}/rename`, { title }));
    await loadList();
  } catch (error) { set({ error: reason(error) }); }
}

export async function remove(id: string): Promise<void> {
  try {
    const list = await request<Row[]>("POST", `${PATH}/${id}/delete`);
    const { [id]: _gone, ...chats } = state.chats;
    set({ list, chats, selected: state.selected === id ? null : state.selected });
  } catch (error) { set({ error: reason(error) }); }
}

/** Confirm or dismiss something the Assistant asked about, or undo what a reply changed. */
export async function settle(chat: string, path: string, body?: unknown): Promise<void> {
  set({ error: null });
  try {
    const result = await request<{ skipped?: string[] }>("POST", "/api/ai/runs/" + path, body);
    if (result.skipped?.length) set({ error: `Not undone, because it changed since: ${result.skipped.join("; ")}` });
    workspaceChanged();
  } catch (error) { set({ error: reason(error) }); }
  try { keep(await request<Chat>("GET", `${PATH}/${chat}`)); } catch { /* the error above says enough */ }
}

export function resetConversationForTests() {
  followed.clear();
  watching = 0;
  set(EMPTY);
}
