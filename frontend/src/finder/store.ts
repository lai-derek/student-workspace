import { useSyncExternalStore } from "react";
import { ApiError } from "../api";
import { notify } from "../notifications";
import { finder, type FieldName, type Filters, type Mode, type Run } from "./client";

/**
 * The one search controller, shared by Opportunities, Outreach and the Assistant. A search keeps
 * one run ID wherever it is viewed: start it in Outreach, switch tabs while it runs, look at it
 * in the Assistant, and come back to the same run and the result you had open. A repeated click
 * reuses the run already started, and a late answer for an older run is ignored.
 */
interface State {
  runId: string | null;
  run: Run | null;
  text: string;
  filters: Filters | null;
  /** Fields the student set by hand: they win over the AI's reading and survive a new request. */
  edited: FieldName[];
  mode: Mode;
  open: string | null;
  starting: boolean;
  error: string | null;
}

const KEY = "student-workspace.finder";
function load(): State {
  const empty: State = { runId: null, run: null, text: "", filters: null, edited: [], mode: "local", open: null, starting: false, error: null };
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (saved && typeof saved === "object") return { ...empty, ...saved, run: null, starting: false, error: null };
  } catch {
    // unreadable: start empty
  }
  return empty;
}

let state: State = load();
const listeners = new Set<() => void>();
let pollDelay = 1000;
let timer: number | undefined;
let seq = 0;

function set(next: Partial<State>) {
  state = { ...state, ...next };
  const { runId, text, filters, edited, mode, open } = state;
  try {
    localStorage.setItem(KEY, JSON.stringify({ runId, text, filters, edited, mode, open }));
  } catch {
    // storage full or blocked: the run is still shown for this page
  }
  listeners.forEach((listener) => listener());
}

function schedule() {
  window.clearTimeout(timer);
  if (state.run?.status === "running") timer = window.setTimeout(() => void refresh(), pollDelay);
}

export async function refresh() {
  const id = state.runId;
  if (!id) return;
  const mine = ++seq;
  try {
    const run = await finder.run(id);
    if (mine !== seq || id !== state.runId) return; // an older answer, or another run now
    const finished = state.run?.status === "running" && run.status !== "running";
    // The fields as the run read them: the AI's reading, with the student's own fields kept.
    set(finished || !state.filters ? { run, error: null, filters: readFields(run.filters) } : { run, error: null });
    if (finished) {
      const count = run.results.length;
      notify(
        run.status === "partial"
          ? `Search finished with partial results: ${count} found.`
          : run.status === "cancelled"
            ? "Search stopped."
            : run.status === "question"
              ? "Find has one question before searching."
              : `Search finished: ${count} found.`,
        { key: "finder", href: "/opportunities?find=1" },
      );
    }
  } catch (e) {
    // The last search shown belongs to another workspace, or is gone: start clean.
    if (mine === seq && !state.run && e instanceof ApiError && e.status === 400) set({ runId: null, open: null });
    else if (mine === seq) set({ error: (e as Error).message });
  }
  schedule();
}

function readFields(read: Filters): Filters {
  const current = state.filters;
  if (!current) return read;
  const kept = Object.fromEntries(state.edited.map((field) => [field, current[field]]));
  return { ...current, ...read, kinds: current.kinds, ...kept };
}

export function setDraft(next: { text?: string; filters?: Filters | null; mode?: Mode }) {
  set(next);
}

/** The student set a field by hand: it wins over the AI's reading until they reset it. */
export function editField(field: FieldName, filters: Filters) {
  set({ filters, edited: state.edited.includes(field) ? state.edited : [...state.edited, field] });
}

/** Let the AI read this field from the request again at the next Find. */
export function resetField(field: FieldName) {
  set({ edited: state.edited.filter((name) => name !== field) });
}

export function openResult(id: string | null) {
  set({ open: id });
}

export async function start(override?: { text?: string; filters?: Filters; mode?: Mode; noticeSeen?: boolean }) {
  if (state.starting) return; // a double click starts one search
  const text = override?.text ?? state.text;
  const filters = override?.filters ?? state.filters;
  const mode = override?.mode ?? state.mode;
  if (!filters) return;
  const edited = state.edited;
  const client_key = `k${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  seq++;
  set({ starting: true, error: null, text, filters, mode, open: null });
  try {
    const run = await finder.start({ text, filters, mode, client_key, edited, notice_seen: override?.noticeSeen ?? false });
    set({ runId: run.id, run, starting: false });
    schedule();
  } catch (e) {
    set({ starting: false, error: (e as Error).message });
  }
}

export async function cancel() {
  if (!state.runId) return;
  try {
    await finder.cancel(state.runId);
  } catch (e) {
    set({ error: (e as Error).message });
  }
  void refresh();
}

export function retry() {
  return start();
}

export function showRun(run: Run) {
  seq++;
  set({ runId: run.id, run, open: run.results[0]?.id ?? null });
  schedule();
}

let askedForLatest = false;
/**
 * Load the remembered run once when a view opens; nothing is started. The app opens at a new address
 * each time, where the browser remembers nothing, so then the workspace's last finished Find is shown.
 */
export function ensureLoaded() {
  if (state.runId) {
    if (!state.run) void refresh();
    return;
  }
  if (askedForLatest) return;
  askedForLatest = true;
  finder.latest().then(({ run }) => {
    if (!run || state.runId || state.starting || state.text) return;
    set({ runId: run.id, run, text: run.request_text ?? "", filters: state.filters ?? run.filters });
  }, () => undefined);
}

export function useFinder() {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => state,
  );
}

export function resetFinderForTests(delay = 1000) {
  window.clearTimeout(timer);
  pollDelay = delay;
  seq = 0;
  localStorage.removeItem(KEY);
  askedForLatest = false;
  state = load();
  listeners.forEach((listener) => listener());
}
