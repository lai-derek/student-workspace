// The opportunity board: recommendations, the student's board, and the whole collection.
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { moment } from "../opportunities/parts";
import OpportunityTable from "../opportunities/OpportunityTable";
import { Link, useSearchParams } from "react-router";
import { Button, ErrorNote, Field, Menu, sentence, words } from "../kit";
import { normalizeFailure, type Failure } from "../api";
import { useOnSectionReturn, useSectionVisible } from "../sectionVisibility";
import { FailureNotice } from "./PreparationCard";
import AddPosting from "../opportunities/AddPosting";
import FindPanel from "../finder/FindPanel";
import BoardDetailView from "../opportunities/BoardDetailView";
import ExploreDetail from "../opportunities/ExploreDetail";
import Outreach from "../opportunities/Outreach";
import StageSlider from "../opportunities/StageSlider";
import DismissedNote, { type Dismissed } from "../opportunities/DismissedNote";
import RecommendedDetail from "../opportunities/RecommendedDetail";
import { homeWindows, type HomeWindow } from "../opportunities/homeClient";
import {
  discovery,
  isCollecting,
  isExplore,
  isRecommended,
  type BoardDetail,
  type CollectionProgress,
  type CollectionSummary,
  type HistoryEvent,
  type Options,
  type Page,
  type PostingLookup,
  type RecommendedItem,
} from "../opportunities/client";

const VIEWS = [
  ["find", "Find"],
  ["recommended", "For you"],
  ["active", "Saved"],
  ["explore", "All roles"],
  ["outreach", "Outreach"],
  ["waiting", "Waiting"],
  ["dismissed", "Dismissed"],
  ["history", "Done"],
] as const;
// Shown only while they hold something, or when a link opens one.
const OCCASIONAL = new Set(["waiting", "dismissed", "history"]);

function OpportunityTabs({ view, counts = {} }: { view: string; counts?: Record<string, number> }) {
  const [, setParams] = useSearchParams();
  return (
    <div className="tabs" role="tablist" aria-label="Opportunity views">
      {VIEWS.map(([key, label]) => {
        const count = counts[key] ?? (key === "recommended" ? counts.home : undefined);
        if (OCCASIONAL.has(key) && !count && view !== key) return null;
        return (
          <button
            key={key}
            role="tab"
            aria-selected={view === key}
            className={`tab ${view === key ? "active" : ""}`}
            onClick={() => setParams({ view: key })}
          >
            {label}
            {count ? ` (${count.toLocaleString("en-US")})` : ""}
          </button>
        );
      })}
    </div>
  );
}

const FILTERS: Record<string, string[]> = {
  board: ["search", "availability", "application_status", "board_state"],
  explore: ["search", "engagement_type", "screening_state", "lane", "uncapped", "personalized"],
};

export default function Opportunities() {
  const [params] = useSearchParams();
  const view = params.get("view");
  // A link to a posting, or to a list, opens it. Otherwise the page starts with Find.
  if (view === "find" || params.get("find") === "1" || (!view && !params.has("item") && !params.has("add") && !params.has("window"))) return <FindView />;
  if (view === "outreach") return <OutreachView />;
  return <OpportunityBoard />;
}

/** How many roles each tab holds, read again when the student comes back to the page. */
function useCounts() {
  const [counts, setCounts] = useState<Record<string, number>>({});
  const load = useCallback(() => void discovery.counts().then(setCounts, () => undefined), []);
  useEffect(load, [load]);
  useOnSectionReturn(load);
  return [counts, load] as const;
}

function OutreachView() {
  const [counts] = useCounts();
  return (
    <>
      <h1>Opportunities</h1>
      <OpportunityTabs view="outreach" counts={counts} />
      <Outreach />
    </>
  );
}

function FindView() {
  const [counts, load] = useCounts();
  return (
    <>
      <h1>Opportunities</h1>
      <OpportunityTabs view="find" counts={counts} />
      <StageSlider onChanged={load} />
      <FindPanel />
    </>
  );
}

function OpportunityBoard() {
  const [params, setParams] = useSearchParams();
  const rawView = params.get("view")?.toLowerCase();
  // A link may use a list's shown name, such as "saved". One that names no list opens For you.
  const view = rawView === "all" ? rawView
    : VIEWS.find(([key, label]) => rawView === key || rawView === label.toLowerCase())?.[0] ?? "recommended";
  const windowParam = params.get("window") ?? "";
  const selected = params.get("item");
  const [pageState, setPageState] = useState<{ query: string; page: Page } | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [options, setOptions] = useState<Options | null>(null);
  const [history, setHistory] = useState<HistoryEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState<Dismissed | null>(null);
  const [adding, setAdding] = useState(params.get("add") === "1");
  const [progress, setProgress] = useState<CollectionProgress>();
  const [startingCollection, setStartingCollection] = useState(false);
  const [generation, setGeneration] = useState(0);
  const [pollGeneration, setPollGeneration] = useState(0);
  const itemsRequestRef = useRef(0);
  const wasRunningRef = useRef(false);
  const reload = useCallback(() => setGeneration((n) => n + 1), []);
  const visible = useSectionVisible();

  // The list depends on every parameter except which item is open.
  const listParams = new URLSearchParams(params);
  listParams.delete("item");
  listParams.delete("add");
  if (view !== "recommended") listParams.delete("window");
  listParams.set("view", view);
  const query = listParams.toString();

  useEffect(() => {
    let active = true;
    discovery.options().then(
      (next) => {
        if (active) setOptions(next);
      },
      (e: Error) => {
        if (active) setError(e.message);
      },
    );
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const requestId = ++itemsRequestRef.current;
    setError(null);
    discovery.items(new URLSearchParams(query), controller.signal).then(
      (next) => {
        if (controller.signal.aborted || requestId !== itemsRequestRef.current) return;
        setPageState({ query, page: next });
      },
      (e: Error) => {
        if (controller.signal.aborted || requestId !== itemsRequestRef.current || e.name === "AbortError") return;
        setError(e.message);
      },
    );
    return () => controller.abort();
  }, [query, generation]);

  useEffect(() => {
    let active = true;
    discovery.counts(windowParam || undefined).then(
      (next) => {
        if (active) setCounts(next);
      },
      () => {
        if (active) setCounts({});
      },
    );
    return () => {
      active = false;
    };
  }, [generation, windowParam]);

  useEffect(() => {
    let active = true;
    if (view === "history") {
      discovery.history().then(
        (next) => {
          if (active) setHistory(next);
        },
        () => {
          if (active) setHistory([]);
        },
      );
    }
    return () => {
      active = false;
    };
  }, [view, generation]);

  useEffect(() => {
    if (!visible) return;
    let active = true;
    let timer: number | undefined;
    const update = () => {
      discovery.collectionProgress().then(
        (result) => {
          if (!active) return;
          setProgress(result);
          if (isCollecting(result)) {
            wasRunningRef.current = true;
            timer = window.setTimeout(update, 1500);
          } else if (wasRunningRef.current) {
            wasRunningRef.current = false;
            reload();
          }
        },
        (e: Error) => {
          if (active && wasRunningRef.current) {
            setError(e.message);
            timer = window.setTimeout(update, 2500);
          }
        },
      );
    };
    update();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [pollGeneration, reload, visible]);
  useOnSectionReturn(reload);

  async function collect() {
    setStartingCollection(true);
    setError(null);
    try {
      const result = await discovery.collect();
      setProgress(result);
      if (isCollecting(result)) {
        wasRunningRef.current = true;
        setPollGeneration((n) => n + 1);
      } else {
        reload();
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setStartingCollection(false);
    }
  }

  async function pause() {
    setError(null);
    try {
      setProgress(await discovery.pauseCollection());
      setPollGeneration((n) => n + 1);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const go = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next);
  };

  const current =
    pageState &&
    pageState.query === query &&
    (pageState.page.view === view || (view === "recommended" && pageState.page.view === "home"))
      ? pageState.page
      : null;
  const collection = view === "explore" ? (current?.summary ?? null) : null;
  const activeWindow = (windowParam || current?.window || "3d") as HomeWindow;
  const offset = Number(params.get("offset") ?? 0);
  const open = selected ?? current?.items[0]?.opportunity_id ?? null;
  const listedItem = current?.items.find((i) => i.opportunity_id === open);
  const offPageOrMoved = Boolean(selected && current && !listedItem);
  const collectionFailures: Failure[] = [];
  {
    const seen = new Set<string>();
    for (const raw of [progress?.failure, progress?.evaluation?.failure, current?.evaluation_failure, current?.failure]) {
      const failure = normalizeFailure(raw as unknown);
      if (!failure) continue;
      const key = `${failure.reason}|${failure.message}`;
      if (seen.has(key)) continue;
      seen.add(key);
      collectionFailures.push(failure);
    }
  }

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <h1 className="grow" style={{ margin: 0 }}>
          Opportunities
        </h1>
        <Button disabled={startingCollection || isCollecting(progress)} onClick={() => void collect()}>
          {progress?.status === "paused" ? "Continue checking" : "Check for new roles"}
        </Button>
        {isCollecting(progress) && (
          <Button disabled={progress?.status === "pausing"} onClick={() => void pause()}>
            {progress?.status === "pausing" ? "Pausing…" : "Pause"}
          </Button>
        )}
        <Button onClick={() => setAdding(!adding)}>
          {adding ? "Close" : "Add a posting"}
        </Button>
        <Menu label="More ways to update opportunities">
          <Link to="/assistant?task=opportunity_refresh">Pick again with AI</Link>
          <Link to="/assistant?task=opportunity_profile">Change what I'm looking for</Link>
        </Menu>
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {progress && progress.status !== "idle" && (
        <div className="row small" role="status" style={{ alignItems: "baseline" }}>
          <p style={{ margin: 0 }}>{progress.status === "running" ? "Checking job sites…" :
            progress.status === "pausing" ? "Pausing…" :
            progress.status === "paused" ? "Paused ·" :
            progress.status === "completed" ? "Up to date." :
            progress.message && !collectionFailures.some((failure) => failure.message === progress.message)
              ? progress.message
              : "Finished, with some problems."}
            {progress.total !== undefined && progress.status !== "completed"
              && ` ${progress.checked ?? 0} of ${progress.total} sources checked.`}
          </p>
          {!!Object.keys(progress.failures ?? {}).length && (
            <details>
              <summary>{progress.failed || Object.keys(progress.failures ?? {}).length} of {progress.total ?? "the"} sites couldn't be read</summary>
              <ul>{Object.entries(progress.failures ?? {}).map(([name, reason]) => <li key={name}>{name} {reason}</li>)}</ul>
            </details>
          )}
        </div>
      )}
      {collectionFailures.map((failure) => (
        <FailureNotice
          key={`${failure.reason}|${failure.message}`}
          failure={failure}
          onRetry={() => void collect()}
          retryDisabled={startingCollection || isCollecting(progress)}
          countdownKey={`collection|${failure.reason}|${failure.message}|${failure.retry_after ?? ""}`}
          fillMyselfHref="/opportunities?view=explore"
          editSourceHref="/settings"
        />
      ))}
      {adding && (
        <AddPosting
          options={options}
          onAdded={(id) => {
            setAdding(false);
            setParams({ view: "active", item: id });
            reload();
          }}
        />
      )}
      {/* A link to one role opens it among everything saved, whatever its state. */}
      <OpportunityTabs view={view === "all" ? "active" : view} counts={counts} />
      {(view === "recommended" || view === "explore") && (
        <StageSlider
          onChanged={() => {
            // The old order is out of date at once, so it doesn't stay up while the new one loads.
            setPageState(null);
            go({ item: null, offset: null });
            reload();
          }}
        />
      )}
      <Notes page={current} summary={collection} view={view} />
      {dismissed && view === "recommended" && <DismissedNote key={dismissed.id} role={dismissed} onRestored={() => {
        const list = dismissed.added ? "recommended" : "active";
        setCounts((now) => ({ ...now, [list]: (now[list] ?? 0) + 1, dismissed: Math.max(0, (now.dismissed ?? 0) - 1) }));
        reload();
      }} />}
      <div className="opps-layout">
        <div className="studio-left card">
          {view === "recommended" && (
            <div className="row home-actions" style={{ marginBottom: 10 }}>
              <label className="small">
                Found{" "}
                <select
                  value={activeWindow}
                  style={{ width: "auto" }}
                  onChange={(e) => go({ window: e.target.value, offset: null, item: null })}
                >
                  {Object.entries(homeWindows).map(([key, label]) => (
                    <option key={key} value={key}>
                      {key === "visit" ? "since my last visit" : `in the last ${label}`}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
          {view !== "recommended" && options && (
            <Filters key={view} view={view} options={options} params={params} onApply={(next) => setParams({ view, ...next })} />
          )}
          {!current && !error && <p className="muted">Loading opportunities…</p>}
          {current && current.items.length === 0 && <EmptyList view={view} page={current}
            narrowed={[...params].some(([key, value]) => value && key !== "view" && key !== "item")} />}
          {current && current.items.length > 0 && (
            <OpportunityTable items={current.items} selected={open} total={current.total}
              onSelect={(id) => go({ item: id })} />
          )}
          {current && current.total > current.items.length && (
            <div className="row small">
              <span className="grow muted">
                Showing {current.items.length} of {current.total}
              </span>
              {offset > 0 && (
                <Button size="small" onClick={() => go({ offset: offset > 25 ? String(offset - 25) : null, item: null })}>
                  Previous
                </Button>
              )}
              {current.next_offset !== null && (
                <Button size="small" onClick={() => go({ offset: String(current.next_offset), item: null })}>
                  Next
                </Button>
              )}
            </div>
          )}
          {view === "history" && (
            <>
              <h3 style={{ marginTop: 16 }}>Recent activity</h3>
              <ul className="small">
                {history.length === 0 && <li>No activity recorded.</li>}
                {history.map((event) => (
                  <li key={event.event_id}>
                    {moment(event.at)} <b>{event.action}</b> {event.opportunity_id}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
        {(selected || !current || current.items.length > 0) && <div className="card">
          {offPageOrMoved && selected ? (
            <DeepLinkDetail
              key={`${selected}:${view}:${activeWindow}`}
              id={selected}
              view={view}
              window={activeWindow}
              options={options}
              onOpenLocation={(loc, id) => setParams({ view: loc, item: id })}
              onChanged={reload}
              onForgotten={() => {
                go({ item: null });
                reload();
              }}
            />
          ) : selected && !current && !error ? (
            <p className="muted">Loading opportunity…</p>
          ) : view === "explore" ? (
            listedItem && isExplore(listedItem) ? (
              <ExploreDetail
                key={listedItem.opportunity_id}
                item={listedItem}
                onSaved={reload}
                onOpenSaved={(id) => setParams({ view: "active", item: id })}
              />
            ) : (
              <p className="muted">Choose a role to see its details.</p>
            )
          ) : view === "recommended" && listedItem && isRecommended(listedItem) ? (
            listedItem.on_board && options ? (
              <BoardDetailView
                key={listedItem.opportunity_id}
                id={listedItem.opportunity_id}
                options={options}
                currentView="recommended"
                onOpenLocation={(loc, id) => setParams({ view: loc, item: id })}
                onChanged={reload}
                onForgotten={() => {
                  go({ item: null });
                  reload();
                }}
              />
            ) : (
              <RecommendedDetail
                key={listedItem.opportunity_id}
                item={listedItem}
                onChanged={(next, dismissed) => {
                  if (next === null) {
                    // A dismissed role leaves at once; the reload behind it can take seconds.
                    const gone = listedItem.opportunity_id;
                    setPageState((now) => now && {
                      ...now,
                      page: { ...now.page, total: now.page.total - 1, items: now.page.items.filter((item) => item.opportunity_id !== gone) },
                    } as typeof now);
                    setCounts(({ recommended, home, dismissed: hidden = 0, ...now }) => ({
                      ...now,
                      ...(recommended !== undefined && { recommended: recommended - 1 }),
                      ...(home !== undefined && { home: home - 1 }),
                      dismissed: hidden + 1,
                    }));
                    setDismissed({ id: gone, ...dismissed, title: listedItem.title ?? "the role" });
                    go({ item: null });
                  }
                  reload();
                }}
              />
            )
          ) : open && listedItem && options ? (
            <BoardDetailView
              key={open}
              id={open}
              options={options}
              currentView={view}
              onOpenLocation={(loc, id) => setParams({ view: loc, item: id })}
              onChanged={reload}
              onForgotten={() => {
                go({ item: null });
                reload();
              }}
            />
          ) : (
            <p className="muted">Choose a role to see its details.</p>
          )}
        </div>}
      </div>
    </>
  );
}

function DeepLinkDetail({
  id,
  view,
  window: activeWindow,
  options,
  onOpenLocation,
  onChanged,
  onForgotten,
}: {
  id: string;
  view: string;
  window: HomeWindow;
  options: Options | null;
  onOpenLocation: (location: string, id: string) => void;
  onChanged: () => void;
  onForgotten: () => void;
}) {
  const [lookup, setLookup] = useState<PostingLookup | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLookup(null);
    setError(null);
    discovery.posting(id, activeWindow, controller.signal).then(setLookup, (e: Error) => {
      if (!controller.signal.aborted && e.name !== "AbortError") setError(e.message);
    });
    return () => controller.abort();
  }, [id, activeWindow]);
  // A failed refresh keeps the posting and the student's input on screen.
  useOnSectionReturn(() => {
    discovery.posting(id, activeWindow).then(
      (next) => {
        setLookup(next);
        setError(null);
      },
      (e: Error) => setError(e.message),
    );
  });

  if (!lookup) return error ? <ErrorNote error={error} /> : <p className="muted">Loading opportunity…</p>;
  const failed = <ErrorNote error={error} />;

  if (lookup.source === "board" && options) {
    return (
      <>
        {failed}
        <BoardDetailView
          id={id}
          options={options}
          initialItem={lookup.item as BoardDetail}
          currentView={view}
          onOpenLocation={onOpenLocation}
          onChanged={onChanged}
          onForgotten={onForgotten}
        />
      </>
    );
  }
  const movedNote =
    lookup.location !== view
      ? lookup.location === "explore"
        ? "Found earlier, so it's in All roles."
        : `Currently in ${lookup.location_label}.`
      : undefined;
  return (
    <>
      {failed}
      <RecommendedDetail
        item={lookup.item as RecommendedItem}
        locationNote={movedNote}
        locationTarget={
          lookup.location !== view ? { location: lookup.location, label: lookup.location_label } : undefined
        }
        onOpenLocation={onOpenLocation}
        onChanged={() => onChanged()}
      />
    </>
  );
}

function Notes({ page, summary, view }: { page: Page | null; summary: CollectionSummary | null; view: string }) {
  const notes: string[] = [];
  if (view === "explore" && summary?.error && !summary.not_collected) notes.push(summary.error);
  if (view === "explore" && summary?.hidden_by_cap) {
    notes.push(`${summary.hidden_by_cap.toLocaleString("en-US")} more roles from companies already listed. See them with “Show every role from each company” under Filters.`);
  }
  if (page?.excluded_by_rules) {
    const hint = page.personalized ? "; choose All under Fit to see them." : ".";
    notes.push(`${page.excluded_by_rules} left out by rules you set${hint}`);
  }
  notes.push(...(page?.availability_notes ?? []));
  return (
    <>
      {notes.map((note) => (
        <p key={note} className="small muted" role="status">
          {note}
        </p>
      ))}
    </>
  );
}

function EmptyList({ view, page, narrowed }: { view: string; page: Page; narrowed: boolean }) {
  let message = narrowed ? "No roles match." : view === "active" ? "Nothing saved yet. Press Save on a role to keep it here." : "Nothing here.";
  if (view === "recommended") {
    message = page.not_collected
      ? "No roles yet. Press Check for new roles to gather some."
      : "Nothing new that fits you in this period. Try a longer one, or look in All roles.";
  } else if (view === "explore") {
    if (page.summary?.not_collected) message = "No roles yet. Press Check for new roles; the first check takes about 10 minutes.";
    else if (page.summary?.error) message = "The list couldn't be read. Check for new roles to rebuild it.";
    else message = "No roles match.";
  }
  return <p className="empty">{message}</p>;
}

function Filters({
  view,
  options,
  params,
  onApply,
}: {
  view: string;
  options: Options;
  params: URLSearchParams;
  onApply: (values: Record<string, string>) => void;
}) {
  const names = FILTERS[view === "explore" ? "explore" : "board"];
  const [values, setValues] = useState<Record<string, string>>(
    Object.fromEntries(names.map((name) => [name, params.get(name) ?? ""])),
  );
  const choices: Record<string, [string, string, string[]]> = {
    availability: ["Availability", "All", options.availability],
    application_status: ["Application status", "All", options.statuses],
    board_state: ["State", "All", options.board_states],
    engagement_type: ["Type", "All", options.engagement_types],
    screening_state: ["Fit", "Could fit me", ["all", ...options.screening_states]],
    lane: ["Category", "All", options.lanes],
  };
  // A link can change the applied filters while this form stays mounted.
  const applied = JSON.stringify(names.map((name) => params.get(name) ?? ""));
  const [shownApplied, setShownApplied] = useState(applied);
  if (applied !== shownApplied) {
    setShownApplied(applied);
    setValues(Object.fromEntries(names.map((name) => [name, params.get(name) ?? ""])));
  }
  const empty = JSON.stringify(names.map(() => ""));
  const active = names.filter((name) => name !== "search" && params.get(name)).length;
  const set = (name: string, value: string) => setValues({ ...values, [name]: value });
  const given = (next: Record<string, string>) => Object.fromEntries(Object.entries(next).filter(([, value]) => value));

  // A filter applies as soon as it's chosen; only typed words wait for Search.
  const choose = (name: string, value: string) => {
    const next = { ...values, [name]: value };
    setValues(next);
    onApply(given(next));
  };

  function submit(event: FormEvent) {
    event.preventDefault();
    onApply(given(values));
  }

  return (
    <form onSubmit={submit} className="list-filters">
      <div className="row">
        <input
          type="search"
          className="grow"
          aria-label="Search opportunities"
          value={values.search}
          placeholder={view === "explore" ? "Search title, company, place or keyword" : "Search title or company"}
          onChange={(e) => set("search", e.target.value)}
        />
        <Button type="submit">Search</Button>
        {applied !== empty && (
          <Button
            variant="ghost"
            onClick={() => {
              setValues(Object.fromEntries(names.map((name) => [name, ""])));
              onApply({});
            }}
          >
            Clear
          </Button>
        )}
      </div>
      <details className="small" open={active > 0 || undefined}>
        <summary>Filters{active > 0 ? ` (${active})` : ""}</summary>
      <div className="filters">
        {names
          .filter((name) => choices[name])
          .map((name) => (
            <Field key={name} label={choices[name][0]}>
              <select value={values[name]} onChange={(e) => choose(name, e.target.value)}>
                <option value="">{choices[name][1]}</option>
                {choices[name][2].map((value) => (
                  <option key={value} value={value}>
                    {sentence(words(value))}
                  </option>
                ))}
              </select>
            </Field>
          ))}
      </div>
        {view === "explore" && (
          <div className="row">
            <label>
              <input
                type="checkbox"
                checked={values.uncapped === "true"}
                onChange={(e) => choose("uncapped", e.target.checked ? "true" : "")}
              />{" "}
              Show every role from each company
            </label>
            <label>
              <input
                type="checkbox"
                checked={values.personalized !== "false"}
                onChange={(e) => choose("personalized", e.target.checked ? "" : "false")}
              />{" "}
              Use my preferences
            </label>
          </div>
        )}
      </details>
    </form>
  );
}
