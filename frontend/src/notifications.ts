import { useSyncExternalStore } from "react";

/**
 * Temporary bottom-right notifications and the Activity list behind them. Notifications with the
 * same `key` replace each other (autosaves coalesce). A failure stays in Activity after its
 * notification fades, with its link back to the original target.
 */
export interface Notice {
  id: string;
  key: string;
  text: string;
  tone: "info" | "error";
  href?: string;
  action?: { label: string; run: () => void };
  at: number;
}

let toasts: Notice[] = [];
let activity: Notice[] = [];
let snapshot = { toasts, activity };
const listeners = new Set<() => void>();
const emit = () => { snapshot = { toasts, activity }; listeners.forEach((listener) => listener()); };
let counter = 0;

export function notify(text: string, options: { key?: string; tone?: "info" | "error"; href?: string; action?: Notice["action"]; ms?: number } = {}) {
  const notice: Notice = {
    id: `n${++counter}`, key: options.key ?? `n${counter}`, text, tone: options.tone ?? "info", href: options.href, action: options.action, at: Date.now(),
  };
  toasts = [...toasts.filter((item) => item.key !== notice.key), notice].slice(-3);
  activity = [notice, ...activity.filter((item) => item.key !== notice.key)].slice(0, 30);
  emit();
  const ms = options.ms ?? (notice.tone === "error" ? 8000 : 4000);
  window.setTimeout(() => dismissToast(notice.id), ms);
}

export function dismissToast(id: string) {
  const next = toasts.filter((item) => item.id !== id);
  if (next.length !== toasts.length) { toasts = next; emit(); }
}

export function clearActivity() {
  activity = activity.filter((item) => item.tone === "error" && Date.now() - item.at < 60_000);
  emit();
}

export function useNotifications() {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    () => snapshot,
  );
}

export function resetNotificationsForTests() {
  toasts = [];
  activity = [];
  emit();
}

/** The app-wide save state the status bar shows. */
let saveState: { state: "idle" | "saving" | "saved" | "failed"; at: number } = { state: "idle", at: 0 };
const saveListeners = new Set<() => void>();
export function setSaveState(state: "saving" | "saved" | "failed") {
  saveState = { state, at: Date.now() };
  saveListeners.forEach((listener) => listener());
}
export function useSaveState() {
  return useSyncExternalStore(
    (listener) => { saveListeners.add(listener); return () => saveListeners.delete(listener); },
    () => saveState,
  );
}
