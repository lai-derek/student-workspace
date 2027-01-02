import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { AI_CONNECTIONS, connectionNames, request, type AiConnected, type AiConnection } from "./api";
import { ErrorNote, Field } from "./kit";

/** The one saved AI model choice, shared by Assistant, the status bar and every AI action. */
export type Source = AiConnection;
export interface EffectiveModel {
  source: Source;
  model: string;
  origin: "run" | "saved" | "suggested";
}
export interface ModelProblem {
  problem: "no_connection" | "choose_connection" | "choose_model" | "model_unavailable";
  message: string;
  source: Source | null;
  alternatives: string[];
}
export interface ModelChoiceView {
  connection: Source | null;
  models: Partial<Record<Source, string>>;
  revision: number;
  updated_at: string | null;
  effective: EffectiveModel | null;
  problem: ModelProblem | null;
}

interface State {
  view?: ModelChoiceView;
  saving: boolean;
  error: string | null;
  // The last save that failed, so Retry repeats exactly it.
  failed?: { source: Source; model: string | null };
  // The last read of the status failed; a later read that works clears it.
  loadError?: string | null;
}

let state: State = { saving: false, error: null };
const listeners = new Set<() => void>();
function set(next: Partial<State>) {
  state = { ...state, ...next };
  listeners.forEach((listener) => listener());
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// Older servers, and tests with generic fetch stubs, may answer with a partial view.
function normalize(view: Partial<ModelChoiceView> | null | undefined): ModelChoiceView {
  return {
    connection: view?.connection ?? null,
    models: view?.models ?? {},
    revision: typeof view?.revision === "number" ? view.revision : 0,
    updated_at: view?.updated_at ?? null,
    effective: view?.effective && typeof view.effective.model === "string" ? view.effective : null,
    problem: view?.problem && typeof view.problem.message === "string"
      ? { ...view.problem, alternatives: view.problem.alternatives ?? [] } : null,
  };
}

let loading: Promise<void> | null = null;
export function refreshModelChoice(): Promise<void> {
  const before = state.view;
  loading ??= request<ModelChoiceView>("GET", "/api/ai/model-choice").then(
    (view) => {
      // A read started before a successful switch can finish after it.
      if (state.view === before) set({ view: normalize(view), loadError: null });
    },
    (reason: Error) => {
      if (state.view === before) set({ error: reason.message, loadError: reason.message });
    },
  ).finally(() => { loading = null; });
  return loading;
}

export async function saveModelChoice(source: Source, model: string | null): Promise<void> {
  set({ saving: true, error: null, failed: undefined });
  try {
    const view = await request<ModelChoiceView>("POST", "/api/ai/model-choice", {
      source, model, expect_revision: state.view?.revision ?? null,
    });
    set({ view: normalize(view), saving: false, loadError: null });
  } catch (reason) {
    set({
      saving: false,
      failed: { source, model },
      error: reason instanceof Error ? reason.message : "The model choice could not be saved.",
    });
    // Another window may have saved first: show its choice, keep the failure visible.
    void refreshModelChoice();
  }
}

export function resetModelChoiceForTests() {
  state = { saving: false, error: null };
  loading = null;
}

/** The shared choice. `load: false` only reads what another view already loaded. */
export function useModelChoice({ load = true }: { load?: boolean } = {}) {
  const snapshot = useSyncExternalStore(subscribe, () => state);
  useEffect(() => {
    if (load && !snapshot.view && !loading) void refreshModelChoice();
  }, [load, snapshot.view]);
  return snapshot;
}

/**
 * What the status bar says about AI. It tells apart a state still loading, a status the app
 * couldn't read, a provider that's connected but needs a model, and a confirmed lack of a
 * connection, so the footer never says "not connected" while AI work is succeeding.
 */
export function footerLabel(snapshot: Pick<State, "view" | "loadError">): string {
  const { view, loadError } = snapshot;
  if (!view) return loadError ? "AI status unavailable" : "AI: checking…";
  const label = effectiveLabel(view);
  if (view.effective) return `AI: ${label}`;
  if (view.problem?.problem === "choose_connection") return "AI: choose a connection";
  if (view.problem && view.problem.problem !== "no_connection") return "AI: choose a model";
  return "AI not connected";
}

/** The model in use, for the status bar and progress lines. */
export function effectiveLabel(view?: ModelChoiceView): string {
  if (!view) return "";
  if (view.problem?.problem === "choose_connection") return "Choose a connection";
  if (!view.effective) return view.problem ? "Choose a model" : "";
  return view.effective.model;
}

/**
 * The chooser at the top of Assistant: the saved connection and model, a pending save and a
 * recoverable failure. Changing it affects runs started afterwards, never a running one.
 */
export function ModelChooser({ connected }: { connected: AiConnected }) {
  const { view, saving, error, failed } = useModelChoice();
  const sources = AI_CONNECTIONS.filter((name) => connected[name]);
  // A failed save must leave the selector on the service that will receive the next request.
  const selected = view?.effective?.source ?? view?.connection;
  const shown = selected && connected[selected] ? selected : sources.length === 1 ? sources[0] : null;
  const [listed, setListed] = useState<{ source: Source; models: string[] }>();
  const models = listed?.source === shown ? listed.models : [];
  const [listError, setListError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setListError(null);
    if (!shown) return;
    request<{ models: string[] }>("GET", "/api/ai/models/" + shown).then(
      (value) => { if (active) setListed({ source: shown, models: value.models }); },
      (reason: Error) => { if (active) setListError(reason.message); },
    );
    return () => { active = false; };
  }, [shown]);

  const retry = useCallback(() => {
    if (failed) void saveModelChoice(failed.source, failed.model);
  }, [failed]);

  if (!sources.length) return null;
  const saved = shown ? view?.models[shown] ?? "" : "";
  const effective = view?.effective;
  const needsConnection = view?.problem?.problem === "choose_connection";
  // A saved model the connection no longer lists stays visible, so it can be replaced by hand.
  const options = saved && !models.includes(saved) ? [saved, ...models] : models;
  return (
    <section className="model-chooser" aria-label="AI model">
      {(sources.length > 1 || needsConnection) && (
        <Field label="Connection">
          <select value={needsConnection ? "" : shown ?? ""} disabled={saving} onChange={(event) => {
            // Its own saved model comes with it, or the recommended one.
            const chosen = event.target.value as Source;
            void saveModelChoice(chosen, view?.models[chosen] ?? null);
          }}>
            {(needsConnection || !shown) && <option value="" disabled>Choose a connection</option>}
            {sources.map((name) => <option key={name} value={name}>{connectionNames[name]}</option>)}
          </select>
        </Field>
      )}
      <Field label="Model">
        <select
          value={saved}
          disabled={saving || !shown}
          onChange={(event) => { if (shown) void saveModelChoice(shown, event.target.value || null); }}
        >
          <option value="">{effective?.origin === "suggested" && effective.source === shown
            ? `Recommended (${effective.model})` : "Choose a model"}</option>
          {options.map((name) => (
            <option key={name} value={name}>{name}{name === saved && !models.includes(name) && models.length ? " (not offered)" : ""}</option>
          ))}
        </select>
      </Field>
      <p className="muted" role="status">
        {saving ? "Saving…" : effective ? "" : view?.problem?.message ?? ""}
      </p>
      {view?.problem && !!view.problem.alternatives.length && (
        <p className="muted">Offered: {view.problem.alternatives.slice(0, 8).join(", ")}</p>
      )}
      <ErrorNote error={listError} />
      {error && (
        <div role="alert" className="error-note">
          {error} {failed && <button type="button" className="link" onClick={retry}>Retry</button>}
        </div>
      )}
    </section>
  );
}
