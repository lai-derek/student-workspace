import DismissedNote, { type Dismissed } from "../opportunities/DismissedNote";
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, normalizeFailure, type Application, type Deadline, type Failure } from "../api";
import { useOnSectionReturn, useSectionVisible } from "../sectionVisibility";
import { Button, Card, ErrorNote, preparationNeeds, words } from "../kit";
import { reliablePay, workSummary } from "../opportunities/cardFormat";
import { discovery, isCollecting, type CollectionProgress } from "../opportunities/client";
import { home, type HomeDashboard, type HomePick, type HomeWindow } from "../opportunities/homeClient";
import { day } from "../opportunities/parts";
import { useStart } from "./Applications";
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
  const source = { student: null, verified: null, stated: "(from the posting)" }[deadline.source];
  return [deadline.time && `at ${deadline.time}`, deadline.time && deadline.time_zone, source].filter(Boolean).join(" ");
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
        {/* The AI's reason when it has read the posting; until then, the posting's own words. */}
        {item.assessment?.reason ? <p className="small">{item.assessment.reason}</p>
          : work ? <p className="card-work small">{work}</p>
          : item.why && <p className="small">{item.why}</p>}
        <p className="muted small">
          {item.posted_on ? `Posted ${day(item.posted_on)}` : item.found_at ? `Found ${day(item.found_at)}` : ""}
          {item.company_id && item.contact_count > 0 && (
            <> · <Link to={companyLink(item.company_id)}>{item.contact_count} saved {item.contact_count === 1 ? "contact" : "contacts"}</Link></>
          )}
        </p>
        {item.deadline && <p className="small">Deadline <time dateTime={item.deadline.date}>{day(item.deadline.date)}</time> {deadlineDetail(item.deadline)}</p>}
        <div className="row home-actions">
          <Button size="small" variant="primary" disabled={busy} onClick={() => act(item, "start")}>Start application</Button>
          <Button size="small" disabled={busy} onClick={() => act(item, "save")}>Save</Button>
          <Button size="small" variant="ghost" disabled={busy} onClick={() => act(item, "dismiss")}>Dismiss</Button>
          <Link className="small" to={postingUrl} onClick={() => onSelect(item.opportunity_id)}>View posting</Link>
        </div>
      </article>
    </li>
  );
}

function useDashboardPicks() {
  const [data, setData] = useState<HomeDashboard>();
  const [selectedId, setSelectedId] = useState<string>();
  const [progress, setProgress] = useState<CollectionProgress>();
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [dismissed, setDismissed] = useState<Dismissed | null>(null);
  const [saved, setSaved] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const navigate = useNavigate();
  const visible = useSectionVisible();
  const folder = useStart((application) => navigate(`/applications/${application.application_id}`));
  const running = isCollecting(progress);
  const paused = progress?.status === "paused";
  const evaluating = progress?.evaluating;
  const activeWindow: HomeWindow = data?.window ?? "3d";
  const targetId = selectedId && data?.items.some((item) => item.opportunity_id === selectedId)
    ? selectedId
    : data?.items[0]?.opportunity_id;

  useEffect(() => {
    const controller = new AbortController();
    home.dashboard(undefined, controller.signal).then(setData, (e: Error) => {
      if (!controller.signal.aborted) setError(e.message);
    });
    return () => controller.abort();
  }, [revision]);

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
    setDismissed(null);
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
        // It leaves the list at once; the next role joins when the list is read again.
        setData((current) => current && { ...current, items: current.items.filter((item) => item.opportunity_id !== pick.opportunity_id) });
        setDismissed({ id, title: pick.title ?? "the role", added: result.status === "added" });
      } else if (action === "start") {
        await folder.start(() => api.startApplication({ opportunity_id: id }));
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
          <Button size="small" disabled={busy || running} onClick={() => void collectNow()}>
            {running ? "Checking…" : paused ? "Continue checking" : "Check for new roles"}
          </Button>
          {running && (
            <Button size="small" disabled={progress?.status === "pausing"} onClick={() => void pauseCollection()}>
              {progress?.status === "pausing" ? "Pausing…" : "Pause"}
            </Button>
          )}
          <span className="muted small" role="status">
            {running ? `${progress?.checked ?? 0}${progress?.total ? ` of ${progress.total}` : ""} sources checked`
              : paused ? `Paused · ${progress.checked ?? 0} of ${progress.total ?? 0} sources checked`
              : evaluating || data?.evaluation === "running" ? "AI is picking the ones that fit you…"
              : progress?.status === "failed" || data?.collection.failed ? "The last check failed."
              : data?.collection.last_success ? `Last full check ${new Date(data.collection.last_success).toLocaleDateString(undefined, { month: "short", day: "numeric" })}` : ""}
          </span>
        </div>
        {homeFailures.map((failure) => (
          <FailureNotice
            key={`${failure.reason}|${failure.message}`}
            failure={failure}
            onRetry={() => void collectNow()}
            retryDisabled={busy || running}
            countdownKey={`home|${failure.reason}|${failure.message}|${failure.retry_after ?? ""}`}
            fillMyselfHref="/opportunities?view=explore"
            editSourceHref="/settings"
          />
        ))}
        {data && data.window === "visit" && (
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
        {dismissed && <DismissedNote key={dismissed.id} role={dismissed} onRestored={() => setRevision((value) => value + 1)} />}
        {notice && <p role="status" className="small">{notice} {saved && <Link to={boardLink(saved)}>Open on your board</Link>}</p>}
        {Object.entries(data?.errors ?? {}).filter(([key]) => key !== "outreach").map(([key, text]) => <ErrorNote key={key} error={text} />)}
        {!data && !error && <p className="muted">Loading opportunities…</p>}
        {data && !data.items.length && !data.errors.opportunities && <p>{data.collection.last_success ? "Nothing new that fits you right now." : "The first check takes about 10 minutes. You can keep using the app."}</p>}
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
        <time dateTime={task.date}>{day(task.date)}</time>{" · "}
        {task.action} · <Link to={task.link}>{task.title}</Link>
        <div className="small muted">{task.detail}</div>
      </li>)}
    </ul>
  );
}

/** One box on Home: what the student types goes straight to the Assistant. */
function AskBox() {
  const [text, setText] = useState("");
  const navigate = useNavigate();
  return (
    <form className="ask-box" onSubmit={(event) => {
      event.preventDefault();
      if (!text.trim()) return;
      navigate("/assistant?" + new URLSearchParams({ ask: text.trim() }), { state: { send: true } });
      setText("");
    }}>
      <input type="text" aria-label="Ask the Assistant" value={text} onChange={(event) => setText(event.target.value)}
        placeholder="Ask for anything: find roles, change a résumé, update an application…" />
      <Button type="submit" variant="primary" disabled={!text.trim()}>Ask</Button>
    </form>
  );
}

/** What an application's preparation needs from the student, if anything. */
function waiting(item: Application): string | null {
  const status = item.preparation?.status;
  if (item.preparation && status === "waiting_for_student") return preparationNeeds(item.preparation);
  if (status === "ready_for_review") return item.preparation?.confirmed ? "Confirmed. Fill in the form and submit it" : "Ready for you to review";
  if (status === "failed" || status === "paused" || status === "interrupted") return "Preparation stopped";
  return null;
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
    action: "Outreach follow-up", detail: "Your Outreach date",
  }));
  for (const item of applications ?? []) {
    const base = { title: item.title, link: `/applications/${item.application_id}` };
    if (item.effective_deadline && ["not-started", "in-progress"].includes(item.status)) {
      const deadline = item.effective_deadline;
      tasks.push({ ...base, key: `due-${item.application_id}`, date: deadline.date, time: deadline.time,
        action: "Application deadline", detail: deadlineDetail(deadline) });
    }
    if (item.next_action?.date) tasks.push({ ...base, key: `next-${item.application_id}`,
      date: item.next_action.date, action: item.next_action.text, detail: "Your next step" });
    if (item.interview_on && item.status === "interview" && item.interview_on >= today) {
      tasks.push({ ...base, key: `interview-${item.application_id}`, date: item.interview_on,
        action: "Interview", detail: "Your interview date" });
    }
  }
  tasks.sort((a, b) => a.date.localeCompare(b.date) || (a.time ?? "").localeCompare(b.time ?? "") || a.key.localeCompare(b.key));
  const urgent = tasks.filter((task) => task.date <= tomorrow);
  const later = tasks.filter((task) => task.date > tomorrow);

  const drafts = dashboard.data?.drafts ?? [];
  const needsYou = (applications ?? []).filter(waiting);
  // Sent and waiting to hear back: nothing to continue, unless the student noted a next step.
  const others = (applications ?? []).filter((item) => !waiting(item) && (item.status !== "submitted" || item.next_action));

  return (
    <>
      <h1>Home</h1>
      <AskBox />
      {/* Urgent work spans the top; current work on the left, recommended roles on the right. */}
      {dashboard.urgent(urgent)}
      <div className="home-columns">
      <div className="home-column">
      {(needsYou.length > 0 || later.length > 0 || applicationError || dashboard.data?.errors.outreach) && (
        <Card title="Needs you">
          <ErrorNote error={applicationError ?? dashboard.data?.errors.outreach ?? null} />
          <ul className="plain-list">
            {needsYou.map((item) => (
              <li key={item.path}>
                <Link to={`/applications/${item.application_id}`}>{item.title}</Link>
                <div className="small muted">{[item.opportunity?.organization, waiting(item)].filter(Boolean).join(" · ")}</div>
              </li>
            ))}
          </ul>
          <TaskList tasks={later} />
        </Card>
      )}
      <Card title="Continue working">
        <ErrorNote error={resumeError} />
        {resumes === undefined && !resumeError && <p className="muted">Loading…</p>}
        {!!others.length && (<>
          <h3>Applications</h3>
          <ul className="plain-list">{others.slice(0, 6).map((item) => <li key={item.path}>
            <Link to={`/applications/${item.application_id}`}>{item.title}</Link>
            {(item.status !== "in-progress" || item.next_action) && (
              <span className="small muted"> · {item.next_action && !item.next_action.date ? item.next_action.text : words(item.status)}</span>
            )}
          </li>)}</ul>
        </>)}
        {!!resumes?.length && (<>
          <h3>Résumés</h3>
          <ul className="plain-list">{resumes.map((item) => <li key={item.id}>
            <Link to={`/resumes/${item.version_id}`}>{item.name}</Link>
          </li>)}</ul>
        </>)}
        {!!drafts.length && (<>
          <h3>Outreach drafts</h3>
          <ul className="plain-list">{drafts.slice(0, 6).map((item) => <li key={item.id}><Link to={companyLink(item.id)}>{item.name}</Link></li>)}</ul>
        </>)}
        {resumes !== undefined && !others.length && !resumes.length && !drafts.length && (applications?.length
          ? <p className="muted"><Link to="/resumes">Add your résumé</Link> to tailor it to a role.</p>
          : <p className="muted">Nothing started yet. <Link to="/resumes">Add your résumé</Link> or <Link to="/opportunities">find a role</Link>.</p>
        )}
      </Card>
      </div>
      <div className="home-column">{dashboard.picks()}</div>
      </div>
    </>
  );
}
