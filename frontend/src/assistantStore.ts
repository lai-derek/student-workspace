// In-memory store for background Assistant run notifications so moving to
// another screen or task does not hijack navigation and surfaces a quiet
// accessible Ready link at the app level.
import { useSyncExternalStore } from "react";

export interface ReadyAssistantRun {
  id: string;
  label: string;
  error?: string;
}

let readyRuns: ReadyAssistantRun[] = [];
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

export function publishReadyAssistantRun(run: ReadyAssistantRun): void {
  readyRuns = [...readyRuns.filter((item) => item.id !== run.id), run];
  emit();
}

export function dismissReadyAssistantRun(runId: string): void {
  const next = readyRuns.filter((item) => item.id !== runId);
  if (next.length === readyRuns.length) return;
  readyRuns = next;
  emit();
}

export function useReadyAssistantRuns(): ReadyAssistantRun[] {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => readyRuns,
    () => readyRuns,
  );
}

export function resetAssistantStore(): void {
  readyRuns = [];
  emit();
}
