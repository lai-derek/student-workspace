// One application. Apply is one path down the page: prepare, résumé, answers, send. The posting, the
// files and the details each have a tab, so they never sit in the way.
import { savedPosting } from "../opportunities/cardFormat";
import { PostingText } from "../opportunities/parts";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import {
  api,
  type ForgetPlan,
  type FullApplication,
  type PreparationJob,
  type ResumeSummary,
  type Status,
} from "../api";
import {
  getAppDraft,
  getLatestAppSeq,
  nextRequestSeq,
  setLatestAppSeq,
  updateAppDraft,
} from "../draftStore";
import { useAskHere } from "../askHere";
import { inlineWordingHref, parseWordingUrl } from "../inlineLinks";
import { sectionHref } from "../inlineLinks";
import { Badge, Button, Card, ConfirmWord, ErrorNote, Field, Section, sentence, today, versionLabel, words } from "../kit";
import { useOnWorkspaceChange } from "../sectionVisibility";
import { setPreparationRecord } from "../preparationStore";
import { day } from "../opportunities/parts";
import { CopyDebugContextButton, FilesCard, SubmissionsCard } from "./ApplicationParts";
import DraftApplication from "./DraftApplication";
import PreparationCard from "./PreparationCard";
import { ReferencePane, useReadinessResult, useWide } from "./Workbench";
import { WordingReviewPanel } from "./WordingReview";

type Run = (action: () => Promise<FullApplication>, onSuccess?: (updated: FullApplication) => void) => Promise<boolean>;

const STATUSES: Status[] = ["not-started", "in-progress", "submitted", "interview", "offered", "rejected", "withdrawn"];

/** The standalone wording review's URL for a drafted request; its page shows it inline. */
function wordingUrlOf(request: FullApplication["requests"][number]): string {
  const version =
    typeof request.target.version_id === "string" ? `&version=${encodeURIComponent(request.target.version_id)}` : "";
  return `/review/wording?request=${encodeURIComponent(request.path)}${version}`;
}

/** Saves once the date is whole. Typing the year 2027 passes through the years 2, 20 and 202. */
function InterviewDate({ saved, onSave }: { saved: string; onSave: (on: string) => void }) {
  const [typed, setTyped] = useState<string>();
  return (
    <input type="date" style={{ width: "auto" }} value={typed ?? saved}
      onChange={(e) => {
        setTyped(e.target.value);
        if (e.target.value >= "2000" && e.target.value !== saved) onSave(e.target.value);
      }}
      onBlur={() => setTyped(undefined)} />
  );
}

function InterviewCard({ application }: { application: FullApplication }) {
  const askHere = useAskHere();
  return (
    <Card title="Prepare for the interview">
      <p>Get likely questions, what to say from your own experience, and questions to ask them. Then practice your answers.</p>
      <Button variant="primary" onClick={() => askHere(
        `Help me prepare for my interview for ${application.title}. Use the posting, what I sent and my experience: `
          + "the questions I'm most likely to get, what I should say to each, and what to ask them. Then offer to run a practice interview.",
        { application: application.application_id },
      )}>Help me prepare</Button>
    </Card>
  );
}

type Tab = "apply" | "posting" | "files" | "details";
const TABS: [Tab, string][] = [["apply", "Apply"], ["posting", "Posting"], ["files", "Files"], ["details", "Details"]];
/** The tab that holds each linked part; every other part is on Apply. */
const TAB_OF: Record<string, Tab> = { posting: "posting", files: "files", submissions: "files", details: "details" };

const SETTLE_MS = 3000;

/**
 * Brings a part of the page into view and puts focus on its heading. The parts load on their own,
 * so a part can appear a moment later, and one above it can grow and push it away: until the page
 * settles, or the student does something, it is kept in view. Returns the cleanup.
 */
function showSection(id: string): () => void {
  let tries = 0;
  let timer: number | undefined;
  let watcher: ResizeObserver | undefined;
  const inputs = ["wheel", "touchstart", "pointerdown", "keydown"] as const;
  const stop = () => {
    window.clearTimeout(timer);
    watcher?.disconnect();
    for (const name of inputs) window.removeEventListener(name, stop);
  };
  for (const name of inputs) window.addEventListener(name, stop, { passive: true });
  const bring = () => {
    const part = document.getElementById(id); // Looked up each time: loading can replace it.
    if (!part) return false;
    for (let around = part.parentElement; around; around = around.parentElement) {
      if (around instanceof HTMLDetailsElement) around.open = true;
    }
    part.scrollIntoView?.();
    if (!part.contains(document.activeElement)) {
      const heading = part.matches("details")
        ? part.querySelector<HTMLElement>("summary")
        : part.querySelector<HTMLElement>("[tabindex], summary, button, a, input, select, textarea");
      heading?.focus({ preventScroll: true });
    }
    return true;
  };
  const look = () => {
    if (bring()) {
      if (typeof ResizeObserver !== "undefined") {
        watcher = new ResizeObserver(bring);
        watcher.observe(document.body);
      }
      timer = window.setTimeout(stop, SETTLE_MS);
    } else if (++tries < 20) timer = window.setTimeout(look, 100);
    else stop();
  };
  look();
  return stop;
}

/** Agent wording waiting for the student's choice, reviewed here and not on a page of its own. */
function WordingSection({
  application,
  job,
  onChosen,
}: {
  application: FullApplication;
  job: PreparationJob | null;
  onChosen: () => void;
}) {
  const [params] = useSearchParams();
  // How many suggestions each review still needs a choice on, once it has loaded.
  const [left, setLeft] = useState<Record<string, number>>({});
  // One review per request and version, whichever of these lists named it first.
  const reviews = new Map<string, { request: string; version?: string }>();
  const add = (url: string) => {
    const parsed = parseWordingUrl(url);
    if (parsed) reviews.set(`${parsed.request}|${parsed.version ?? ""}`, parsed);
  };
  for (const request of application.requests) {
    if (request.response_status === "drafted" && request.target.kind === "studio-section") add(wordingUrlOf(request));
  }
  const fromPreparation = job?.steps.find((step) => step.id === "tailor")?.produced?.wording_reviews;
  if (Array.isArray(fromPreparation)) for (const url of fromPreparation) if (typeof url === "string") add(url);
  const asked = params.get("wording");
  if (asked) add(asked);
  if (reviews.size === 0) return null;
  const known = [...reviews.keys()].filter((key) => key in left);
  const waiting = known.reduce((sum, key) => sum + left[key], 0);
  const note = known.length < reviews.size ? undefined : waiting ? `${waiting} to review` : "All reviewed";
  return (
    <Section id="wording" title="Suggested résumé wording" note={note} done>
      {[...reviews].map(([key, { request, version }]) => (
        <WordingReviewPanel
          key={key}
          embedded
          requestPath={request}
          versionId={version}
          onLoaded={(count) => setLeft((prev) => (prev[key] === count ? prev : { ...prev, [key]: count }))}
          onChosen={onChosen}
        />
      ))}
    </Section>
  );
}

export default function ApplicationPage() {
  const { applicationId = "" } = useParams();
  const navigate = useNavigate();
  const [application, setApplication] = useState<FullApplication | null>(null);
  const [resumes, setResumes] = useState<ResumeSummary[]>([]);
  const [error, setError] = useState<string | null>(() => getAppDraft(applicationId).saveError ?? null);
  const [busy, setBusy] = useState(false);
  // The preparation job the card shows; the drafting sections below follow it.
  const [prepJob, setPrepJob] = useState<PreparationJob | null>(null);
  // The parts of this page rest on each other's records: a wording choice changes the attached
  // résumé's version, and a saved answer settles a question of the preparation.
  const [wordingChoices, setWordingChoices] = useState(0);
  const [packageRevision, setPackageRevision] = useState(0);
  // One readiness result for the section links' counts (the same the final check uses).
  const readiness = useReadinessResult(applicationId, `${packageRevision}|${prepJob?.status ?? ""}|${prepJob?.updated_at ?? ""}`);
  const wide = useWide();
  const [tab, setTab] = useState<Tab>("apply");
  const [recording, setRecording] = useState(0);
  const mountedRef = useRef(true);
  const activeAppIdRef = useRef(applicationId);
  activeAppIdRef.current = applicationId;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const load = useCallback(() => {
    const targetId = applicationId;
    const seq = nextRequestSeq();
    setError(getAppDraft(targetId).saveError ?? null);
    return api.application(targetId).then(
      (data) => {
        if (seq < getLatestAppSeq(targetId)) return;
        setLatestAppSeq(targetId, seq);
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          setApplication(data);
          if (data.preparation !== undefined) {
            setPreparationRecord(data.application_id, data.title, data.preparation);
          }
        }
      },
      (e: Error) => {
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          setError(e.message);
        }
      },
    );
  }, [applicationId]);
  useOnWorkspaceChange(() => void load());
  useEffect(() => {
    setTab("apply");
    setRecording(0);
    setApplication(null);
    setPrepJob(null);
    void load();
  }, [load]);

  useEffect(() => {
    let active = true;
    api.resumes().then(
      (list) => {
        if (active) setResumes(list);
      },
      () => {
        if (active) setResumes([]);
      },
    );
    return () => {
      active = false;
    };
  }, []);

  const run: Run = useCallback(
    async (action, onSuccess) => {
      const targetId = activeAppIdRef.current;
      const seq = nextRequestSeq();
      setBusy(true);
      setError(null);
      updateAppDraft(targetId, { saveError: undefined });
      try {
        const updated = await action();
        onSuccess?.(updated);
        if (seq >= getLatestAppSeq(targetId)) {
          setLatestAppSeq(targetId, seq);
          if (mountedRef.current && activeAppIdRef.current === targetId) {
            setApplication(updated);
          }
        }
        return true;
      } catch (e) {
        const message = (e as Error).message;
        updateAppDraft(targetId, { saveError: message });
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          setError(message);
        }
        return false;
      } finally {
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          setBusy(false);
        }
      }
    },
    [],
  );

  // A link to a part of this page (#prepare, #answers, #wording …) opens that part and brings it into view.
  const location = useLocation();
  const { hash } = location;
  const loaded = application?.application_id === applicationId;
  // Not on every reload of the application: preparation reloads it while the student is typing.
  useEffect(() => {
    if (!loaded || !hash) return;
    setTab(TAB_OF[hash.slice(1)] ?? "apply");
    return showSection(hash.slice(1));
  }, [loaded, hash, location.key]);

  if (!application) {
    return (
      <>
        <ErrorNote error={error} />
        {error ? <Link to="/applications">Back to Applications</Link> : <p className="muted">Loading application…</p>}
      </>
    );
  }

  const id = application.application_id;
  // Marked as sent or finished by hand, perhaps without a copy of what was sent.
  const movedOn = !["not-started", "in-progress"].includes(application.status);
  const sent = application.submissions[0]; // The newest comes first.
  return (
    <>
      <HeaderSection key={`header-${application.application_id}`} application={application} run={run} busy={busy} />
      <ErrorNote
        error={error}
        onClose={() => {
          setError(null);
          updateAppDraft(application.application_id, { saveError: undefined });
        }}
      />
      {(application.resume?.deleted || application.notes.length > 0 || application.request_problems.length > 0) && (
        <div className="warning-stack" style={{ marginBottom: 12 }}>
          {application.resume?.deleted && (
            <p role="alert" className="warning-banner">
              {versionLabel(application.resume.label)} was deleted. Choose another résumé. Copies already submitted are kept.
            </p>
          )}
          {application.notes.length > 0 && (
            <ul className="small warning-list" role="status">
              {application.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}
          {application.request_problems.map((problem) => (
            <ErrorNote key={problem.path} error={`${problem.path}: ${problem.error}`} />
          ))}
        </div>
      )}
      <div className="tabs" role="tablist" aria-label="Application">
        {TABS.map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} className={`tab ${tab === key ? "active" : ""}`}
            onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>
      {/* Every tab stays mounted, so nothing being typed or prepared is lost by looking at another. */}
      <div hidden={tab !== "apply"} className={wide ? "workbench" : undefined}>
        <div className="workbench-main">
          {application.status === "interview" && <InterviewCard application={application} />}
          {/* Once it is sent there is nothing left to prepare or confirm. */}
          {sent && (
            <Card>
              <p>You sent this application on {day(sent.submitted_on ?? sent.folder.slice(0, 10))}.</p>
              <Button onClick={() => setTab("files")}>See what you sent</Button>
            </Card>
          )}
          {movedOn && application.status !== "withdrawn" && application.submissions.length === 0 && (
            <Card>
              <p>Keep a copy of what you sent, so you can look back at it before an interview.</p>
              <Button onClick={() => { setTab("files"); setRecording((count) => count + 1); }}>Record what I sent</Button>
            </Card>
          )}
          <div hidden={application.submissions.length > 0 || movedOn}>
          <PreparationCard
            key={`preparation-${id}`}
            application={application}
            resumes={resumes}
            onJobChange={setPrepJob}
            packageRevision={packageRevision}
            answersBelow={readiness.state !== "" && readiness.state !== "unscanned"}
            confirmed={readiness.state === "confirmed"}
            onRefreshApplication={() => {
              void load();
              api.resumes().then(
                (list) => {
                  if (mountedRef.current) setResumes(list);
                },
                () => undefined,
              );
            }}
          />
          </div>
          {/* One element either way, so sending does not reset what is open inside. */}
          <details className="more-tools" open={!sent && !movedOn}
            hidden={movedOn && !application.resume && !application.preparation}>
          <summary hidden={!sent && !movedOn}>The draft you worked from</summary>
          {/* While the preparation above asks which résumé to start from, asking again here only repeats it. */}
          {(application.resume || !prepJob?.blockers.some((row) => row.kind === "resume" && !row.resolved)) && (
            <ResumeCard application={application} resumes={resumes} run={run} job={prepJob} />
          )}
          <WordingSection
            key={`wording-${id}`}
            application={application}
            job={prepJob}
            onChosen={() => {
              setWordingChoices((count) => count + 1);
              void load();
            }}
          />
          <DraftApplication
            key={`drafting-${id}`}
            applicationId={id}
            job={prepJob}
            revision={`${application.link ?? ""}|${application.resume?.version_id ?? ""}|${application.updated_at}|${wordingChoices}`}
            onPackageChange={() => setPackageRevision((count) => count + 1)}
            submitted={application.submissions.length > 0}
            past={!["not-started", "in-progress"].includes(application.status)}
            onApplicationChange={() => void load()}
          />
          </details>
        </div>
        {wide && tab === "apply" && <aside className="workbench-aside"><ReferencePane application={application} /></aside>}
      </div>
      <div hidden={tab !== "posting"}>
        <PostingCard key={`posting-${id}`} application={application} run={run} />
      </div>
      <div hidden={tab !== "files"}>
        <SubmissionsCard key={`submissions-${id}`} application={application} run={run} asked={recording} />
        <FilesCard application={application} />
      </div>
      <div hidden={tab !== "details"} id="details">
        <DetailsTab key={`details-${id}`} application={application} run={run} reload={load} onForgotten={() => navigate("/applications")} />
      </div>
    </>
  );
}

function HeaderSection({ application, run, busy }: { application: FullApplication; run: Run; busy: boolean }) {
  const id = application.application_id;
  // Once it's sent, the deadline no longer matters.
  const deadline = ["not-started", "in-progress"].includes(application.status) ? application.effective_deadline : null;
  return (
    <header className="app-header">
      <div className="small muted">
        <Link to="/applications">Applications</Link>
        {application.opportunity?.organization && <> · {application.opportunity.organization}</>}
      </div>
      <div className="row">
        <h1 className="grow">{application.title}</h1>
        {busy && <span className="small muted" role="status">Saving…</span>}
        {application.archived && <Badge tone="neutral">Archived</Badge>}
        <select
          aria-label="Status"
          value={application.status}
          style={{ width: "auto" }}
          onChange={(e) => {
            const status = e.target.value;
            void run(() => api.setStatus(id, { status, on: today() }));
          }}
        >
          {STATUSES.map((value) => (
            <option key={value} value={value}>
              {sentence(words(value))}
            </option>
          ))}
        </select>
      </div>
      <div className="row small muted">
        {deadline && (
          <span>
            Due {[day(deadline.date), deadline.time, deadline.time_zone].filter(Boolean).join(" ")}
            {deadline.source === "stated" && " (from the posting, not verified)"}
          </span>
        )}
        {application.status === "interview" && (
          <label>
            Interview on{" "}
            <InterviewDate saved={application.interview_on ?? ""}
              onSave={(on) => void run(() => api.setStatus(id, { status: "interview", on: today(), interview_on: on }))} />
          </label>
        )}
        {application.next_action && (
          <span>
            Next: {application.next_action.text}
            {application.next_action.date && ` by ${day(application.next_action.date)}`}
          </span>
        )}
        {application.link && <a href={application.link} target="_blank" rel="noopener noreferrer">Open the posting</a>}
      </div>
    </header>
  );
}


/** The student's own deadline and next step. */
function DatesCard({ application, run }: { application: FullApplication; run: Run }) {
  const id = application.application_id;
  const own = application.deadline?.source === "student" ? application.deadline : null;
  const draft = getAppDraft(id);
  const [date, setDate] = useState(own?.date ?? "");
  const [time, setTime] = useState(own?.time ?? "");
  const [next, setNext] = useState(() => draft.nextActionText ?? application.next_action?.text ?? "");
  const [by, setBy] = useState(() => draft.nextActionDate ?? application.next_action?.date ?? "");
  /** Drop the draft once saved, unless it was changed again meanwhile. */
  const forget = () => {
    const now = getAppDraft(id);
    if ((now.nextActionText ?? next) === next && (now.nextActionDate ?? by) === by) {
      updateAppDraft(id, { nextActionText: undefined, nextActionDate: undefined });
    }
  };
  return (
    <Card title="Deadline and next step">
      {/* Enter presses each form's button. */}
      <form className="row field-row" onSubmit={(event) => event.preventDefault()}>
        <Field label="Your deadline">
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
        <Field label="Time (optional)">
          <input type="time" value={time} onChange={(e) => setTime(e.target.value)} />
        </Field>
        <Button type="submit" size="small" disabled={!date && !own}
          onClick={() => run(() => api.setDetails(id, {
            deadline: date
              ? { date, time: time || null, time_zone: time ? own?.time_zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone : null }
              : null,
          }))}>
          Save deadline
        </Button>
      </form>
      <form className="row field-row next-step" onSubmit={(event) => event.preventDefault()}>
        <Field label="Next step">
          <input type="text" value={next} placeholder={application.suggested_action ?? ""}
            onChange={(e) => { setNext(e.target.value); updateAppDraft(id, { nextActionText: e.target.value }); }} />
        </Field>
        <Field label="By (optional)">
          <input type="date" value={by}
            onChange={(e) => { setBy(e.target.value); updateAppDraft(id, { nextActionDate: e.target.value }); }} />
        </Field>
        <Button type="submit" size="small" disabled={!next.trim() && !application.next_action}
          onClick={() => run(() => api.setDetails(id, { next_action: next.trim() ? { text: next.trim(), date: by || null } : null }), forget)}>
          Save next step
        </Button>
      </form>
    </Card>
  );
}

/** The version preparation tailored: a finished tailor step names it even before the job's links do. */
function tailoredVersion(job: PreparationJob | null | undefined) {
  if (job?.links.resume_version) return job.links.resume_version;
  const made = job?.steps.find((step) => step.id === "tailor")?.produced;
  return typeof made?.version_id === "string"
    ? { version_id: made.version_id, label: typeof made.label === "string" ? made.label : null }
    : null;
}

function ResumeCard({ application, resumes, run, job }: {
  application: FullApplication;
  resumes: ResumeSummary[];
  run: Run;
  job: PreparationJob | null | undefined;
}) {
  // The version the last preparation made, which a résumé the student chose keeps from being linked.
  const tailored = tailoredVersion(job);
  const unfinished = !tailored && job?.status !== "running" && !job?.suggestions?.some((row) => row.step === "tailor")
    && job?.steps.some((step) => step.id === "tailor" && step.status === "done");
  const id = application.application_id;
  const [choice, setChoice] = useState("");
  const { hash, key } = useLocation();
  const [chooseOpen, setChooseOpen] = useState(false);
  useEffect(() => {
    if (hash === "#resume") setChooseOpen(true);
  }, [hash, key]);
  const resume = application.resume;
  const query = (copy?: string) =>
    `/resumes?application=${id}&name=${encodeURIComponent(application.title)}${copy ? `&copy=${copy}` : ""}`;
  return (
    <div id="resume">
    <Card title="Résumé">
      <div className="row">
        <div className="grow">
          {resume ? (
            resume.deleted ? (
              <span className="muted">{versionLabel(resume.label)} (deleted)</span>
            ) : (
              <Link to={`/resumes/${resume.version_id}`}>{versionLabel(resume.label)}</Link>
            )
          ) : (
            unfinished ? (
              <span>
                The AI’s draft couldn’t be used as it is. <Link to={sectionHref(id, "tailoring")}>See why, or tailor again</Link>
              </span>
            ) : (
              <span className="muted">
                {job && job.status !== "running" ? "None yet." : "None yet. Preparing picks and tailors one for you."}
              </span>
            )
          )}
        </div>
      </div>
      {tailored && tailored.version_id !== resume?.version_id && (
        <div className="row small" role="status">
          <span className="grow">
            AI tailored a version for this role:{" "}
            <Link to={`/resumes/${tailored.version_id}`}>{versionLabel(tailored.label ?? "tailored version")}</Link>
          </span>
          <Button size="small" onClick={() => run(() => api.linkResume(id, tailored.version_id))}>Use it</Button>
        </div>
      )}
      <details
        className="inline-disclosure"
        style={{ marginTop: 8 }}
        open={chooseOpen}
        onToggle={(e) => setChooseOpen(e.currentTarget.open)}
      >
        <summary className="btn btn-small">{resume && !resume.deleted ? "Change" : "Choose a résumé"}</summary>
        <div className="disclosure-panel">
          <div className="row">
            <Field label="Résumé version" hint="Copy makes a separate résumé for this application.">
              <select value={choice} onChange={(e) => setChoice(e.target.value)}>
                <option value="">Choose…</option>
                {resumes
                  .filter((r) => !r.archived)
                  .flatMap((r) =>
                    r.versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        {r.name} · {versionLabel(v.name)}
                        {v.used_by.length ? ` (used by ${v.used_by.length})` : ""}
                      </option>
                    )),
                  )}
              </select>
            </Field>
          </div>
          <div className="row">
            <Button variant="primary" disabled={!choice} onClick={() => run(() => api.linkResume(id, choice))}>
              Use this version
            </Button>
            {choice ? (
              <Link className="btn btn-secondary btn-small" to={query(choice)}>
                Copy
              </Link>
            ) : (
              <Button size="small" disabled>
                Copy
              </Button>
            )}
            <Link className="btn btn-secondary btn-small" to={query()}>
              New
            </Link>
            {resume && (
              <Button size="small" variant="ghost" onClick={() => run(() => api.linkResume(id, null))}>
                Use none
              </Button>
            )}
          </div>
        </div>
      </details>
    </Card>
    </div>
  );
}

function PostingCard({ application, run }: { application: FullApplication; run: Run }) {
  const id = application.application_id;
  const serverText = application.posting?.kind === "full" ? application.posting.text : "";
  const [text, setText] = useState(() => getAppDraft(id).postingText ?? serverText);
  const [editing, setEditing] = useState(() => getAppDraft(id).postingEditing ?? false);
  const posting = application.posting;
  useEffect(() => {
    if (getAppDraft(id).postingText === undefined) setText(serverText);
  }, [id, serverText]);

  return (
    <Card>
      <div id="posting" tabIndex={-1}>
        <div className="row" style={{ marginBottom: 8 }}>
          <p className="small muted grow" style={{ margin: 0 }}>
            {!posting ? "No posting saved yet."
              : `${posting.kind === "excerpt" ? "Only part of the posting was saved" : "Saved"} ${day(posting.copied_at)}`}
          </p>
          <Button
            size="small"
            onClick={() => {
              const next = !editing;
              setEditing(next);
              updateAppDraft(id, { postingEditing: next || undefined });
            }}
          >
            {editing ? "Cancel" : posting?.kind === "full" ? "Replace the text" : "Paste the full posting"}
          </Button>
        </div>
        {editing ? (
          <>
            <Field label="Posting text" hint={posting ? "Replaces the saved copy." : undefined}>
              <textarea
                value={text}
                onChange={(e) => {
                  const value = e.target.value;
                  setText(value);
                  updateAppDraft(id, { postingText: value });
                }}
                style={{ minHeight: 160 }}
              />
            </Field>
            <Button
              size="small"
              variant="primary"
              disabled={!text.trim()}
              onClick={() => {
                const submittedText = text;
                void run(
                  () => api.setApplicationPosting(id, submittedText),
                  () => {
                    if (getAppDraft(id).postingText === submittedText) {
                      updateAppDraft(id, { postingText: undefined, postingEditing: undefined });
                      setEditing(false);
                    }
                  },
                );
              }}
            >
              Save posting
            </Button>
          </>
        ) : (
          posting && <div className="prewrap"><PostingText text={savedPosting(posting.text)} /></div>
        )}
      </div>
    </Card>
  );
}

export const requestStatus: Record<string, string> = {
  "awaiting-response": "Waiting for agent",
  "needs-input": "Agent needs input",
  "invalid-response": "Invalid response",
  drafted: "Answered",
};

const ARTIFACTS = ["resume", "cover-letter", "essay", "short-answer", "application-notes", "interview-prep", "other"];

function RequestsCard({ application, run, reload }: { application: FullApplication; run: Run; reload: () => void }) {
  const id = application.application_id;
  const [kind, setKind] = useState(() => getAppDraft(id).requestKind ?? "cover-letter");
  const [text, setText] = useState(() => getAppDraft(id).requestText ?? "");
  const [references, setReferences] = useState(() => getAppDraft(id).requestReferences ?? "");
  return (
    <details className="card">
      <summary className="disclosure-summary">Hand work to an outside agent</summary>
      <p className="small muted">
        Saves a request folder in <code>requests/</code>. Give its <code>HANDOFF.md</code> to your agent.{" "}
        <Button size="small" variant="ghost" onClick={reload}>Refresh</Button>
      </p>
      <div className="row">
        <Field label="Kind">
          <select
            value={kind}
            onChange={(e) => {
              const value = e.target.value;
              setKind(value);
              updateAppDraft(id, { requestKind: value });
            }}
          >
            {ARTIFACTS.map((value) => (
              <option key={value} value={value}>
                {sentence(words(value))}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field label="What should the agent prepare?">
        <textarea
          value={text}
          onChange={(e) => {
            const value = e.target.value;
            setText(value);
            updateAppDraft(id, { requestText: value || undefined });
          }}
          maxLength={5000}
        />
      </Field>
      <Field label="Source or knowledge files (optional, one per line)">
        <textarea
          value={references}
          onChange={(e) => {
            const value = e.target.value;
            setReferences(value);
            updateAppDraft(id, { requestReferences: value || undefined });
          }}
          placeholder="sources/example.md"
        />
      </Field>
      <Button
        size="small"
        variant="primary"
        disabled={!text.trim()}
        onClick={() => {
          const submittedText = text;
          void run(
            () =>
              api.requestForApplication(id, {
                artifact_type: kind,
                request_text: submittedText,
                references: references.split("\n").map((line) => line.trim()).filter(Boolean),
              }),
            () => {
              if (getAppDraft(id).requestText === submittedText) {
                updateAppDraft(id, { requestText: undefined });
                setText("");
              }
            },
          );
        }}
      >
        Save request
      </Button>
      <ul className="small">
        {application.requests.map((request) => (
          <li key={request.request_id}>
            {sentence(words(request.artifact_type))} · {day(request.created_at)}{" "}
            <Badge tone={request.response_status === "drafted" ? "ok" : request.response_status === "invalid-response" ? "error" : "neutral"}>
              {requestStatus[request.response_status] ?? request.response_status}
            </Badge>{" "}
            <code>{request.path}</code>
            {request.response_errors.map((message) => (
              <div key={message}>{message}</div>
            ))}
            {request.artifacts.map((path) => (
              <div key={path}>
                <code>{path}</code>
              </div>
            ))}
            {request.response_status === "drafted" && request.target.kind === "studio-section" && (
              <Link
                to={inlineWordingHref(id, wordingUrlOf(request))}
              >
                Review suggested wording
              </Link>
            )}
            {request.target.kind === "document-review" && typeof request.target.document === "string" && (
              <Link
                to={`/applications/${application.application_id}/review?document=${encodeURIComponent(request.target.document)}&request=${encodeURIComponent(request.path)}`}
              >
                Review the agent's comments
              </Link>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

export function ForgetDetails({ plan }: { plan: ForgetPlan }) {
  return (
    <ul className="small">
      <li>
        <code>{plan.folder}</code> ({plan.files.length} {plan.files.length === 1 ? "file" : "files"})
        {plan.submissions.map((name) => (
          <div key={name}>
            including submission <code>{name}</code>
          </div>
        ))}
      </li>
      {plan.requests.map((path) => (
        <li key={path}>
          <code>{path}</code>
        </li>
      ))}
      {plan.kept_requests.map((path) => (
        <li key={path}>
          <code>{path}</code> is kept: another application uses it too
        </li>
      ))}
      <li>Résumés and saved wording are kept{plan.resume_kept ? `, including ${plan.resume_kept}` : ""}.</li>
    </ul>
  );
}

function DetailsTab({
  application,
  run,
  reload,
  onForgotten,
}: {
  application: FullApplication;
  run: Run;
  reload: () => void;
  onForgotten: () => void;
}) {
  const id = application.application_id;
  const [note, setNote] = useState(() => getAppDraft(id).statusNote ?? "");
  const [title, setTitle] = useState(() => getAppDraft(id).manageTitle ?? application.title);
  const [link, setLink] = useState(() => getAppDraft(id).manageLink ?? application.link ?? "");
  const [plan, setPlan] = useState<ForgetPlan | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const draft = getAppDraft(id);
    if (draft.manageTitle === undefined) setTitle(application.title);
    if (draft.manageLink === undefined) setLink(application.link ?? "");
  }, [id, application.title, application.link]);

  return (
    <>
      <Card title="Name and link">
        <form onSubmit={(event) => event.preventDefault()}>
          <Field label="Title">
            <input
              type="text"
              value={title}
              onChange={(e) => {
                const value = e.target.value;
                setTitle(value);
                updateAppDraft(id, { manageTitle: value === application.title ? undefined : value });
              }}
            />
          </Field>
          <Field label="Link">
            <input
              type="text"
              value={link}
              onChange={(e) => {
                const value = e.target.value;
                setLink(value);
                updateAppDraft(id, { manageLink: value === (application.link ?? "") ? undefined : value });
              }}
            />
          </Field>
          <Button
            type="submit"
            size="small"
            disabled={!title.trim()}
            onClick={() => {
              const submittedTitle = title;
              const submittedLink = link;
              void run(
                () => api.setDetails(id, { title: submittedTitle, link: submittedLink.trim() || null }),
                (updated) => {
                  const draft = getAppDraft(id);
                  if (draft.manageTitle === submittedTitle) {
                    updateAppDraft(id, { manageTitle: undefined });
                    setTitle(updated.title);
                  }
                  if (draft.manageLink === submittedLink) {
                    updateAppDraft(id, { manageLink: undefined });
                    setLink(updated.link ?? "");
                  }
                },
              );
            }}
          >
            Save details
          </Button>
        </form>
          {application.opportunity && (
            <p className="small">
              From <Link to={`/opportunities?view=all&item=${application.opportunity.id}`}>{application.opportunity.title}</Link>{" "}
              <Button size="small" variant="ghost" onClick={() => run(() => api.linkOpportunity(id, null))}>Unlink</Button>
            </p>
          )}
      </Card>
      <DatesCard application={application} run={run} />
      <Card title="History">
        <ul className="small">
          {[...application.history].reverse().map((row, i) => (
            <li key={i}>
              {day(row.on)}: {sentence(words(row.status))}
              {row.interview_on && `, interview on ${day(row.interview_on)}`}
              {row.note && ` (${row.note})`}
            </li>
          ))}
        </ul>
        <form className="row field-row next-step" onSubmit={(event) => event.preventDefault()}>
          <Field label="Add a note">
            <input type="text" value={note}
              onChange={(e) => { setNote(e.target.value); updateAppDraft(id, { statusNote: e.target.value || undefined }); }} />
          </Field>
          <Button type="submit" size="small" disabled={!note.trim()}
            onClick={() => run(() => api.setStatus(id, { status: application.status, on: today(), note: note.trim() }), () => {
              setNote("");
              updateAppDraft(id, { statusNote: undefined });
            })}>
            Add note
          </Button>
        </form>
      </Card>
      <RequestsCard application={application} run={run} reload={reload} />
      <Card title="Manage">
        <ErrorNote error={error} onClose={() => setError(null)} />
        <div className="row">
          <Button size="small" onClick={() => api.openFolder(id).catch((e: Error) => setError(e.message))}>
            Open folder
          </Button>
          <Button size="small" onClick={() => run(() => api.archiveApplication(id, !application.archived))}>
            {application.archived ? "Unarchive" : "Archive"}
          </Button>
          <CopyDebugContextButton applicationId={id} />
        </div>
        <details
          style={{ marginTop: 12 }}
          onToggle={(e) => {
            if (e.currentTarget.open && !plan) api.forgetPreview(id).then(setPlan, (x: Error) => setError(x.message));
          }}
        >
            <summary>Delete this application</summary>
            {plan && (
              <>
                <p className="small">This permanently removes:</p>
                <ForgetDetails plan={plan} />
                <ConfirmWord
                  word="DELETE"
                  label="Delete permanently"
                  onConfirm={() => api.forgetApplication(id, "FORGET").then(onForgotten, (x: Error) => setError(x.message))}
                />
              </>
            )}
        </details>
      </Card>
    </>
  );
}
