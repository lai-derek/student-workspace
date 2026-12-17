// The opportunity board: recommendations, the student's board, and the whole collection.
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { Badge, Button, ErrorNote, Field, StatusBadge, words } from "../kit";
import { normalizeFailure, type Failure } from "../api";
import { useOnSectionReturn, useSectionVisible } from "../sectionVisibility";
import { FailureNotice } from "./PreparationCard";
import AddPosting from "../opportunities/AddPosting";
import BoardDetailView from "../opportunities/BoardDetailView";
import ExploreDetail from "../opportunities/ExploreDetail";
import Outreach from "../opportunities/Outreach";
import RecommendedDetail from "../opportunities/RecommendedDetail";
import { homeWindows, type HomeWindow } from "../opportunities/homeClient";
import { CardSummary, FitNotes } from "../opportunities/parts";
import {
  discovery,
  isCollecting,
  isExplore,
  isRecommended,
  type BoardDetail,
  type BoardItem,
  type CollectionProgress,
  type CollectionSummary,
  type ExploreItem,
  type HistoryEvent,
  type Options,
  type Page,
  type PostingLookup,
  type RecommendedItem,
} from "../opportunities/client";

const VIEWS = [
  ["recommended", "Recommended"],
  ["active", "Saved"],
  ["waiting", "Waiting"],
  ["dismissed", "Dismissed"],
  ["history", "History"],
  ["explore", "Explore"],
  ["outreach", "Outreach"],
] as const;

function OpportunityTabs({ view, counts = {} }: { view: string; counts?: Record<string, number> }) {
  const [, setParams] = useSearchParams();
  return (
    <div className="tabs" role="tablist" aria-label="Opportunity views">
      {VIEWS.map(([key, label]) => {
        const count = counts[key] ?? (key === "recommended" ? counts.home : undefined);
        return (
          <button
            key={key}
            role="tab"
            aria-selected={view === key}
            className={`tab ${view === key ? "active" : ""}`}
            onClick={() => setParams({ view: key })}
          >
            {label}
            {count != null ? ` (${count})` : ""}
          </button>
        );
      })}
    </div>
  );
}

const FILTERS: Record<string, string[]> = {
  board: ["search", "availability", "application_status", "board_state"],
  explore: ["search", "route", "engagement_type", "review_status", "screening_state", "lane", "uncapped", "personalized"],
};

export default function Opportunities() {
  const [params] = useSearchParams();
  if (params.get("view") === "outreach") {
    return (
      <>
        <h1>Opportunities</h1>
        <OpportunityTabs view="outreach" />
        <Outreach />
      </>
    );
  }
  return <OpportunityBoard />;
}

function OpportunityBoard() {
  const [params, setParams] = useSearchParams();
  const rawView = params.get("view");
  const view = !rawView || rawView === "home" ? "recommended" : rawView;
  const windowParam = params.get("window") ?? "";
  const selected = params.get("item");
  const [pageState, setPageState] = useState<{ query: string; page: Page } | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [options, setOptions] = useState<Options | null>(null);
  const [history, setHistory] = useState<HistoryEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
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
        <Link to="/assistant?task=opportunity_refresh">Refresh recommendations</Link>
        <Button disabled={startingCollection || isCollecting(progress)} onClick={() => void collect()}>
          {progress?.status === "paused" ? "Resume collection" : "Collect now"}
        </Button>
        {isCollecting(progress) && (
          <Button disabled={progress?.status === "pausing"} onClick={() => void pause()}>
            {progress?.status === "pausing" ? "Pausing…" : "Pause"}
          </Button>
        )}
        <Button variant="primary" onClick={() => setAdding(!adding)}>
          {adding ? "Close" : "Add a posting"}
        </Button>
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {progress && progress.status !== "idle" && (
        <div className="small" role="status">
          <p>{progress.status === "running" ? "Collecting opportunities…" :
            progress.status === "pausing" ? "Pausing…" :
            progress.status === "paused" ? "Paused ·" :
            progress.status === "completed" ? "Collection complete." :
            progress.message && !collectionFailures.some((failure) => failure.message === progress.message)
              ? progress.message
              : "Collection finished with errors."}
            {progress.total !== undefined && ` ${progress.checked ?? 0} of ${progress.total} sources checked.`}
            {!!progress.failed && ` ${progress.failed} failed.`}
          </p>
          {!!Object.keys(progress.failures ?? {}).length && (
            <details>
              <summary>Source failures</summary>
              <ul>{Object.entries(progress.failures ?? {}).map(([name, reason]) => <li key={name}>{name}: {words(reason)}</li>)}</ul>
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
          editSourceHref="/workspace#settings"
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
      <OpportunityTabs view={view} counts={counts} />
      <Notes page={current} summary={collection} view={view} />
      <div className="studio">
        <div className="studio-left card">
          {view === "recommended" && (
            <div className="row home-actions" style={{ marginBottom: 10 }}>
              <label className="small">
                Freshness{" "}
                <select
                  value={activeWindow}
                  style={{ width: "auto" }}
                  onChange={(e) => go({ window: e.target.value, offset: null, item: null })}
                >
                  {Object.entries(homeWindows).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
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
          {current && current.items.length === 0 && <EmptyList view={view} page={current} />}
          {current?.items.map((item) => (
            <button
              key={item.opportunity_id}
              className={`opportunity ${item.opportunity_id === open ? "selected" : ""}`}
              aria-label={`View ${item.title ?? "untitled opportunity"}`}
              onClick={() => go({ item: item.opportunity_id })}
            >
              {isRecommended(item) ? (
                <RecommendedCard item={item} />
              ) : isExplore(item) ? (
                <ExploreCard item={item} />
              ) : (
                <BoardCard item={item} home={view === "recommended"} />
              )}
            </button>
          ))}
          {current && (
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
                    {event.at.slice(0, 16).replace("T", " ")} <b>{event.action}</b> {event.opportunity_id}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
        <div className="card">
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
                onBoard={(id) => {
                  setParams({ view: "all", item: id });
                  reload();
                }}
              />
            ) : (
              <p className="muted">Select a lead. Public source text appears here.</p>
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
                onChanged={(next) => {
                  if (next === null) go({ item: null });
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
            <p className="muted">Select an opportunity. Full source text and actions appear here.</p>
          )}
        </div>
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
        ? "Outside this freshness window — available in Explore."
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
  if (view === "explore" && summary) {
    if (summary.error) notes.push(summary.not_collected ? summary.error : `Explore unavailable: ${summary.error}`);
    else if (summary.coverage) {
      const c = summary.coverage;
      notes.push(
        `Collection: ${summary.collection_count}; screened: ${c.screened}; plausible: ${c.plausible}; ` +
          `officially checked (reported): ${c.officially_checked}; awaiting investigation: ${c.awaiting_investigation}. ` +
          `Unsaved or outdated screening: ${c.unsaved_screening}. Selected for review: ${c.selected_for_review} ` +
          `(${c.selected_needing_clarification} need clarification). ` +
          `Opportunity focus: ${summary.opportunity_focus ?? "No stage preference"}. ` +
          `${summary.cap_exempt_programs ?? 0} preferred early programs retained outside the employer cap. ` +
          `${summary.hidden_by_cap ?? 0} matching leads hidden by the employer cap; use the filter to show them.`,
      );
    } else {
      notes.push(
        `Current queue: ${summary.queue_count}; reviews imported: ${summary.reviewed_count}; ` +
          `no review imported: ${summary.unreviewed_count}. An imported review may predate newer source changes.`,
      );
    }
  }
  if (view === "recommended" && page && !page.not_collected) {
    notes.push(
      "Ranked from collected leads using local fit and any completed AI evaluations. Imported reviews are shown as optional evidence when present.",
    );
  }
  if (page?.excluded_by_rules) {
    const hint = page.personalized ? "; choose All under Personal screening to see them." : ".";
    notes.push(`${page.excluded_by_rules} left out by rules you confirmed${hint}`);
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

function EmptyList({ view, page }: { view: string; page: Page }) {
  let message = "Try another board view or clear your filters.";
  if (view === "recommended") {
    message = page.not_collected
      ? "No leads collected yet. Use Collect now to gather opportunities."
      : "No recommended roles in this freshness window. Try a wider window or check Explore.";
  } else if (view === "explore") {
    if (page.summary?.not_collected) message = "Explore fills in after the first collection.";
    else if (page.summary?.error) message = "Explore is unavailable until a valid current export is selected.";
    else message = "No leads match these filters in the current queue.";
  }
  return <p className="empty">{message}</p>;
}

function RecommendedCard({ item }: { item: RecommendedItem }) {
  return (
    <>
      <strong>{item.title ?? "Untitled opportunity"}</strong>
      <CardSummary
        organization={item.organization}
        location_text={item.location_text}
        compensation_text={item.compensation_text}
        deadline={item.deadline}
        work_summary={item.work_summary}
        description_excerpt={item.description_excerpt}
        requirements_text={item.requirements_text}
      />
      <span>
        {item.urgent && <Badge tone="warning">due soon</Badge>}{" "}
        {item.assessment && <Badge tone="neutral">AI: {item.assessment.assessment}</Badge>}{" "}
        {item.watched && <Badge tone="neutral">watched</Badge>}{" "}
        {item.review_status === "reviewed" && <Badge tone="neutral">reviewed</Badge>}{" "}
        {item.on_board && <Badge tone="neutral">on board</Badge>}
      </span>
      <FitNotes item={item} />
    </>
  );
}

function BoardCard({ item, home }: { item: BoardItem; home: boolean }) {
  return (
    <>
      <span className="muted small">
        {item.lane} / {words(item.board_state ?? "unknown")}
      </span>
      <strong>{item.title ?? "Untitled opportunity"}</strong>
      <CardSummary
        organization={item.organization}
        location_text={item.card_location ?? item.location_text}
        compensation_text={item.card_pay ?? item.compensation_text}
        deadline={item.deadline}
        work_summary={item.card_work ?? item.work_summary}
      />
      <span>
        <Badge tone="neutral">{words(item.availability)}</Badge> <StatusBadge status={item.application_status} />
        {item.review.custom?.assistant_run && <Badge tone="neutral">{item.board_state === "active" ? "AI pick" : "AI deferral"}</Badge>}
        {item.added && (
          <>
            {" "}
            <Badge tone="neutral">added by you</Badge>
          </>
        )}
      </span>
      <FitNotes item={item} />
      {home && item.next_action && <span className="small">Next: {item.next_action}</span>}
    </>
  );
}

function ExploreCard({ item }: { item: ExploreItem }) {
  const deadline =
    item.deadline ??
    (item.stated_deadline ? { date: item.stated_deadline, time: null, time_zone: null, source: "stated" as const } : null);
  return (
    <>
      <span className="muted small">
        Public lead / {item.review_status === "reviewed" ? "review imported" : "no review imported"}
        {item.on_board && " / on your board"}
      </span>
      <strong>{item.title ?? "Untitled opportunity"}</strong>
      <CardSummary
        organization={item.organization}
        location_text={item.location_text}
        compensation_text={item.compensation_text}
        deadline={deadline}
        work_summary={item.work_summary}
        description_excerpt={item.description_excerpt}
        requirements_text={item.requirements_text}
      />
      <span>
        <Badge tone="neutral">{words(item.routing_state ?? "unknown")}</Badge>{" "}
        <Badge tone="neutral">{words(item.engagement_type ?? "unknown")}</Badge>
        {item.screening && (
          <>
            {" "}
            <Badge tone="neutral">{words(item.screening.state)}</Badge>
          </>
        )}
      </span>
      <FitNotes item={item} />
    </>
  );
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
    board_state: ["Board state", "All", options.board_states],
    route: ["Collector route", "All", options.routes],
    engagement_type: ["Type", "All", options.engagement_types],
    review_status: ["AI review", "All", ["reviewed", "unreviewed"]],
    screening_state: ["Personal screening", "Suggested", ["all", ...options.screening_states]],
    lane: ["Category", "All", options.lanes],
  };
  // A link can change the applied filters while this form stays mounted.
  const applied = JSON.stringify(names.map((name) => params.get(name) ?? ""));
  const [shownApplied, setShownApplied] = useState(applied);
  if (applied !== shownApplied) {
    setShownApplied(applied);
    setValues(Object.fromEntries(names.map((name) => [name, params.get(name) ?? ""])));
  }
  const set = (name: string, value: string) => setValues({ ...values, [name]: value });
  const given = (next: Record<string, string>) => Object.fromEntries(Object.entries(next).filter(([, value]) => value));

  function submit(event: FormEvent) {
    event.preventDefault();
    onApply(given(values));
  }

  return (
    <form onSubmit={submit}>
      <Field label="Search opportunities">
        <input
          type="search"
          value={values.search}
          placeholder={view === "explore" ? "Title, organization, location or keyword" : "Title or organization"}
          onChange={(e) => set("search", e.target.value)}
        />
      </Field>
      <div className="filters">
        {names
          .filter((name) => choices[name])
          .map((name) => (
            <Field key={name} label={choices[name][0]}>
              <select value={values[name]} onChange={(e) => set(name, e.target.value)}>
                <option value="">{choices[name][1]}</option>
                {choices[name][2].map((value) => (
                  <option key={value} value={value}>
                    {words(value)}
                  </option>
                ))}
              </select>
            </Field>
          ))}
        {view === "explore" && (
          <>
            <label className="small">
              <input
                type="checkbox"
                checked={values.uncapped === "true"}
                onChange={(e) => set("uncapped", e.target.checked ? "true" : "")}
              />{" "}
              Show beyond employer cap
            </label>
            <label className="small">
              <input
                type="checkbox"
                checked={values.personalized !== "false"}
                onChange={(e) => set("personalized", e.target.checked ? "" : "false")}
              />{" "}
              Personalized view
            </label>
          </>
        )}
      </div>
      <div className="row" style={{ marginBottom: 10 }}>
        <Button type="submit" size="small">
          Apply filters
        </Button>
        <Button
          size="small"
          variant="ghost"
          onClick={() => {
            setValues(Object.fromEntries(names.map((name) => [name, ""])));
            onApply({});
          }}
        >
          Clear
        </Button>
      </div>
    </form>
  );
}
