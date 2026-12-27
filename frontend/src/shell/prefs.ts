import { useEffect, useSyncExternalStore } from "react";
import { request } from "../api";

/** Workspace display preferences (theme, sidebar, tracker view and pins, Assistant geometry). */
export interface UiPreferences {
  theme: "system" | "light" | "dark";
  sidebar: "expanded" | "collapsed";
  tracker_view: "board" | "table";
  tracker_pins: string[];
  tracker_order: Record<string, string[]>;
  tracker_opened: Record<string, string>;
  assistant_geometry: { x: number; y: number; width: number; height: number; minimized?: boolean } | null;
  revision: number;
}

export const DEFAULT_PREFERENCES: UiPreferences = {
  theme: "system",
  sidebar: "expanded",
  tracker_view: "board",
  tracker_pins: [],
  tracker_order: {},
  tracker_opened: {},
  assistant_geometry: null,
  revision: 0,
};

let state: { prefs: UiPreferences; loaded: boolean; error: string | null } = {
  prefs: DEFAULT_PREFERENCES, loaded: false, error: null,
};
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((listener) => listener());
let loading: Promise<void> | null = null;

function normalize(value: Partial<UiPreferences> | null | undefined): UiPreferences {
  return { ...DEFAULT_PREFERENCES, ...(value && typeof value === "object" ? value : {}) };
}

export function loadPreferences(): Promise<void> {
  loading ??= request<UiPreferences>("GET", "/api/ui-preferences").then(
    (prefs) => { state = { prefs: normalize(prefs), loaded: true, error: null }; emit(); },
    () => { state = { ...state, loaded: true }; emit(); },
  ).finally(() => { loading = null; });
  return loading;
}

/** Change preferences at once on screen; the save follows. A failed save is reported, not reverted. */
export async function setPreferences(changes: Partial<Omit<UiPreferences, "revision">>): Promise<void> {
  state = { ...state, prefs: { ...state.prefs, ...changes } };
  emit();
  try {
    const saved = await request<UiPreferences>("POST", "/api/ui-preferences", { changes });
    state = { ...state, prefs: { ...normalize(saved), ...changes }, error: null };
  } catch (reason) {
    state = { ...state, error: reason instanceof Error ? reason.message : "The display preference wasn't saved." };
  }
  emit();
}

/** Note when an application was opened. The app can start on its page, before the saved times are
 * read, and saving then would drop every other application's time. */
export async function recordOpened(id: string): Promise<void> {
  if (!state.loaded) await loadPreferences();
  await setPreferences({ tracker_opened: { ...state.prefs.tracker_opened, [id]: new Date().toISOString() } });
}

/** Tests that look at a non-default layout start with it loaded. */
export function seedPreferencesForTests(changes: Partial<UiPreferences>) {
  state = { prefs: { ...DEFAULT_PREFERENCES, ...changes }, loaded: true, error: null };
  emit();
}

export function resetPreferencesForTests() {
  state = { prefs: DEFAULT_PREFERENCES, loaded: false, error: null };
  loading = null;
}

export function usePreferences() {
  const snapshot = useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    () => state,
  );
  useEffect(() => {
    if (!snapshot.loaded && !loading) void loadPreferences();
  }, [snapshot.loaded]);
  return snapshot;
}

/** Follow Windows appearance unless the student chose Light or Dark. */
export function useAppliedTheme(theme: UiPreferences["theme"]) {
  useEffect(() => {
    const root = document.documentElement;
    const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    const apply = () => {
      root.dataset.theme = theme === "system" ? (media?.matches ? "dark" : "light") : theme;
      root.dataset.themePreference = theme;
    };
    apply();
    media?.addEventListener?.("change", apply);
    return () => media?.removeEventListener?.("change", apply);
  }, [theme]);
}
