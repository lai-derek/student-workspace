import { useEffect, useState, type FormEvent } from "react";
import { Button, ErrorNote, Field } from "../kit";
import {
  finder,
  openingLabels,
  type Estimate,
  type Filters,
  type Interpretation,
  type Kind,
  type Result,
  type SavedItem,
  type Settings,
} from "./client";
import ResultDetail, { SavedView } from "./ResultDetail";
import { SkillsInResults, SkillsToExplore } from "./Skills";
import { cancel, ensureLoaded, openResult, retry, setDraft, showRun, start, useFinder } from "./store";

const ORIGIN: Record<string, string> = { request: "From your request", profile: "From your opportunity profile" };
const SOURCE_LABELS: Record<string, string> = { local: "Collected roles and saved companies", web: "Web search", manual: "Company website" };
const STATUS_LABELS: Record<string, string> = {
  ok: "checked",
  running: "searching…",
  waiting: "waiting",
  empty: "searched, nothing found",
  off: "off",
  not_configured: "not set up",
  rate_limited: "asked us to slow down; showing what was found",
  timeout: "took too long; showing what was found",
  unavailable: "couldn't be reached",
  failed: "had a problem; showing what was found",
  partial: "partly finished",
  exhausted: "reached its limit",
  blocked: "nothing sent",
  cancelled: "stopped",
  skipped: "not used",
};

const defaultFilters = (kinds: Kind[]): Filters => ({
  location: null,
  term: null,
  interests: [],
  category: null,
  kinds,
  engagement: [],
  smaller_companies: false,
  hands_on: false,
  include_closed: false,
});

function words(list: string[]) {
  return list.join(", ");
}

function toList(text: string) {
  return text.split(",").map((part) => part.trim()).filter(Boolean).slice(0, 12);
}

/** Find roles and companies: one shared search, shown wherever it was opened. */
export default function FindPanel({ companiesOnly = false }: { companiesOnly?: boolean }) {
  const state = useFinder();
  const kinds: Kind[] = companiesOnly ? ["company"] : ["role", "company"];
  const shared = state.filters ?? defaultFilters(kinds);
  // Outreach searches for companies; the run and its other filters are the same everywhere.
  const filters = companiesOnly ? { ...shared, kinds } : shared;
  const [read, setRead] = useState<Pick<Interpretation, "origins" | "notes" | "question"> | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [interests, setInterests] = useState(words(filters.interests));
  const [error, setError] = useState<string | null>(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [only, setOnly] = useState<string[] | null>(null);
  const run = state.run;
  const running = run?.status === "running" || state.starting;

  useEffect(() => {
    ensureLoaded();
    const controller = new AbortController();
    finder.settings(controller.signal).then(setSettings, () => undefined);
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (state.mode !== "combined" || !state.filters) {
      setEstimate(null);
      return;
    }
    let live = true;
    finder.estimate(state.filters, "combined").then((next) => live && setEstimate(next), () => undefined);
    return () => {
      live = false;
    };
  }, [state.mode, state.filters]);

  function update(next: Partial<Filters>) {
    setDraft({ filters: { ...filters, ...next } });
  }

  async function interpret(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const result = await finder.interpret(state.text);
      const next = companiesOnly ? { ...result.filters, kinds: ["company"] as Kind[] } : result.filters;
      setDraft({ filters: next });
      setInterests(words(next.interests));
      setRead(result);
      setSettings(result.settings);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function useWeb(on: boolean) {
    setError(null);
    if (on && settings && !settings.external_search) {
      try {
        setSettings(await finder.setExternal(true));
      } catch (e) {
        setError((e as Error).message);
        return;
      }
    }
    setDraft({ mode: on ? "combined" : "local", filters });
  }

  async function readCompany(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      showRun(await finder.companyUrl(url.trim(), filters));
      setUrl("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const title = companiesOnly ? "Find companies" : "Find roles and companies";
  return (
    <section className="card finder" aria-label={title}>
      <h2>{title}</h2>
      <form onSubmit={interpret}>
        <Field label="What are you looking for?">
          <textarea
            rows={2}
            value={state.text}
            placeholder="For example: hands-on analog engineering work near Los Angeles this summer, at smaller companies"
            onChange={(e) => setDraft({ text: e.target.value })}
          />
        </Field>
        <Button type="submit" size="small" disabled={busy}>Read my request</Button>
      </form>
      {read?.question && <p className="finder-question">{read.question}</p>}
      {read?.notes.map((note) => <p key={note} className="small muted">{note}</p>)}
      <fieldset className="finder-filters">
        <legend>Filters</legend>
        <Field label="Location" hint={ORIGIN[read?.origins.location ?? ""]}>
          <input value={filters.location ?? ""} onChange={(e) => update({ location: e.target.value || null })} />
        </Field>
        <Field label="Term" hint={ORIGIN[read?.origins.term ?? ""]}>
          <input value={filters.term ?? ""} placeholder="summer 2027" onChange={(e) => update({ term: e.target.value || null })} />
        </Field>
        <Field
          label="Interests"
          hint={`${ORIGIN[read?.origins.interests ?? ""] ?? "Comma-separated"}. These words are what web search would receive.`}
        >
          <input
            value={interests}
            onChange={(e) => setInterests(e.target.value)}
            onBlur={() => update({ interests: toList(interests) })}
          />
        </Field>
        <div className="row">
          {!companiesOnly && (["role", "company"] as Kind[]).map((kind) => (
            <label key={kind} className="small">
              <input
                type="checkbox"
                checked={filters.kinds.includes(kind)}
                onChange={(e) => {
                  const next = e.target.checked ? [...filters.kinds, kind] : filters.kinds.filter((item) => item !== kind);
                  if (next.length) update({ kinds: next });
                }}
              />{" "}
              {kind === "role" ? "Roles" : "Companies without a posting too"}
            </label>
          ))}
          <label className="small">
            <input type="checkbox" checked={filters.smaller_companies} onChange={(e) => update({ smaller_companies: e.target.checked })} />{" "}
            Smaller companies
          </label>
          <label className="small">
            <input type="checkbox" checked={filters.include_closed} onChange={(e) => update({ include_closed: e.target.checked })} />{" "}
            Include closed listings
          </label>
        </div>
      </fieldset>
      <div className="finder-web">
        <label className="small">
          <input
            type="checkbox"
            checked={state.mode === "combined"}
            disabled={!settings?.configured}
            onChange={(e) => void useWeb(e.target.checked)}
          />{" "}
          Also search the web with {settings?.provider ?? "Exa"}
        </label>
        {settings && !settings.configured && (
          <p className="small muted">
            Web search needs an Exa key in the EXA_API_KEY environment variable. You can enter a company's website below instead.
          </p>
        )}
        {state.mode === "combined" && estimate && (
          <div className="small finder-preflight" aria-label="What web search sends">
            <p>
              Up to {estimate.searches} searches of {estimate.results_per_search} results, reading up to {estimate.companies_read}{" "}
              companies and {estimate.pages_per_company} pages each ({estimate.most_calls} calls at most).
            </p>
            <p>Sent: {estimate.queries.map((query) => `“${query}”`).join(", ") || "nothing yet"}. {estimate.sent}</p>
            <p className="muted">{estimate.price_note}</p>
          </div>
        )}
      </div>
      <div className="row">
        <Button variant="primary" disabled={running} onClick={() => void start({ filters: { ...filters, interests: toList(interests) } })}>
          {state.starting ? "Starting…" : "Search"}
        </Button>
        {run?.status === "running" && <Button onClick={() => void cancel()}>Cancel</Button>}
        {run && (run.status === "partial" || run.status === "cancelled") && (
          <Button onClick={() => void retry()}>Try again</Button>
        )}
      </div>
      <details className="finder-manual">
        <summary>Enter a company website</summary>
        <form onSubmit={readCompany} className="row">
          <Field label="Company website">
            <input type="url" value={url} placeholder="https://" onChange={(e) => setUrl(e.target.value)} />
          </Field>
          <Button type="submit" size="small" disabled={busy || !url.trim()}>Read the site</Button>
        </form>
      </details>
      <ErrorNote error={error ?? state.error} onClose={() => setError(null)} />
      {run && <Progress />}
      {run && !running && run.results.length > 0 && <SkillsInResults runId={run.id} onShowRoles={setOnly} />}
      {run && only && (
        <p className="small" role="status">
          Showing {only.length} related {only.length === 1 ? "role" : "roles"}.{" "}
          <Button size="small" variant="ghost" onClick={() => setOnly(null)}>Show all results</Button>
        </p>
      )}
      {run && run.results.length > 0 && (
        <Shortlist results={only ? run.results.filter((result) => only.includes(result.id)) : run.results} open={state.open} />
      )}
      {run && !running && run.results.length === 0 && run.explanation && <p className="empty">{run.explanation}</p>}
      <SkillsToExplore />
      <SavedIdeas />
    </section>
  );
}

function Progress() {
  const { run } = useFinder();
  if (!run) return null;
  return (
    <div className="small finder-progress" role="status">
      <p>
        {run.status === "running" ? "Searching…" : run.status === "cancelled" ? "Stopped." : run.status === "partial" ? "Finished with partial results." : "Search finished."}{" "}
        {run.results.length} found{run.duplicates ? `, ${run.duplicates} duplicate${run.duplicates === 1 ? "" : "s"} combined` : ""}.
      </p>
      <ul className="plain">
        {Object.entries(run.sources).map(([name, source]) => (
          <li key={name}>
            {SOURCE_LABELS[name] ?? name}: {STATUS_LABELS[source.status] ?? source.status}
            {source.detail && ` · ${source.detail}`}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Shortlist({ results, open }: { results: Result[]; open: string | null }) {
  return (
    <ol className="finder-results" aria-label="Shortlist">
      {results.map((result) => (
        <li key={result.id}>
          <button
            type="button"
            className={`opportunity ${open === result.id ? "selected" : ""}`}
            aria-expanded={open === result.id}
            onClick={() => openResult(open === result.id ? null : result.id)}
          >
            <strong>{result.title ?? result.employer}</strong>
            <span className="small muted">
              {result.title ? `${result.employer} · ` : "Company · "}
              {openingLabels[result.opening]}
              {result.new && " · New since last search"}
              {result.observed_at && ` · Seen ${result.observed_at.slice(0, 10)}`}
            </span>
            {result.fit && <span className="small">{result.fit.summary}</span>}
          </button>
          {open === result.id && <ResultDetail result={result} />}
        </li>
      ))}
    </ol>
  );
}

function SavedIdeas() {
  const [items, setItems] = useState<SavedItem[] | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    finder.saved(controller.signal).then(setItems, () => setItems([]));
    return () => controller.abort();
  }, [open]);
  return (
    <details className="finder-manual" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>Saved ideas</summary>
      {open && !items && <p className="small muted">Loading saved ideas…</p>}
      {items?.length === 0 && <p className="small muted">Nothing saved from a search yet.</p>}
      {items?.map((item) => <SavedView key={item.id} item={item} />)}
    </details>
  );
}
