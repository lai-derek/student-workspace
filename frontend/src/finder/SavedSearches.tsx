// Saved searches. Each can run weekly once the student turns it on, with its own web search limit;
// a weekly run shows only roles the search hadn't found before and never saves, applies or sends.
import { useEffect, useId, useState } from "react";
import { Button, ErrorNote } from "../kit";
import { finder, type Run, type SavedSearch } from "./client";
import { showRun } from "./store";

let cached: SavedSearch[] | null = null;
const listeners = new Set<(list: SavedSearch[]) => void>();
function setCached(list: SavedSearch[]) {
  cached = list;
  listeners.forEach((listener) => listener(list));
}
export function resetSavedSearchesForTests() {
  cached = null;
  listeners.clear();
}

function useSaved(): SavedSearch[] | null {
  const [list, setList] = useState<SavedSearch[] | null>(cached);
  useEffect(() => {
    listeners.add(setList);
    if (cached === null) finder.savedSearches().then(setCached, () => setCached([]));
    return () => {
      listeners.delete(setList);
    };
  }, []);
  return list;
}

// A request longer than this shows its start, with the whole of it one press away.
const SHORT = 140;

/** A saved search's name in full, or for a very long request its start with a button that shows all
 * of it on the same screen, by mouse or keyboard. */
function SearchName({ name }: { name: string }) {
  const [whole, setWhole] = useState(false);
  const id = useId();
  if (name.length <= SHORT) return <strong className="finder-search-name">{name}</strong>;
  const cut = name.slice(0, SHORT);
  const start = cut.slice(0, Math.max(cut.lastIndexOf(" "), 60)).replace(/[\s,.;:]+$/, "");
  return (
    <span className="finder-search-name">
      <strong id={id}>{whole ? name : `${start}…`}</strong>{" "}
      <button type="button" className="link" aria-expanded={whole} aria-controls={id} onClick={() => setWhole(!whole)}>
        {whole ? "Show less" : "Show the whole request"}
      </button>
    </span>
  );
}

export function SaveSearchButton({ run }: { run: Run }) {
  const list = useSaved();
  const [error, setError] = useState<string | null>(null);
  const saved = list?.some((search) => search.text === run.request_text);
  if (run.saved_search) return null;
  return (
    <>
      <Button
        size="small"
        variant="ghost"
        disabled={saved}
        onClick={() =>
          finder.saveSearch(run.id).then(
            (search) => setCached([...(list ?? []), search]),
            (e: Error) => setError(e.message),
          )
        }
      >
        {saved ? "Search saved" : "Save this search"}
      </Button>
      <ErrorNote error={error} onClose={() => setError(null)} />
    </>
  );
}

export function SavedSearches() {
  const list = useSaved();
  const [error, setError] = useState<string | null>(null);
  if (!list || list.length === 0) return null;

  function change(search: SavedSearch, body: { weekly?: boolean; max_web_calls?: number }) {
    setError(null);
    finder.updateSearch(search.id, body).then(
      (next) => setCached(list!.map((row) => (row.id === next.id ? next : row))),
      (e: Error) => setError(e.message),
    );
  }

  async function open(search: SavedSearch) {
    if (!search.last_run_id) return;
    try {
      showRun(await finder.run(search.last_run_id));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <details className="finder-manual" open>
      <summary>Saved searches</summary>
      <p className="small muted">
        A weekly run is off until you turn it on. Once on, it runs this Find about once a week by itself, within its web
        search limit and your daily AI limit, and shows only roles it hadn't found before. It never saves, applies or
        sends anything.
      </p>
      <ul className="plain small finder-saved-searches">
        {list.map((search) => (
          <li key={search.id}>
            <SearchName name={search.name} />
            {!search.damaged && <div className="row">
              <label>
                <input type="checkbox" checked={search.weekly} onChange={(e) => change(search, { weekly: e.target.checked })} />{" "}
                Run weekly
              </label>
              <label>
                Web search calls per run{" "}
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={search.max_web_calls}
                  aria-label={`Web search calls per run for ${search.name}`}
                  onChange={(e) => {
                    const value = Number(e.target.value);
                    if (value >= 1 && value <= 100) change(search, { max_web_calls: value });
                  }}
                />
              </label>
            </div>}
            {!search.damaged && <p className="muted">
              {search.last_run ? `Last run ${search.last_run.slice(0, 10)}` : "Not run yet"}
              {search.last_run && search.last_status === "failed" ? " (it failed)" : ""}
              {search.last_run && search.last_status === "question" ? " (it didn't search; the next run will)" : ""}
              {search.weekly && search.next_run ? ` · next about ${search.next_run.slice(0, 10)}` : ""}
              {!search.weekly && " · weekly run off"}
            </p>}
            <div className="row">
              {search.last_run_id && (
                <Button size="small" onClick={() => void open(search)}>
                  {search.new.length} new {search.new.length === 1 ? "role" : "roles"}
                </Button>
              )}
              <Button
                size="small"
                variant="ghost"
                onClick={() => finder.removeSearch(search.id).then(setCached, (e: Error) => setError(e.message))}
              >
                Remove
              </Button>
            </div>
          </li>
        ))}
      </ul>
      <ErrorNote error={error} onClose={() => setError(null)} />
    </details>
  );
}
