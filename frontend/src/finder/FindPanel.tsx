import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { Button, ErrorNote, Field, NoticeList } from "../kit";
import { shortPay } from "../opportunities/cardFormat";
import { notify } from "../notifications";
import { day } from "../opportunities/parts";
import {
  dismissReasons,
  finder,
  openingLabels,
  postedLabel,
  roleTypeLabels,
  type AlsoConsider,
  type DismissReason,
  type FieldName,
  type Filters,
  type Kind,
  type Match,
  type Result,
  type Review,
  type Run,
  type SavedItem,
  type Settings,
} from "./client";
import Choices from "./Choices";
import FollowUps, { reviewShown, scopeShown, type Scope } from "./FollowUps";
import ResultDetail, { SavedView, savedHref } from "./ResultDetail";
import { SaveSearchButton, SavedSearches } from "./SavedSearches";
import { SkillsInResults, SkillsToExplore } from "./Skills";
import { useStartFromResults } from "./startApplication";
import { cancel, editField, ensureLoaded, openResult, resetField, retry, setDraft, showRun, start, useFinder } from "./store";

const ORIGIN: Record<string, string> = {
  request: "from your request",
  profile: "from your profile",
  ai: "read by AI",
};
const SOURCE_LABELS: Record<string, string> = { local: "Collected roles and saved companies", web: "Web search", manual: "Company website" };
const STATUS_LABELS: Record<string, string> = {
  ok: "checked",
  running: "searching…",
  waiting: "waiting",
  empty: "searched, nothing found",
  off: "turned off",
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
const KINDS = [
  { value: "", label: "Any kind" },
  { value: "internship", label: "Internship" },
  { value: "co-op", label: "Co-op" },
  { value: "research", label: "Research" },
  { value: "fellowship", label: "Fellowship" },
];
const SHOWN = 5;

const defaultFilters = (kinds: Kind[]): Filters => ({
  location: null,
  term: null,
  interests: [],
  category: null,
  kinds,
  engagement: [],
  level: null,
  smaller_companies: false,
  hands_on: false,
  include_closed: false,
  other_wants: [],
});

/**
 * Find: one flow wherever it's opened. The student types a request and presses Find; the AI
 * reads the whole request into editable fields and writes the searches, the app searches what's
 * collected and (when a key is set up) the web, and the AI reviews what it found against the
 * request. A field the student sets by hand wins over the AI's reading and stays when the
 * request changes. Nothing needs approving after Find.
 */
export default function FindPanel({ companiesOnly = false, onCompanyAdded }: { companiesOnly?: boolean; onCompanyAdded?: () => void }) {
  const state = useFinder();
  const kinds: Kind[] = companiesOnly ? ["company"] : ["role", "company"];
  const shared = state.filters ?? defaultFilters(kinds);
  // Outreach searches for companies and Find for roles; the run and its other fields are the same
  // in both, so a search in one never leaves the other looking for the wrong thing.
  const filters: Filters = companiesOnly
    ? { ...shared, kinds }
    : { ...shared, kinds: shared.kinds.includes("company") ? ["role", "company"] : ["role"] };
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [only, setOnly] = useState<string[] | null>(null);
  const [viewing, setViewing] = useState<number | null>(null);
  // Outreach doesn't list the roles of a finished Find; those stay in Opportunities.
  const forRoles = companiesOnly && state.run?.status !== "running" && state.run?.filters.kinds.includes("role");
  const run = forRoles ? null : state.run;
  useEffect(() => setViewing(null), [run?.id]);
  const running = run?.status === "running" || state.starting;
  const shownReview = run && reviewShown(run, viewing);

  useEffect(() => {
    ensureLoaded();
    const controller = new AbortController();
    finder.settings(controller.signal).then(setSettings, () => undefined);
    return () => controller.abort();
  }, []);

  function update(next: Partial<Filters>) {
    const field = Object.keys(next)[0];
    const merged = { ...filters, ...next };
    if (["location", "term", "interests", "engagement", "level", "other_wants"].includes(field)) {
      editField(field as FieldName, merged);
    } else {
      setDraft({ filters: merged });
    }
  }

  // The notice on what Find sends to AI shows until the student has seen it; it shows here,
  // before the Find that would first send the request.
  const showNotice = Boolean(settings?.ai_notice && !settings.ai_notice_seen);

  async function find(event: FormEvent) {
    event.preventDefault();
    if (busy || running) return;
    setError(null);
    // The AI reads the request in the run itself; the fields set by hand go with it.
    await start({ filters, noticeSeen: showNotice });
    if (showNotice) setSettings((current) => current && { ...current, ai_notice_seen: true });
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

  const title = companiesOnly ? "Find companies" : "Find";
  return (
    <section className="card finder" aria-label={title}>
      {companiesOnly && <h2>{title}</h2>}
      <form onSubmit={find} className="finder-request">
        <Field label="What are you looking for?">
          <textarea
            rows={2}
            value={state.text}
            placeholder="For example: beginner internship I fit the profile for, near Los Angeles this summer"
            onChange={(e) => setDraft({ text: e.target.value })}
          />
        </Field>
        <div className="row">
          <Button type="submit" variant="primary" disabled={busy || running}>
            {busy ? "Reading…" : state.starting ? "Starting…" : "Find"}
          </Button>
          {run?.status === "running" && !run.follow_up_pending && <Button onClick={() => void cancel()}>Cancel</Button>}
          {run && (run.status === "partial" || run.status === "cancelled") && !running && (
            <Button onClick={() => void retry()}>Try again</Button>
          )}
        </div>
      </form>
      {showNotice && (
        <details className="small finder-notice" aria-label="What Find sends to AI">
          <summary>Find sends your request, interests, skills and résumé bullets to the AI service you chose. See exactly what</summary>
          <NoticeList text={settings?.ai_notice} />
        </details>
      )}
      {run?.status === "question" && run.question && (
        <p className="finder-question" role="status">
          {run.question} Answer in the request or set the fields, then press Find.
        </p>
      )}
      {/* Without an AI review, the review's own line says why; one reason is enough. */}
      {run?.reading?.line && run.review?.mode !== "no-ai" && <p className="small muted">{run.reading.line}</p>}
      <ErrorNote error={error ?? state.error} onClose={() => setError(null)} />
      {run && run.status !== "question" && <Progress run={run} scope={scopeShown(run, viewing)} />}
      {/* What the AI read and searched: one line until the student wants to change or check it. */}
      {(state.filters || settings) && (
        <details key={run?.status === "question" ? "ask" : "folded"} className="finder-setup" open={run?.status === "question" || undefined}>
          <summary>Search details{state.filters ? <span className="muted">{summaryOf(filters)}</span> : null}</summary>
          {state.filters && (
            <FieldChips
              filters={filters}
              origins={run?.origins ?? {}}
              edited={state.edited}
              companiesOnly={companiesOnly}
              onChange={update}
            />
          )}
          {run?.status !== "running" && run?.notes.map((note) => <p key={note} className="small muted">{note}</p>)}
          <WebLine settings={settings} />
          {run && run.status !== "question" && <Searches run={run} />}
          {shownReview && <ReviewLine review={shownReview} />}
        </details>
      )}
      {run && shownReview && (run.status !== "running" || run.follow_up_pending) && run.status !== "question" && (
        <FindResult run={run} review={shownReview} earlier={viewing !== null} onCompanyAdded={onCompanyAdded} />
      )}
      {run && run.review && (run.status === "done" || run.status === "partial" || run.follow_up_pending) && (
        <>
          <FollowUps run={run} viewing={viewing} onView={setViewing} />
        </>
      )}
      {/* Nothing is listed while a search runs: what's gathered means little until the AI has chosen. */}
      {run && (run.status !== "running" || run.follow_up_pending) && (
        <AllResults
          run={run}
          scope={scopeShown(run, viewing)}
          only={only}
          onClearOnly={() => setOnly(null)}
          open={state.open}
          expanded={!run.review || Boolean(only)}
        />
      )}
      {run && run.status !== "running" && run.results.length === 0 && run.explanation && <p className="empty">{run.explanation}</p>}
      <details className="finder-manual">
        <summary>More</summary>
        {run?.review && (run.status === "done" || run.status === "partial" || run.follow_up_pending) && (
          <div className="row"><SaveSearchButton run={run} /></div>
        )}
        {run && run.status !== "running" && run.results.length > 0 && <SkillsInResults runId={run.id} viewing={viewing} onShowRoles={setOnly} />}
        <form onSubmit={readCompany} className="row field-row">
          <Field label="Look at one company's site">
            <input type="text" value={url} placeholder="https://" onChange={(e) => setUrl(e.target.value)} />
          </Field>
          <Button type="submit" disabled={busy || !url.trim()}>Read the site</Button>
        </form>
        <SavedSearches />
        <Choices />
        <SkillsToExplore />
        <SavedIdeas />
      </details>
    </section>
  );
}

/** The main fields in a few words, after "Search details". */
function summaryOf(filters: Filters) {
  const kind = KINDS.find((item) => item.value && item.value === filters.engagement[0])?.label;
  const parts = [filters.location, filters.term, kind].filter(Boolean);
  return parts.length ? `: ${parts.join(" · ")}` : "";
}

/** The fields read from the request, as chips the student can correct before pressing Find again. */
function FieldChips({ filters, origins, edited, companiesOnly, onChange }: {
  filters: Filters;
  origins: Record<string, string>;
  edited: FieldName[];
  companiesOnly: boolean;
  onChange: (next: Partial<Filters>) => void;
}) {
  const [adding, setAdding] = useState("");
  const [wanting, setWanting] = useState("");
  const wants = filters.other_wants ?? [];
  const origin = (key: FieldName) =>
    edited.includes(key) ? (
      <span className="chip-origin">
        set by you{" "}
        <button type="button" className="chip-reset" aria-label={`Let the AI read ${key.replace("_", " ")} again`} onClick={() => resetField(key)}>
          Reset
        </button>
      </span>
    ) : ORIGIN[origins[key]] ? (
      <span className="chip-origin">{ORIGIN[origins[key]]}</span>
    ) : null;
  function addWant() {
    const phrase = wanting.trim();
    if (phrase && !wants.includes(phrase) && wants.length < 8) onChange({ other_wants: [...wants, phrase] });
    setWanting("");
  }
  function addInterest() {
    const word = adding.trim();
    if (word && !filters.interests.includes(word) && filters.interests.length < 12) onChange({ interests: [...filters.interests, word] });
    setAdding("");
  }
  return (
    <fieldset className="finder-chips">
      <legend>Fields</legend>
      <label className="chip-field">
        <span>Location</span>
        <input value={filters.location ?? ""} placeholder="any" onChange={(e) => onChange({ location: e.target.value || null })} />
        {origin("location")}
      </label>
      <label className="chip-field">
        <span>Term</span>
        <input value={filters.term ?? ""} placeholder="summer 2027" onChange={(e) => onChange({ term: e.target.value || null })} />
        {origin("term")}
      </label>
      {!companiesOnly && (
        <label className="chip-field">
          <span>Type</span>
          <select value={filters.engagement[0] ?? ""} onChange={(e) => onChange({ engagement: e.target.value ? [e.target.value] : [] })}>
            {KINDS.map((kind) => <option key={kind.value} value={kind.value}>{kind.label}</option>)}
          </select>
          {origin("engagement")}
        </label>
      )}
      {!companiesOnly && (
        <label className="chip-field">
          <input type="checkbox" checked={filters.level === "beginner"} onChange={(e) => onChange({ level: e.target.checked ? "beginner" : null })} />
          <span>Beginner level</span>
          {origin("level")}
        </label>
      )}
      <div className="chip-field chip-list" role="group" aria-label="Interests">
        <span>Interests</span>
        {filters.interests.map((interest) => (
          <span key={interest} className="chip">
            {interest}
            <button type="button" aria-label={`Remove ${interest}`} onClick={() => onChange({ interests: filters.interests.filter((item) => item !== interest) })}>×</button>
          </span>
        ))}
        <input
          aria-label="Add an interest"
          value={adding}
          placeholder="add"
          onChange={(e) => setAdding(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === ",") {
              e.preventDefault();
              addInterest();
            }
          }}
          onBlur={addInterest}
        />
        {origin("interests")}
      </div>
      <div className="chip-field chip-list" role="group" aria-label="Also wants">
        <span>Also wants</span>
        {wants.map((phrase) => (
          <span key={phrase} className="chip">
            {phrase}
            <button type="button" aria-label={`Remove ${phrase}`} onClick={() => onChange({ other_wants: wants.filter((item) => item !== phrase) })}>×</button>
          </span>
        ))}
        <input
          aria-label="Add something else you want"
          value={wanting}
          placeholder="add"
          onChange={(e) => setWanting(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === ",") {
              e.preventDefault();
              addWant();
            }
          }}
          onBlur={addWant}
        />
        {origin("other_wants")}
      </div>
      <div className="row small">
        {!companiesOnly && (
          <label>
            <input type="checkbox" checked={filters.kinds.includes("company")}
              onChange={(e) => onChange({ kinds: e.target.checked ? ["role", "company"] : ["role"] })} />{" "}
            Companies without a posting too
          </label>
        )}
        <label>
          <input type="checkbox" checked={filters.smaller_companies} onChange={(e) => onChange({ smaller_companies: e.target.checked })} />{" "}
          Smaller companies
        </label>
        <label>
          <input type="checkbox" checked={filters.include_closed} onChange={(e) => onChange({ include_closed: e.target.checked })} />{" "}
          Include closed listings
        </label>
      </div>
    </fieldset>
  );
}

function WebLine({ settings }: { settings: Settings | null }) {
  if (!settings) return null;
  if (!settings.configured) {
    return (
      <p className="small muted">
        Find searches what's collected. To search the web too, add an Exa key in{" "}
        <Link to="/settings#web-search">Settings → Web search</Link>.
      </p>
    );
  }
  if (!settings.external_search) {
    return (
      <p className="small muted">
        Web search is turned off in <Link to="/settings#web-search">Settings → Web search</Link>.
      </p>
    );
  }
  return <p className="small muted">Find also searches the web with {settings.provider}.</p>;
}

/** The progress line: the latest step, then the total. */
function Progress({ run, scope }: { run: Run; scope: Scope }) {
  const steps = run.progress ?? [];
  const latest = steps[steps.length - 1]?.text;
  // Once the AI has chosen, its result says the search is over; All results has the total.
  const answered = (run.status === "done" || run.status === "partial") && Boolean(run.review);
  return (
    <div className="small finder-progress" role="status">
      {!answered && <p>
        {run.status === "running"
          ? latest ?? "Searching…"
          : run.status === "cancelled"
            ? "Stopped."
            : run.status === "partial"
              ? "Finished with partial results."
              : "Finished."}
        {scope.count !== null && (
          <>
            {" "}
            {scope.count} found{scope.duplicates ? `, ${scope.duplicates} duplicate${scope.duplicates === 1 ? "" : "s"} combined` : ""}
            {scope.kind === "earlier" ? " for this earlier result" : ""}.
          </>
        )}
      </p>}
      {/* A source that needs attention shows here; the rest are under Search details. */}
      {run.status !== "running" && (
        <ul className="plain">
          {Object.entries(run.sources).filter(([, source]) => PROBLEMS.has(source.status)).map(([name, source]) => (
            <SourceLine key={name} name={name} source={source} />
          ))}
        </ul>
      )}
    </div>
  );
}

const PROBLEMS = new Set(["rate_limited", "timeout", "unavailable", "failed", "partial", "exhausted", "blocked"]);

function SourceLine({ name, source }: { name: string; source: Run["sources"][string] }) {
  const label = STATUS_LABELS[source.status] ?? source.status;
  if (source.detail?.includes(label)) return <li>{source.detail}</li>;
  return (
    <li>
      {SOURCE_LABELS[name] ?? name}: {label}
      {source.detail && ` · ${source.detail}`}
    </li>
  );
}

/** Each query sent and how each source went. */
function Searches({ run }: { run: Run }) {
  const queries = (run.trail ?? []).filter((step) => step.action === "search");
  return (
    <div className="small finder-progress">
      {queries.length > 0 && (
        <ul className="plain finder-queries" aria-label="Searches sent">
          {queries.map((query) => (
            <li key={`${query.at}-${query.target}`}>
              Sent “{query.target}”{query.status === "empty" ? ": nothing found" : ""}
            </li>
          ))}
        </ul>
      )}
      <ul className="plain">
        {Object.entries(run.sources).map(([name, source]) => <SourceLine key={name} name={name} source={source} />)}
      </ul>
    </div>
  );
}

/**
 * Matches, then Also worth a look, then companies worth emailing. Everything found stays under All
 * results. A weekly saved search's run shows only the roles it hadn't found before.
 */
function FindResult({ run, review, earlier, onCompanyAdded }: { run: Run; review: Review; earlier: boolean; onCompanyAdded?: () => void }) {
  const onlyNew = run.only_new ? new Set(run.only_new) : null;
  const byId = new Map(run.results.map((result) => [result.id, result]));
  const keep = (row: { result_id: string }) => byId.has(row.result_id) && (!onlyNew || onlyNew.has(row.result_id));
  const matches = review.matches.filter(keep);
  const also = review.also_consider.filter(keep);
  const companies = (review.companies ?? []).filter((row) => byId.has(row.result_id));
  const fallback = (review.fallback?.matches ?? []).filter(keep);
  const [more, setMore] = useState(false);
  const starter = useStartFromResults(run.id, run.status !== "running");
  // A search for companies answers with companies first; a search for roles folds them below.
  const forCompanies = companies.length > 0 && !run.filters.kinds.includes("role");
  const companyList = (
    <>
      <p className="small muted">These list no matching role. Nothing is sent; adding one puts it in Outreach.</p>
      <ol className="finder-cards" aria-label="Companies worth emailing">
        {companies.map((row) => (
          <CompanyCard key={row.result_id} result={byId.get(row.result_id)!} why={row.why} runId={run.id}
            inOutreach={Boolean(starter.links[row.result_id]?.saved)} onAdded={onCompanyAdded} />
        ))}
      </ol>
    </>
  );
  const shown = more ? matches : matches.slice(0, SHOWN);
  return (
    <div className="finder-result">
      {review.line && (
        <p className={`small ${review.warning ? "finder-warning" : "muted"}`} role={review.warning ? "alert" : undefined}>
          {review.line}
        </p>
      )}
      {earlier && <p className="small" role="status">An earlier result of this search.</p>}
      {onlyNew && (
        <p className="small" role="status">
          Weekly run of “{run.saved_search_name ?? "your saved search"}”{run.created_at ? ` on ${day(run.created_at)}` : ""}:{" "}
          {onlyNew.size} new {onlyNew.size === 1 ? "role" : "roles"}. Only new roles are shown here; everything found is
          under All results.
        </p>
      )}
      {review.verdict && <p className="finder-verdict">{review.verdict}</p>}
      {forCompanies && <h3>Companies worth emailing</h3>}
      {forCompanies && companyList}
      {(!forCompanies || matches.length > 0) && <h3>{forCompanies ? "Companies with a role listed" : "Matches"}</h3>}
      {forCompanies && matches.length === 0 ? null : matches.length === 0 && fallback.length > 0 ? (
        <>
          <p className="small muted">{review.fallback!.line}</p>
          <ol className="finder-cards" aria-label="Agree with your request">
            {fallback.map((row) => (
              <ResultCard key={row.result_id} result={byId.get(row.result_id)!} match={row} starter={starter} runId={run.id} />
            ))}
          </ol>
        </>
      ) : matches.length === 0 ? (
        <p className="small muted">
          {review.mode === "ai" ? "No role fits well enough to recommend." : "Nothing found agrees with every part of your description."} All
          results are below.
        </p>
      ) : (
        <ol className="finder-cards" aria-label="Matches">
          {shown.map((row) => (
            <ResultCard key={row.result_id} result={byId.get(row.result_id)!} match={row} starter={starter} runId={run.id} />
          ))}
        </ol>
      )}
      {matches.length > SHOWN && (
        <Button size="small" variant="ghost" onClick={() => setMore(!more)}>
          {more ? "Show fewer" : `Show ${matches.length - SHOWN} more`}
        </Button>
      )}
      {also.length > 0 && (
        <>
          <h3>Also worth a look</h3>
          <ol className="finder-cards" aria-label="Also worth a look">
            {also.map((row) => (
              <ResultCard key={row.result_id} result={byId.get(row.result_id)!} also={row} starter={starter} runId={run.id} />
            ))}
          </ol>
        </>
      )}
      {companies.length > 0 && !forCompanies && (
        // The verdict often names one of these when no role fits, so they're open then.
        <details className="finder-fold" open={matches.length === 0}>
          <summary>Companies worth emailing ({companies.length})</summary>
          {companyList}
        </details>
      )}
    </div>
  );
}

/** Who chose the matches, and from how many. */
function ReviewLine({ review }: { review: Review }) {
  if (review.mode !== "ai" || !review.model) return null;
  const skim = review.passes?.find((step) => step.pass === "skim" && step.ok);
  return (
    <p className="small muted">
      Reviewed by {review.model}{review.at ? ` on ${day(review.at)}` : ""}
      {skim ? `: skimmed ${skim.entries} roles and read ${skim.chosen} in full` : ""}
      {review.used_choices ? ", guided by your recent choices" : ""}.
    </p>
  );
}

/** A company the AI named as worth a short email. It isn't an opening, and nothing is sent. */
function CompanyCard({ result, why, runId, inOutreach, onAdded }: { result: Result; why: string; runId: string; inOutreach: boolean; onAdded?: () => void }) {
  const [note, setNote] = useState<ReactNode>(null);
  const [adding, setAdding] = useState(false);
  const [addedNow, setAddedNow] = useState(false);
  const added = addedNow || inOutreach;
  async function add() {
    setAdding(true);
    try {
      const answer = await finder.save(runId, result.id, null);
      setAddedNow(true);
      onAdded?.();
      setNote(<span>Added. <Link to={savedHref(answer.item)}>Open in Outreach</Link></span>);
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setAdding(false);
    }
  }
  return (
    <li className="finder-card">
      <p>
        <strong>{result.employer}</strong>
        <span className="small muted"> {result.facts?.location ?? result.evidence.location.value} · No matching role listed</span>
      </p>
      <p className="small">{why}</p>
      <div className="row">
        <Button size="small" disabled={adding || added} onClick={() => void add()}>
          {added ? "In Outreach" : "Add to Outreach"}
        </Button>
      </div>
      {note && <p className="small" role="status">{note}</p>}
    </li>
  );
}

function ResultCard({ result, match, also, starter, runId }: {
  result: Result;
  match?: Match;
  also?: AlsoConsider;
  starter: ReturnType<typeof useStartFromResults>;
  runId: string;
}) {
  const [details, setDetails] = useState(false);
  const [note, setNote] = useState<ReactNode>(null);
  const [saving, setSaving] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [reason, setReason] = useState<DismissReason | null>(null);
  const role = result.kind === "role";
  const facts = result.facts;
  const [savedNow, setSavedNow] = useState(false);
  const links = starter.links[result.id];
  const saved = savedNow || links?.saved;
  const location = facts?.location ?? result.evidence.location.value;
  const uses = match?.uses ?? [];

  async function save() {
    setSaving(true);
    try {
      const answer = await finder.save(runId, result.id, null);
      setSavedNow(true);
      setNote(<span><Link to={savedHref(answer.item)}>{role ? "Open in Opportunities" : "Open in Outreach"}</Link></span>);
      notify(role ? "Opportunity saved." : "Company saved to Outreach.", { key: `finder-save-${result.id}`, href: savedHref(answer.item) });
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function dismiss() {
    try {
      await finder.dismiss(result.id);
      setDismissed(true);
      setNote("Hidden from later searches.");
    } catch (e) {
      setNote((e as Error).message);
    }
  }

  // A reason is optional, one click, and can be taken back.
  async function choose(next: DismissReason | null) {
    try {
      const answer = await finder.dismiss(result.id, true, next);
      setReason(answer.reason);
    } catch (e) {
      setNote((e as Error).message);
    }
  }

  const title = result.title ?? result.employer;
  const posted = postedLabel(result);
  const projects = uses.filter((item) => item !== "majors" && item !== "interest keywords");
  return (
    <li className="finder-card">
      {also && <p className="finder-label">{also.label}</p>}
      <p>
        <strong>{title}</strong>
        <span className="small muted">
          {" "}
          {[
            result.title ? result.employer : null,
            location === "unknown" ? null : location,
            facts && role && facts.role_type !== "unknown" ? roleTypeLabels[facts.role_type] : null,
            facts?.pay && shortPay(facts.pay),
            // Nearly every role is on a hiring board; Details names it. A doubtful opening is said here.
            result.opening === "verified-opening" || result.opening === "listed" ? null : openingLabels[result.opening],
          ].filter(Boolean).join(" · ")}
          {posted && <>{" · "}<span className={posted.old ? "finder-old" : undefined}>{posted.text}</span></>}
        </span>
      </p>
      {/* The app's own facts sit beside the AI's sentence, so a mismatch shows. */}
      {(match?.why || also?.why) && <p className="small">{match?.why ?? also?.why}</p>}
      {also?.trade_off && <p className="small muted">Trade-off: {also.trade_off}</p>}
      {details && projects.length > 0 && <p className="small">Worth mentioning: {projects.join(", ")}</p>}
      <div className="row">
        {role && (
          <Button size="small" variant="primary" disabled={starter.busy !== null} onClick={() => void starter.start(result)}>
            {links?.application_id ? "Open application" : starter.busy === result.id ? "Starting…" : "Start application"}
          </Button>
        )}
        <Button size="small" disabled={saving || saved} onClick={() => void save()}>
          {saved ? "Saved" : "Save"}
        </Button>
        <Button size="small" variant="ghost" disabled={dismissed} onClick={() => void dismiss()}>{dismissed ? "Dismissed" : "Dismiss"}</Button>
        <Button size="small" variant="ghost" aria-expanded={details} aria-label={`Details for ${title}`} onClick={() => setDetails(!details)}>
          Details
        </Button>
      </div>
      {starter.tried === result.id && starter.error && starter.busy === null && (
        <div className="error-note" role="alert">
          <span>{starter.error}{links?.saved ? " The role is saved." : ""}</span>
          <Button size="small" onClick={() => void starter.start(result)}>Retry</Button>
        </div>
      )}
      {note && <p className="small" role="status">{note}</p>}
      {dismissed && (
        <div className="row small finder-reasons" role="group" aria-label="Why dismiss (optional)">
          <span className="muted">Why? (optional)</span>
          {dismissReasons.map((option) => (
            <Button
              key={option.value}
              size="small"
              variant={reason === option.value ? "primary" : "ghost"}
              aria-pressed={reason === option.value}
              onClick={() => void choose(reason === option.value ? null : option.value)}
            >
              {option.label}
            </Button>
          ))}
          {reason && (
            <Button size="small" variant="ghost" onClick={() => void choose(null)}>
              Clear reason
            </Button>
          )}
        </div>
      )}
      {details && <ResultDetail result={result} actions={false} />}
    </li>
  );
}

/** Everything the run found, collapsed once there's a result, with left-out counts by reason. */
function AllResults({ run, scope, only, onClearOnly, open, expanded }: {
  run: Run;
  scope: Scope;
  only: string[] | null;
  onClearOnly: () => void;
  open: string | null;
  expanded: boolean;
}) {
  const results = only ? run.results.filter((result) => only.includes(result.id)) : scope.results;
  if (run.results.length === 0) return null;
  const body = (
    <>
      {only && (
        <p className="small" role="status">
          Showing {only.length} related {only.length === 1 ? "role" : "roles"}.{" "}
          <Button size="small" variant="ghost" onClick={onClearOnly}>Show all results</Button>
        </p>
      )}
      {/* The ones that agree with the request come first. */}
      <Shortlist results={[...results].sort((a, b) => (a.disagrees?.length ?? 0) - (b.disagrees?.length ?? 0))} open={open} />
    </>
  );
  if (expanded) return body;
  return (
    <details className="finder-all">
      <summary>
        {scope.kind === "so-far"
          ? `All ${run.results.length.toLocaleString("en-US")} results found so far, including later searches`
          : `All ${scope.results.length.toLocaleString("en-US")} results${scope.kind === "earlier" ? " of this earlier result" : ""}`}
      </summary>
      {body}
    </details>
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
              {result.title ? result.employer : "Company"}
              {result.opening !== "listed" && ` · ${openingLabels[result.opening]}`}
              {result.facts && result.kind === "role" && ` · ${roleTypeLabels[result.facts.role_type]}`}
              {result.new && " · New since last search"}
              {postedLabel(result) && ` · ${postedLabel(result)!.text}`}
            </span>
            {result.disagrees && result.disagrees.length > 0 && (
              <span className="small muted">Differs: {result.disagrees.join(", ")}</span>
            )}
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
