// The opportunity board: recommendations, the student's board, and the whole collection.
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { Badge, Button, ErrorNote, Field, StatusBadge, words } from "../kit";
import AddPosting from "../opportunities/AddPosting";
import BoardDetailView from "../opportunities/BoardDetailView";
import ExploreDetail from "../opportunities/ExploreDetail";
import Outreach from "../opportunities/Outreach";
import { Facts, FitNotes } from "../opportunities/parts";
import {
  discovery,
  isExplore,
  type BoardItem,
  type CollectionProgress,
  type CollectionSummary,
  type ExploreItem,
  type HistoryEvent,
  type Options,
  type Page,
} from "../opportunities/client";

const VIEWS = [
  ["home", "Consider first"],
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
      {VIEWS.map(([key, label]) => (
        <button
          key={key}
          role="tab"
          aria-selected={view === key}
          className={`tab ${view === key ? "active" : ""}`}
          onClick={() => setParams({ view: key })}
        >
          {label}
          {counts[key] != null ? ` (${counts[key]})` : ""}
        </button>
      ))}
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
  const view = params.get("view") ?? "home";
  const selected = params.get("item");
  const [pageState, setPageState] = useState<{ query: string; page: Page } | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [summary, setSummary] = useState<CollectionSummary | null>(null);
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

  // The list depends on every parameter except which item is open.
  const listParams = new URLSearchParams(params);
  listParams.delete("item");
  listParams.delete("add");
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
    discovery.counts().then(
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
  }, [generation]);

  useEffect(() => {
    let active = true;
    if (view === "home") {
      discovery.summary().then(
        (next) => {
          if (active) setSummary(next);
        },
        () => {
          if (active) setSummary(null);
        },
      );
    }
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
    let active = true;
    let timer: number | undefined;
    const update = () => {
      discovery.collectionProgress().then(
        (result) => {
          if (!active) return;
          setProgress(result);
          if (result.status === "running") {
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
  }, [pollGeneration, reload]);

  async function collect() {
    setStartingCollection(true);
    setError(null);
    try {
      const result = await discovery.collect();
      setProgress(result);
      if (result.status === "running") {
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

  const go = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next);
  };

  const current = pageState && pageState.query === query && pageState.page.view === view ? pageState.page : null;
  const collection = view === "explore" ? (current?.summary ?? null) : summary;
  const offset = Number(params.get("offset") ?? 0);
  const open = selected ?? current?.items[0]?.opportunity_id ?? null;
  const exploreItem = view === "explore" ? current?.items.find((i) => i.opportunity_id === open) : undefined;

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <h1 className="grow" style={{ margin: 0 }}>
          Opportunities
        </h1>
        <Link to="/assistant?task=opportunity_refresh">Refresh recommendations</Link>
        <Button disabled={startingCollection || progress?.status === "running"} onClick={() => void collect()}>
          Collect now
        </Button>
        <Button variant="primary" onClick={() => setAdding(!adding)}>
          {adding ? "Close" : "Add a posting"}
        </Button>
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {progress && progress.status !== "idle" && (
        <div className="small" role="status">
          <p>{progress.status === "running" ? "Collecting opportunities…" :
            progress.status === "completed" ? "Collection complete." : progress.message ?? "Collection finished with errors."}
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
          {view !== "home" && options && (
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
              {isExplore(item) ? <ExploreCard item={item} /> : <BoardCard item={item} home={view === "home"} />}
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
          {view === "explore" ? (
            exploreItem && isExplore(exploreItem) ? (
              <ExploreDetail
                key={exploreItem.opportunity_id}
                item={exploreItem}
                onBoard={(id) => {
                  setParams({ view: "all", item: id });
                  reload();
                }}
              />
            ) : (
              <p className="muted">Select a lead. Public source text appears here.</p>
            )
          ) : open && options ? (
            <BoardDetailView
              key={open}
              id={open}
              options={options}
              onChanged={reload}
              onForgotten={() => {
                go({ item: null });
                reload();
              }}
            />
          ) : (
            <p className="muted">Select an opportunity. Imported review facts and actions appear here.</p>
          )}
        </div>
      </div>
    </>
  );
}

function Notes({ page, summary, view }: { page: Page | null; summary: CollectionSummary | null; view: string }) {
  const notes: string[] = [];
  if ((view === "home" || view === "explore") && summary) {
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
  if (view === "home") {
    notes.push(
      "Only successfully imported review decisions appear here. A failed or absent review never means the queue has " +
        "nothing worth doing. Collected leads and preliminary screening are in Explore.",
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
  if (view === "home") {
    message =
      page.reviewed_count === 0
        ? "No AI review has been imported yet. Explore the full queue; no reviewed items does not mean there is nothing worth doing. If review import failed, correct it and retry."
        : "No imported review currently calls for action. Explore still shows unreviewed leads.";
  } else if (view === "explore") {
    if (page.summary?.not_collected) message = "Explore fills in after the first collection.";
    else if (page.summary?.error) message = "Explore is unavailable until a valid current export is selected.";
    else message = "No leads match these filters in the current queue.";
  }
  return <p className="empty">{message}</p>;
}

function BoardCard({ item, home }: { item: BoardItem; home: boolean }) {
  const unknowns = [
    ["availability", item.availability],
    ["eligibility", item.eligibility?.conclusion],
    ["exact deadline", item.exact_deadline],
  ]
    .filter(([, value]) => !value || value === "unknown")
    .map(([label]) => label);
  return (
    <>
      <span className="muted small">
        {item.lane} / {words(item.board_state ?? "unknown")}
      </span>
      <strong>{item.title ?? "Untitled opportunity"}</strong>
      <span className="muted small">
        {item.organization ?? "Organization unknown"}
        {item.deadline && ` · due ${item.deadline.date}${item.deadline.source === "stated" ? " (unverified)" : ""}`}
      </span>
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
      {home && (
        <>
          <span className="small">
            Why selected: {item.review.custom?.assistant_reason ?? ((item.review.reason_codes ?? []).map(words).join(", ") || "reviewer reason not recorded")}
          </span>
          <span className="small muted">
            AI-reported official-page check: {item.verified_facts.checked_at ?? "Unknown"}; availability {item.availability};
            eligibility {item.eligibility?.conclusion ?? "unknown"}. Unknown:{" "}
            {unknowns.length ? unknowns.join(", ") : "none of these fields"}.
          </span>
          <span className="small">Next: {item.next_action}</span>
        </>
      )}
    </>
  );
}

function ExploreCard({ item }: { item: ExploreItem }) {
  return (
    <>
      <span className="muted small">
        Public lead / {item.review_status === "reviewed" ? "review imported" : "no review imported"}
        {item.on_board && " / on your board"}
      </span>
      <strong>{item.title ?? "Untitled opportunity"}</strong>
      <span className="muted small">{item.organization ?? "Unknown"}</span>
      <span className="muted small">First found: {item.first_seen?.slice(0, 10) ?? "Unknown"}</span>
      <span>
        <Badge tone="neutral">{words(item.routing_state ?? "unknown")}</Badge>{" "}
        <Badge tone="neutral">{words(item.engagement_type ?? "unknown")}</Badge>
      </span>
      <FitNotes item={item} />
      {item.screening && (
        <Facts
          rows={[
            ["Screening", `${words(item.screening.state)} · ${words(item.screening.lane)}`],
            ["Research", item.research_status],
            ["Opportunity focus", item.screening.focus.match],
            ["Next review", item.review_selection?.action],
          ]}
        />
      )}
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
