import { useSyncExternalStore } from "react";
import { notify } from "../notifications";
import { finder, type Filters, type Mode, type Run } from "./client";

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
  mode: Mode;
  open: string | null;
  starting: boolean;
  error: string | null;
}

const KEY = "student-workspace.finder";
function load(): State {
  const empty: State = { runId: null, run: null, text: "", filters: null, mode: "local", open: null, starting: false, error: null };
  try {
    const saved = JSON.parse(sessionStorage.getItem(KEY) ?? "null");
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
  const { runId, text, filters, mode, open } = state;
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ runId, text, filters, mode, open }));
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
    set({ run, error: null });
    if (finished) {
      const count = run.results.length;
      notify(
        run.status === "partial"
          ? `Search finished with partial results: ${count} found.`
          : run.status === "cancelled" ? "Search stopped." : `Search finished: ${count} found.`,
        { key: "finder", href: "/opportunities?find=1" },
      );
    }
  } catch (e) {
    if (mine === seq) set({ error: (e as Error).message });
  }
  schedule();
}

export function setDraft(next: { text?: string; filters?: Filters | null; mode?: Mode }) {
  set(next);
}

export function openResult(id: string | null) {
  set({ open: id });
}

export async function start(override?: { text?: string; filters?: Filters; mode?: Mode }) {
  if (state.starting) return; // a double click starts one search
  const text = override?.text ?? state.text;
  const filters = override?.filters ?? state.filters;
  const mode = override?.mode ?? state.mode;
  if (!filters) return;
  const client_key = `k${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  seq++;
  set({ starting: true, error: null, text, filters, mode, open: null });
  try {
    const run = await finder.start({ text, filters, mode, client_key });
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

/** Load the remembered run once when a view opens; nothing is started. */
export function ensureLoaded() {
  if (state.runId && !state.run) void refresh();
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
  sessionStorage.removeItem(KEY);
  state = load();
  listeners.forEach((listener) => listener());
}
