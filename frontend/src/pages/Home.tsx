import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, normalizeFailure, type Application, type Deadline, type Failure } from "../api";
import { useOnSectionReturn, useSectionVisible } from "../sectionVisibility";
import { Button, Card, ErrorNote, StatusBadge } from "../kit";
import { reliablePay, workSummary } from "../opportunities/cardFormat";
import { discovery, isCollecting, type CollectionProgress } from "../opportunities/client";
import { home, homeWindows, type HomeDashboard, type HomePick, type HomeWindow } from "../opportunities/homeClient";
import { useFolderChoice } from "./Applications";
import { FailureNotice } from "./PreparationCard";

const outreach = "/opportunities?view=outreach";
const companyLink = (id: string) => outreach + "&company=" + encodeURIComponent(id);
const boardLink = (id: string) => "/opportunities?view=active&item=" + encodeURIComponent(id);
const recommendedLink = (win: HomeWindow, id?: string) =>
  "/opportunities?view=recommended&window=" + encodeURIComponent(win) + (id ? "&item=" + encodeURIComponent(id) : "");

function localDay(date = new Date()) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

function deadlineDetail(deadline: Deadline) {
  const source = { student: "your deadline", verified: "verified", stated: "source-stated, unverified" }[deadline.source];
  return [deadline.time ?? "time unknown", deadline.time_zone ?? "time zone unknown", source].join(" · ");
}

function Pick({ item, busy, postingUrl, onSelect, act }: {
  item: HomePick;
  busy: boolean;
  postingUrl: string;
  onSelect: (id: string) => void;
  act: (item: HomePick, action: "save" | "dismiss" | "start") => void;
}) {
  const pay = reliablePay(item.compensation_text);
  const work = workSummary(item);
  const meta = [item.organization || "Employer unknown", item.location_text, pay].filter(Boolean).join(" · ");
  return (
    <li className="home-pick" onMouseDown={() => onSelect(item.opportunity_id)} onFocus={() => onSelect(item.opportunity_id)}>
      <article>
        <h3>{item.title || "Untitled opportunity"}</h3>
        <p>{meta}</p>
        {work && <p className="card-work small">{work}</p>}
        <p>{item.why}</p>
        {item.assessment && <p className="small">AI found {item.assessment.assessment} fit. {item.assessment.reason}</p>}
        {item.assessment_state === "stale" && <p className="muted small">Local fit shown. Earlier AI evaluation is out of date.</p>}
        {["failed", "interrupted"].includes(item.assessment_state ?? "") && <p className="muted small">AI evaluation unavailable for this posting.</p>}
        <p className="muted small">
          {[item.posted_on && `Posted ${item.posted_on} (source date)`,
            item.found_at && `First found ${new Date(item.found_at).toLocaleDateString()}`,
            item.changed_at && `Change found ${new Date(item.changed_at).toLocaleDateString()}`].filter(Boolean).join(" · ")}
          {item.company_id && item.contact_count > 0 && (
            <> · <Link to={companyLink(item.company_id)}>{item.contact_count} saved {item.contact_count === 1 ? "contact" : "contacts"} in Outreach</Link></>
          )}
        </p>
        {item.deadline && <p className="small">Deadline <time dateTime={item.deadline.date}>{item.deadline.date}</time> · {deadlineDetail(item.deadline)}</p>}
        <div className="row home-actions">
          <Button size="small" disabled={busy} onClick={() => act(item, "save")}>Save</Button>
          <Button size="small" disabled={busy} onClick={() => act(item, "dismiss")}>Dismiss</Button>
          <Button size="small" variant="primary" disabled={busy} onClick={() => act(item, "start")}>Start application</Button>
          <Link className="btn btn-small" to={postingUrl} onClick={() => onSelect(item.opportunity_id)}>View posting</Link>
        </div>
      </article>
    </li>
  );
}

function useDashboardPicks() {
  const [data, setData] = useState<HomeDashboard>();
  const [window, setWindow] = useState<HomeWindow>();
  const [selectedId, setSelectedId] = useState<string>();
  const [progress, setProgress] = useState<CollectionProgress>();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [saved, setSaved] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const navigate = useNavigate();
  const visible = useSectionVisible();
  const folder = useFolderChoice((application) => navigate(`/applications/${application.application_id}`));
  const running = isCollecting(progress);
  const paused = progress?.status === "paused";
  const evaluating = progress?.evaluating;
  const activeWindow: HomeWindow = window ?? data?.window ?? "3d";
  const targetId = selectedId && data?.items.some((item) => item.opportunity_id === selectedId)
    ? selectedId
    : data?.items[0]?.opportunity_id;

  useEffect(() => {
    const controller = new AbortController();
    home.dashboard(window, controller.signal).then(setData, (e: Error) => {
      if (!controller.signal.aborted) setError(e.message);
    });
    return () => controller.abort();
  }, [window, revision]);

  useEffect(() => {
    if (!visible) return;
    let active = true;
    let timer: number | undefined;
    const poll = () => discovery.collectionProgress().then((next) => {
      if (!active) return;
      setProgress(next);
      if (running !== isCollecting(next) || evaluating || next.evaluating) {
        setRevision((value) => value + 1);
      }
      if (isCollecting(next) || next.evaluating) timer = globalThis.setTimeout(poll, 2000);
    }, (e: Error) => { if (active) setError(e.message); });
    void poll();
    return () => { active = false; globalThis.clearTimeout(timer); };
  }, [running, evaluating, visible]);

  useEffect(() => {
    if (!visible || evaluating || data?.evaluation !== "running") return;
    const timer = globalThis.setInterval(() => setRevision((value) => value + 1), 3500);
    return () => globalThis.clearInterval(timer);
  }, [data?.evaluation, evaluating, visible]);

  useOnSectionReturn(() => {
    setError(null);
    setRevision((value) => value + 1);
  });

  async function run(operation: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setNotice("");
    setSaved(undefined);
    try {
      await operation();
      setRevision((value) => value + 1);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function act(pick: HomePick, action: "save" | "dismiss" | "start") {
    return run(async () => {
      const result = await discovery.addCollected(pick.opportunity_id);
      const id = result.opportunity_id;
      if (!id) throw new Error("This posting is no longer available in the collection.");
      if (action === "dismiss") {
        await discovery.act(id, "delete");
        setNotice("Opportunity dismissed.");
      } else if (action === "start") {
        await folder.start((location) => api.startApplication({ opportunity_id: id, folder: location }));
      } else {
        setNotice("Opportunity saved.");
        setSaved(id);
      }
    });
  }

  function collectNow() {
    return run(async () => { setProgress(await discovery.collect()); });
  }

  function pauseCollection() {
    return run(async () => { setProgress(await discovery.pauseCollection()); });
  }

  const homeFailures: Failure[] = [];
  {
    const seen = new Set<string>();
    for (const raw of [data?.evaluation_failure, progress?.failure, progress?.evaluation?.failure]) {
      const failure = normalizeFailure(raw as unknown);
      if (!failure) continue;
      const key = `${failure.reason}|${failure.message}`;
      if (seen.has(key)) continue;
      seen.add(key);
      homeFailures.push(failure);
    }
  }

  return { data, urgent: (urgentTasks: Task[]) => (
    <>
      {(urgentTasks.length > 0 || data?.items.some((item) => item.urgent)) && (
        <Card title="Due by tomorrow">
          <TaskList tasks={urgentTasks} />
          <ul className="home-picks">
            {data?.items.filter((item) => item.urgent).map((item) => (
              <Pick
                key={item.opportunity_id}
                item={item}
                busy={busy}
                postingUrl={recommendedLink(activeWindow, item.opportunity_id)}
                onSelect={setSelectedId}
                act={act}
              />
            ))}
          </ul>
        </Card>
      )}
    </>
  ), picks: () => (
    <>
      <Card title="New opportunities" actions={<Link to={recommendedLink(activeWindow, targetId)}>View all</Link>}>
        <div className="row home-actions">
          <label>Freshness{" "}
            <select value={window ?? data?.window ?? "3d"} onChange={(event) => setWindow(event.target.value as HomeWindow)}>
              {Object.entries(homeWindows).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <Button disabled={busy || running} onClick={() => void collectNow()}>
            {running ? "Collecting…" : paused ? "Resume collection" : "Refresh collection"}
          </Button>
          {running && (
            <Button disabled={progress?.status === "pausing"} onClick={() => void pauseCollection()}>
              {progress?.status === "pausing" ? "Pausing…" : "Pause"}
            </Button>
          )}
          <Link to="/workspace#settings">Settings</Link>
        </div>
        <p className="muted small" role="status">
          {running ? `Checking sources (${progress?.checked ?? 0}${progress?.total ? ` of ${progress.total}` : ""}). ` : ""}
          {paused ? `Paused · ${progress.checked ?? 0} of ${progress.total ?? 0} sources checked. ` : ""}
          {data?.collection.last_success
            ? `Last successful collection ${new Date(data.collection.last_success).toLocaleString()}. `
            : data ? "No successful collection recorded. " : ""}
          {data?.collection.stale ? "Collection data is more than 36 hours old. " : ""}
          {progress?.status === "failed" || data?.collection.failed
            ? "The latest collection failed. Showing saved results where available. "
            : data?.collection.sources_failed ? `${data.collection.sources_failed} sources could not be checked. ` : ""}
          {data?.auto_evaluate === false ? "Automatic AI evaluation is off."
            : evaluating || data?.evaluation === "running" ? "AI evaluation in progress."
            : data?.evaluation === "disconnected" ? "Local screening only. Connect AI in Assistant to evaluate new picks."
            : data?.evaluation === "limit" ? "Daily AI evaluation limit reached."
            : data?.evaluation === "interrupted" ? "The last AI evaluation was interrupted. Local picks are available."
            : data?.evaluation === "partial" ? "AI evaluation paused after a provider failure. Local picks are available."
            : data?.auto_evaluate ? "With AI connected, evaluation starts after collection and may use plan limits or incur API charges." : ""}
        </p>
        {homeFailures.map((failure) => (
          <FailureNotice
            key={`${failure.reason}|${failure.message}`}
            failure={failure}
            onRetry={() => void collectNow()}
            retryDisabled={busy || running}
            countdownKey={`home|${failure.reason}|${failure.message}|${failure.retry_after ?? ""}`}
            fillMyselfHref="/opportunities?view=explore"
            editSourceHref="/workspace#settings"
          />
        ))}
        {data && (window ?? data.window) === "visit" && (
          <div className="row home-actions">
            <p className="muted small">{data.baseline
              ? `Since your marked visit on ${new Date(data.baseline).toLocaleString()}.`
              : "Showing the last 3 days until you mark a visit."}</p>
            <Button size="small" disabled={busy} onClick={() => run(async () => { await home.markVisit(data.as_of); })}>
              Mark this visit
            </Button>
          </div>
        )}
        <ErrorNote error={error ?? folder.error} />
        {folder.dialog}
        {notice && <p role="status" className="small">{notice} {saved && <Link to={boardLink(saved)}>Open on your board</Link>}</p>}
        {Object.entries(data?.errors ?? {}).filter(([key]) => key !== "outreach").map(([key, text]) => <ErrorNote key={key} error={text} />)}
        {!data && !error && <p className="muted">Loading opportunities…</p>}
        {data && !data.items.length && !data.errors.opportunities && <p>{data.collection.last_success ? "No worthwhile new leads in this window." : "Refresh the collection to look for opportunities."}</p>}
        <ul className="home-picks">
          {data?.items.filter((item) => !item.urgent).map((item) => (
            <Pick
              key={item.opportunity_id}
              item={item}
              busy={busy}
              postingUrl={recommendedLink(activeWindow, item.opportunity_id)}
              onSelect={setSelectedId}
              act={act}
            />
          ))}
        </ul>
      </Card>
    </>
  ) };
}

interface Task {
  key: string;
  date: string;
  time?: string | null;
  title: string;
  action: string;
  link: string;
  detail: string;
}

function TaskList({ tasks }: { tasks: Task[] }) {
  if (!tasks.length) return null;
  return (
    <ul className="home-task-list">
      {tasks.map((task) => <li key={task.key}>
        <time dateTime={task.date}>{task.date}</time>{" · "}
        {task.action} · <Link to={task.link}>{task.title}</Link>
        <div className="small muted">{task.detail}</div>
      </li>)}
    </ul>
  );
}

export default function Home() {
  const [resumes, setResumes] = useState<Awaited<ReturnType<typeof api.recentResumes>>>();
  const [applications, setApplications] = useState<Application[]>();
  const [applicationError, setApplicationError] = useState<string | null>(null);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const dashboard = useDashboardPicks();
  const today = localDay();
  const tomorrowDate = new Date();
  tomorrowDate.setDate(tomorrowDate.getDate() + 1);
  const tomorrow = localDay(tomorrowDate);

  const loadRecords = useCallback(() => {
    api.recentResumes().then((rows) => {
      setResumes(rows);
      setResumeError(null);
    }, (e: Error) => setResumeError(e.message));
    api.applications(true).then(({ applications: rows, problems }) => {
      setApplications(rows.filter((item) => item.open));
      setApplicationError(problems.length ? "Some application records could not be read." : null);
    }, (e: Error) => setApplicationError(e.message));
  }, []);
  useEffect(loadRecords, [loadRecords]);
  useOnSectionReturn(loadRecords);

  const tasks: Task[] = (dashboard.data?.follow_ups ?? []).map((item) => ({
    key: `follow-${item.id}`, date: item.date, title: item.name, link: companyLink(item.id),
    action: "Outreach follow-up", detail: "Your Outreach date · no time set",
  }));
  for (const item of applications ?? []) {
    const base = { title: item.title, link: `/applications/${item.application_id}` };
    if (item.effective_deadline && ["not-started", "in-progress"].includes(item.status)) {
      const deadline = item.effective_deadline;
      tasks.push({ ...base, key: `due-${item.application_id}`, date: deadline.date, time: deadline.time,
        action: "Application deadline", detail: deadlineDetail(deadline) });
    }
    if (item.next_action?.date) tasks.push({ ...base, key: `next-${item.application_id}`,
      date: item.next_action.date, action: item.next_action.text, detail: "Your next action · no time set" });
    if (item.interview_on && item.status === "interview" && item.interview_on >= today) {
      tasks.push({ ...base, key: `interview-${item.application_id}`, date: item.interview_on,
        action: "Interview", detail: "Your interview date · time and time zone unknown" });
    }
  }
  tasks.sort((a, b) => a.date.localeCompare(b.date) || (a.time ?? "").localeCompare(b.time ?? "") || a.key.localeCompare(b.key));
  const urgent = tasks.filter((task) => task.date <= tomorrow);
  const later = tasks.filter((task) => task.date > tomorrow);

  const drafts = dashboard.data?.drafts ?? [];

  return (
    <>
      <h1>Home</h1>
      {/* Urgent work spans the top; current work on the left, recommended roles on the right. */}
      {dashboard.urgent(urgent)}
      <div className="home-columns">
      <div className="home-column">
      <Card title="Needs attention" actions={<Link to="/applications">Applications</Link>}>
        <ErrorNote error={applicationError ?? dashboard.data?.errors.outreach ?? null} />
        <TaskList tasks={later} />
        {!later.length && <p className="muted">{applications === undefined && !applicationError
          ? "Loading application dates…" : "No later dated deadlines or follow-ups."}</p>}
      </Card>
      <Card title="Continue working">
        <ErrorNote error={resumeError} />
        {resumes === undefined && !resumeError && <p className="muted">Loading resumes…</p>}
        {!!applications?.length && (<>
          <h3>Open applications</h3>
          <ul>{applications.slice(0, 6).map((item) => <li key={item.path}>
            <Link to={`/applications/${item.application_id}`}>{item.title}</Link>{" "}
            <StatusBadge status={item.status} />
            {item.next_action && !item.next_action.date && <span className="small muted"> · {item.next_action.text}</span>}
            {item.status === "interview" && item.has_recorded_submission && <> · <Link to={`/applications/${item.application_id}#submissions`}>Interview Prep</Link></>}
          </li>)}</ul>
        </>)}
        {!!resumes?.length && (<>
          <h3>Recent résumés</h3>
          <ul>{resumes.map((item) => <li key={item.id}>
            <Link to={`/resumes/${item.version_id}`}>{item.name}</Link>
          </li>)}</ul>
        </>)}
        {!!drafts.length && (<>
          <h3>Outreach drafts</h3>
          <ul>{drafts.slice(0, 6).map((item) => <li key={item.id}><Link to={companyLink(item.id)}>{item.name}</Link></li>)}</ul>
        </>)}
        {!applications?.length && !resumes?.length && !drafts.length && (
          <p className="muted">Return to <Link to="/applications">Applications</Link>, <Link to="/resumes">Résumés</Link> or <Link to={outreach}>Outreach</Link>.</p>
        )}
      </Card>
      </div>
      <div className="home-column">{dashboard.picks()}</div>
      </div>
    </>
  );
}
