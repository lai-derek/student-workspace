// One application: company and role, inline status & deadline, overview & primary action, work, View posting, More.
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
import { inlineWordingHref, parseWordingUrl, sectionHref, type PageSection } from "../inlineLinks";
import { Badge, Button, Card, ConfirmWord, ErrorNote, Field, Section, StatusBadge, words } from "../kit";
import { setPreparationRecord } from "../preparationStore";
import { CopyDebugContextButton, FilesCard, FormMapCard, SubmissionsCard } from "./ApplicationParts";
import DraftApplication from "./DraftApplication";
import PreparationCard from "./PreparationCard";
import { openQuestions, ReferencePane, useReadinessResult, useWide, WorkbenchNav, type Readiness } from "./Workbench";
import { WordingReviewPanel } from "./WordingReview";

type Run = (action: () => Promise<FullApplication>, onSuccess?: (updated: FullApplication) => void) => Promise<boolean>;

const STATUSES: Status[] = ["not-started", "in-progress", "submitted", "interview", "offered", "rejected", "withdrawn"];
const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD in local time

function getPrimaryAction(
  application: FullApplication,
  lastStep?: { label: string; to: string },
  readiness?: Readiness,
): { label: "Prepare" | "Continue" | "Review" | "Confirm"; to: string } {
  const id = application.application_id;
  const draftedRequest = application.requests.find(
    (req) =>
      req.response_status === "drafted" &&
      (req.target.kind === "studio-section" ||
        (req.target.kind === "document-review" && typeof req.target.document === "string")),
  );
  if (draftedRequest) {
    if (draftedRequest.target.kind === "studio-section") {
      return { label: "Review", to: inlineWordingHref(id, wordingUrlOf(draftedRequest)) };
    }
    return {
      label: "Review",
      to: `/applications/${id}/review?document=${encodeURIComponent(String(draftedRequest.target.document))}&request=${encodeURIComponent(draftedRequest.path)}`,
    };
  }
  if (["submitted", "interview", "offered", "rejected", "withdrawn"].includes(application.status)) {
    const reviewable = application.files.find((f) => ["pdf", "markdown", "text", "word"].includes(f.kind));
    if (reviewable) {
      return {
        label: "Review",
        to: `/applications/${id}/review?document=${encodeURIComponent(reviewable.path)}`,
      };
    }
    return { label: "Review", to: sectionHref(id, "prepare") };
  }
  // Every answer and file is in place: the next thing is to look over the package and confirm it.
  if (readiness?.state === "ready") return { label: "Confirm", to: sectionHref(id, "confirm") };
  const hasProgress =
    Boolean(lastStep) ||
    Boolean(application.resume && !application.resume.deleted) ||
    application.files.length > 0 ||
    application.requests.length > 0 ||
    application.submissions.length > 0;
  if (hasProgress) {
    return { label: "Continue", to: lastStep?.to ?? sectionHref(id, "prepare") };
  }
  return { label: "Prepare", to: sectionHref(id, "prepare") };
}

/** The standalone wording review's URL for a drafted request; its page shows it inline. */
function wordingUrlOf(request: FullApplication["requests"][number]): string {
  const version =
    typeof request.target.version_id === "string" ? `&version=${encodeURIComponent(request.target.version_id)}` : "";
  return `/review/wording?request=${encodeURIComponent(request.path)}${version}`;
}

/** Where the suggested next action is done, when that is a part of this page. */
function suggestionSection(application: FullApplication): PageSection | null {
  const text = application.suggested_action ?? "";
  if (text === "Review agent wording") return "wording";
  if (text === "Paste the posting" || text === "Paste the full posting") return "posting";
  if (text.startsWith("Choose a resume")) return "resume";
  if (text === "Record submission") return "submissions";
  return null;
}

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
    <Section id="wording" title="Review agent wording" note={note} done={waiting === 0}>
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
  const [scanRequest, setScanRequest] = useState(0);
  // The parts of this page rest on each other's records: a wording choice changes the attached
  // résumé's version, and a saved answer settles a question of the preparation.
  const [wordingChoices, setWordingChoices] = useState(0);
  const [packageRevision, setPackageRevision] = useState(0);
  // One readiness result for the section links' counts (the same the final check uses).
  const readiness = useReadinessResult(applicationId, `${packageRevision}|${prepJob?.status ?? ""}|${prepJob?.updated_at ?? ""}`);
  const issues = readiness.issues;
  const wide = useWide();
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
  useEffect(() => {
    setApplication(null);
    setPrepJob(null);
    setScanRequest(0); // A request made for another application never reaches this one.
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
    return showSection(hash.slice(1));
  }, [loaded, hash, location.key]);

  // Prepare and Continue ask for the form to be read: the scout follows the saved link.
  useEffect(() => {
    if (!application || (location.state as { scan?: boolean } | null)?.scan !== true) return;
    setScanRequest((count) => count + 1);
    navigate({ pathname: location.pathname, search: location.search, hash: location.hash }, { replace: true, state: null });
  }, [application, location.state]);

  if (!application) {
    return (
      <>
        <ErrorNote error={error} />
        {error ? <Link to="/applications">Back to Applications</Link> : <p className="muted">Loading application…</p>}
      </>
    );
  }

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
              {application.resume.label} was deleted. Choose another resume. Copies already submitted are kept.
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
      <WorkbenchNav issues={issues} />
      <div className={wide ? "workbench" : undefined}>
      <div className="workbench-main">
      {!wide && <InlineReference application={application} />}
      <div id="overview"><OverviewCard key={`overview-${application.application_id}`} application={application} run={run} readiness={readiness} /></div>
      <PreparationCard
        key={`preparation-${application.application_id}`}
        application={application}
        resumes={resumes}
        onJobChange={setPrepJob}
        packageRevision={packageRevision}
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
      <WordingSection
        key={`wording-${application.application_id}`}
        application={application}
        job={prepJob}
        onChosen={() => {
          setWordingChoices((count) => count + 1);
          void load();
        }}
      />
      <FormMapCard key={`form-map-${application.application_id}`} application={application} />
      <DraftApplication
        key={`drafting-${application.application_id}`}
        applicationId={application.application_id}
        job={prepJob}
        scanRequest={scanRequest}
        revision={`${application.link ?? ""}|${application.resume?.version_id ?? ""}|${wordingChoices}`}
        onPackageChange={() => setPackageRevision((count) => count + 1)}
      />
      <ResumeCard application={application} resumes={resumes} run={run} />
      <FilesCard application={application} />
      <SubmissionsCard key={`submissions-${application.application_id}`} application={application} run={run} />
      <PostingDisclosure key={`posting-${application.application_id}`} application={application} run={run} />
      <MoreDisclosure
        key={`more-${application.application_id}`}
        application={application}
        run={run}
        reload={load}
        onForgotten={() => navigate("/applications")}
      />
      </div>
      {wide && <aside className="workbench-aside"><ReferencePane application={application} /></aside>}
      </div>
    </>
  );
}

/** On a narrow window the reference opens inline, and only when asked (no PDF loads otherwise). */
function InlineReference({ application }: { application: FullApplication }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="card reference-inline" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="disclosure-summary">Reference: résumé, posting, documents</summary>
      {open && <ReferencePane application={application} />}
    </details>
  );
}

function HeaderSection({ application, run, busy }: { application: FullApplication; run: Run; busy: boolean }) {
  const id = application.application_id;
  const [status, setStatus] = useState<string>(application.status);
  const [on, setOn] = useState(today());
  const [interviewOn, setInterviewOn] = useState(application.interview_on ?? "");
  const [note, setNote] = useState(() => getAppDraft(id).statusNote ?? "");
  const deadline = application.effective_deadline;
  const own = application.deadline?.source === "student" ? application.deadline : null;
  const [date, setDate] = useState(own?.date ?? "");
  const [time, setTime] = useState(own?.time ?? "");
  const [zone, setZone] = useState(own?.time_zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone);
  const changed = status !== application.status || (status === "interview" && interviewOn !== (application.interview_on ?? ""));

  useEffect(() => {
    setStatus(application.status);
    setInterviewOn(application.interview_on ?? "");
  }, [application.status, application.interview_on]);

  return (
    <Card>
      <div className="small muted" style={{ marginBottom: 4 }}>
        <Link to="/applications">Applications</Link>
        {application.opportunity?.organization && <> · {application.opportunity.organization}</>}
      </div>
      <div className="row" style={{ marginBottom: 10 }}>
        <h1 className="grow" style={{ margin: 0 }}>
          {application.title}
        </h1>
        {busy && (
          <span className="small muted" role="status">
            Saving…
          </span>
        )}
        <StatusBadge status={application.status} archived={application.archived} />
      </div>
      <div className="toolbar app-meta">
        <div className="row">
          <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: "auto" }}>
            {STATUSES.map((value) => (
              <option key={value} value={value}>
                {words(value)}
              </option>
            ))}
          </select>
          {status === "interview" && (
            <input
              type="date"
              aria-label="Interview date (optional)"
              value={interviewOn}
              onChange={(e) => setInterviewOn(e.target.value)}
            />
          )}
          <Button
            size="small"
            variant="primary"
            disabled={!changed && !note.trim()}
            onClick={() => {
              const submittedNote = note;
              void run(
                () =>
                  api.setStatus(id, {
                    status,
                    on: on || undefined,
                    interview_on: status === "interview" && interviewOn ? interviewOn : undefined,
                    note: submittedNote.trim() || undefined,
                  }),
                () => {
                  if ((getAppDraft(id).statusNote ?? "") === submittedNote) {
                    updateAppDraft(id, { statusNote: undefined });
                    setNote("");
                  }
                },
              );
            }}
          >
            Save status
          </Button>
          <details className="inline-disclosure">
            <summary className="btn btn-ghost btn-small">Edit date & note</summary>
            <div className="disclosure-panel row">
              <Field label="Date">
                <input type="date" value={on} onChange={(e) => setOn(e.target.value)} />
              </Field>
              <Field label="Note (optional)">
                <input
                  type="text"
                  value={note}
                  onChange={(e) => {
                    const value = e.target.value;
                    setNote(value);
                    updateAppDraft(id, { statusNote: value || undefined });
                  }}
                />
              </Field>
            </div>
          </details>
        </div>
        <div className="row">
          <span className="small">
            <b>Deadline:</b>{" "}
            {deadline ? (
              <>
                {[deadline.date, deadline.time, deadline.time_zone].filter(Boolean).join(" ")}{" "}
                <span className="muted">
                  {{ student: "set by you", verified: "verified on the board", stated: "stated by the source, unverified" }[deadline.source]}
                </span>
              </>
            ) : (
              <span className="muted">none recorded</span>
            )}
          </span>
          <details className="inline-disclosure">
            <summary className="btn btn-small">Edit</summary>
            <div className="disclosure-panel">
              <div className="row">
                <Field label="Your own deadline">
                  <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
                </Field>
                <Field label="Time (optional)">
                  <input type="time" value={time} onChange={(e) => setTime(e.target.value)} />
                </Field>
                <Field label="Time zone">
                  <input type="text" value={zone} onChange={(e) => setZone(e.target.value)} />
                </Field>
              </div>
              <div className="row">
                <Button
                  size="small"
                  disabled={!date}
                  onClick={() =>
                    run(() =>
                      api.setDetails(id, {
                        deadline: { date, time: time || null, time_zone: zone.trim() || null },
                      }),
                    )
                  }
                >
                  Save deadline
                </Button>
                {own && (
                  <Button size="small" variant="ghost" onClick={() => run(() => api.setDetails(id, { deadline: null }))}>
                    Remove my deadline
                  </Button>
                )}
              </div>
            </div>
          </details>
        </div>
      </div>
    </Card>
  );
}

/**
 * Only what needs action: the next step, how many questions are open, where the résumé stands and,
 * once nothing blocks it, Confirm. Everything else is one click away behind the section links.
 */
function OverviewCard({ application, run, readiness }: { application: FullApplication; run: Run; readiness: Readiness }) {
  const id = application.application_id;
  const initialDraft = getAppDraft(id);
  const [text, setText] = useState(() => initialDraft.nextActionText ?? application.next_action?.text ?? "");
  const [date, setDate] = useState(() => initialDraft.nextActionDate ?? application.next_action?.date ?? "");
  const [editOpen, setEditOpen] = useState(
    () => initialDraft.nextActionText !== undefined || initialDraft.nextActionDate !== undefined,
  );
  const lastStep = initialDraft.lastStep;
  const primary = getPrimaryAction(application, lastStep, readiness);
  const suggestedSection = suggestionSection(application);
  const resume = application.resume;
  const resumeStale = readiness.issues.some((row) => row.key === "resume_stale");
  const resumeText = !resume
    ? "none linked"
    : resume.deleted
      ? "deleted, choose another"
      : resumeStale
        ? `${resume.label}, attach the current PDF`
        : resume.label;
  const questions = openQuestions(readiness.issues);

  useEffect(() => {
    const draft = getAppDraft(id);
    if (draft.nextActionText === undefined) setText(application.next_action?.text ?? "");
    if (draft.nextActionDate === undefined) setDate(application.next_action?.date ?? "");
  }, [id, application.next_action?.text, application.next_action?.date]);

  return (
    <Card>
      <div className="row app-overview">
        <div className="grow">
          <div>
            {application.next_action ? (
              <>
                <b>{application.next_action.text}</b>
                {application.next_action.date && ` by ${application.next_action.date}`}{" "}
                <span className="small muted">(yours)</span>
              </>
            ) : (
              <>
                <b>{application.suggested_action}</b> <span className="small muted">(suggested)</span>
                {suggestedSection && (
                  <>
                    {" "}
                    <Link
                      className="btn btn-secondary btn-small"
                      to={sectionHref(id, suggestedSection)}
                      aria-label={`Go to: ${application.suggested_action}`}
                    >
                      Go
                    </Link>
                  </>
                )}
              </>
            )}{" "}
            <details
              className="inline-disclosure"
              open={editOpen}
              onToggle={(e) => setEditOpen(e.currentTarget.open)}
            >
              <summary className="btn btn-ghost btn-small">Edit</summary>
              <div className="disclosure-panel">
                <div className="row">
                  <Field label="Your own next action">
                    <input
                      type="text"
                      value={text}
                      onChange={(e) => {
                        const value = e.target.value;
                        setText(value);
                        updateAppDraft(id, { nextActionText: value });
                      }}
                    />
                  </Field>
                  <Field label="By (optional)">
                    <input
                      type="date"
                      value={date}
                      onChange={(e) => {
                        const value = e.target.value;
                        setDate(value);
                        updateAppDraft(id, { nextActionDate: value });
                      }}
                    />
                  </Field>
                </div>
                <div className="row">
                  <Button
                    size="small"
                    disabled={!text.trim()}
                    onClick={() => {
                      const submittedText = text;
                      const submittedDate = date;
                      void run(
                        () => api.setDetails(id, { next_action: { text: submittedText.trim(), date: submittedDate || null } }),
                        (updated) => {
                          const draft = getAppDraft(id);
                          if (draft.nextActionText === submittedText) {
                            updateAppDraft(id, { nextActionText: undefined });
                            setText(updated.next_action?.text ?? "");
                          }
                          if (draft.nextActionDate === submittedDate) {
                            updateAppDraft(id, { nextActionDate: undefined });
                            setDate(updated.next_action?.date ?? "");
                          }
                        },
                      );
                    }}
                  >
                    Save next action
                  </Button>
                  {application.next_action && (
                    <Button
                      size="small"
                      variant="ghost"
                      onClick={() => {
                        const submittedText = text;
                        const submittedDate = date;
                        void run(
                          () => api.setDetails(id, { next_action: null }),
                          () => {
                            const draft = getAppDraft(id);
                            if (draft.nextActionText === undefined || draft.nextActionText === submittedText) {
                              updateAppDraft(id, { nextActionText: undefined });
                              setText("");
                            }
                            if (draft.nextActionDate === undefined || draft.nextActionDate === submittedDate) {
                              updateAppDraft(id, { nextActionDate: undefined });
                              setDate("");
                            }
                          },
                        );
                      }}
                    >
                      Clear
                    </Button>
                  )}
                </div>
              </div>
            </details>
          </div>
          <ul className="overview-facts small" aria-label="Needs action">
            {readiness.state === "unscanned" && (
              <li>
                <Link to={sectionHref(id, "form")}>Form not read yet</Link>
              </li>
            )}
            {(readiness.state === "needs_input" || readiness.state === "ready") && (
              <li>
                <Link to={sectionHref(id, "answers")}>
                  {questions === 0 ? "No open questions" : `${questions} open ${questions === 1 ? "question" : "questions"}`}
                </Link>
              </li>
            )}
            <li>
              <Link to={sectionHref(id, "resume")}>Résumé: {resumeText}</Link>
            </li>
            {readiness.state === "confirmed" && (
              <li>
                <Badge tone="ok">Package confirmed</Badge>
              </li>
            )}
            {lastStep && <li className="muted">Last step: {lastStep.label}</li>}
          </ul>
        </div>
        <Link
          className="btn btn-primary"
          to={primary.to}
          // Prepare and Continue on a form not yet read send the scout (the drafting part scans on arrival).
          state={primary.to === sectionHref(id, "prepare") && application.link ? { scan: true } : undefined}
          onClick={() =>
            updateAppDraft(id, {
              lastStep: {
                label: primary.to === sectionHref(id, "prepare") ? "Prepare application" : primary.label,
                to: primary.to,
              },
            })
          }
        >
          {primary.label}
        </Link>
      </div>
    </Card>
  );
}

function ResumeCard({ application, resumes, run }: { application: FullApplication; resumes: ResumeSummary[]; run: Run }) {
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
    <Card title="Resume">
      <div className="row">
        <div className="grow">
          {resume ? (
            resume.deleted ? (
              <span className="muted">{resume.label} (deleted)</span>
            ) : (
              <Link
                to={`/resumes/${resume.version_id}`}
                onClick={() =>
                  updateAppDraft(id, {
                    lastStep: { label: `Résumé: ${resume.label}`, to: `/resumes/${resume.version_id}` },
                  })
                }
              >
                {resume.label}
              </Link>
            )
          ) : (
            <span className="muted">No resume linked.</span>
          )}
        </div>
        {resume && (
          <Button size="small" variant="ghost" onClick={() => run(() => api.linkResume(id, null))}>
            Use none
          </Button>
        )}
      </div>
      <details
        className="inline-disclosure"
        style={{ marginTop: 8 }}
        open={chooseOpen}
        onToggle={(e) => setChooseOpen(e.currentTarget.open)}
      >
        <summary className="btn btn-small">{resume && !resume.deleted ? "Edit" : "Choose resume"}</summary>
        <div className="disclosure-panel">
          <div className="row">
            <Field label="An existing version" hint="Reuse links that exact version. Copy makes a separate resume.">
              <select value={choice} onChange={(e) => setChoice(e.target.value)}>
                <option value="">Choose…</option>
                {resumes
                  .filter((r) => !r.archived)
                  .flatMap((r) =>
                    r.versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        {r.name} · {v.name}
                        {v.used_by.length ? ` (used by ${v.used_by.length})` : ""}
                      </option>
                    )),
                  )}
              </select>
            </Field>
          </div>
          <div className="row">
            <Button variant="primary" disabled={!choice} onClick={() => run(() => api.linkResume(id, choice))}>
              Reuse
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
          </div>
        </div>
      </details>
    </Card>
    </div>
  );
}

function PostingDisclosure({ application, run }: { application: FullApplication; run: Run }) {
  const id = application.application_id;
  const serverText = application.posting?.kind === "full" ? application.posting.text : "";
  const [text, setText] = useState(() => getAppDraft(id).postingText ?? serverText);
  const [editing, setEditing] = useState(() => getAppDraft(id).postingEditing ?? false);
  const [open, setOpen] = useState(() => Boolean(getAppDraft(id).postingEditing));
  const posting = application.posting;
  const { hash, key } = useLocation();

  useEffect(() => {
    if (getAppDraft(id).postingText === undefined) setText(serverText);
  }, [id, serverText]);
  // "Paste the posting" in the suggested action links here.
  useEffect(() => {
    if (hash === "#posting") setOpen(true);
  }, [hash, key]);

  return (
    <details id="posting" className="card" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="disclosure-summary">
        View posting {posting && <Badge tone="neutral">{posting.kind === "excerpt" ? "excerpt" : "full text"}</Badge>}
      </summary>
      <div style={{ marginTop: 12 }}>
        <div className="row" style={{ marginBottom: 8 }}>
          <p className="small muted grow" style={{ margin: 0 }}>
            {application.link && (
              <>
                <a href={application.link} target="_blank" rel="noopener noreferrer">
                  Open link
                </a>{" "}
                ·{" "}
              </>
            )}
            {posting ? `Copied ${posting.copied_at.slice(0, 10)}` : "No posting copied yet."}
          </p>
          <Button
            size="small"
            onClick={() => {
              const next = !editing;
              setEditing(next);
              updateAppDraft(id, { postingEditing: next || undefined });
            }}
          >
            {editing ? "Cancel" : "Paste the full posting"}
          </Button>
        </div>
        {editing ? (
          <>
            <Field label="Posting text" hint="Replaces this application's one copy of the posting.">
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
          posting && <div style={{ whiteSpace: "pre-wrap", maxHeight: 260, overflow: "auto" }}>{posting.text}</div>
        )}
      </div>
    </details>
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
    <Card title="Agent requests" actions={<Button size="small" onClick={reload}>Refresh</Button>}>
      <p className="small muted">
        Saves a request folder in <code>requests/</code>. Give its <code>HANDOFF.md</code> to your agent. Nothing is
        submitted.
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
                {words(value)}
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
            {words(request.artifact_type)} · {request.created_at?.slice(0, 10)}{" "}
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
                Review agent wording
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
    </Card>
  );
}

export function ForgetDetails({ plan }: { plan: ForgetPlan }) {
  return (
    <ul className="small">
      <li>
        <code>{plan.folder}</code> ({plan.files.length} files)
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
      <li>Resumes and saved wording are kept{plan.resume_kept ? `, including ${plan.resume_kept}` : ""}.</li>
    </ul>
  );
}

function MoreDisclosure({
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
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(() => getAppDraft(id).manageTitle ?? application.title);
  const [link, setLink] = useState(() => getAppDraft(id).manageLink ?? application.link ?? "");
  const [opportunity, setOpportunity] = useState(() => getAppDraft(id).manageOpportunity ?? application.opportunity_id ?? "");
  const [plan, setPlan] = useState<ForgetPlan | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const draft = getAppDraft(id);
    if (draft.manageTitle === undefined) setTitle(application.title);
    if (draft.manageLink === undefined) setLink(application.link ?? "");
    if (draft.manageOpportunity === undefined) setOpportunity(application.opportunity_id ?? "");
  }, [id, application.title, application.link, application.opportunity_id]);

  return (
    <details className="card" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="disclosure-summary">More</summary>
      <div style={{ marginTop: 12 }}>
        <Card title="Status history">
          <ul className="small">
            {[...application.history].reverse().map((row, i) => (
              <li key={i}>
                {row.on}: {words(row.status)}
                {row.interview_on && `, interview on ${row.interview_on}`}
                {row.note && ` (${row.note})`}
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Diagnostics">
          <CopyDebugContextButton applicationId={id} />
        </Card>
        <RequestsCard application={application} run={run} reload={reload} />
        <Card
          title="Details and management"
          actions={
            <div className="row">
              <Button size="small" onClick={() => api.openFolder(id).catch((e: Error) => setError(e.message))}>
                Open folder
              </Button>
              <Button size="small" onClick={() => run(() => api.archiveApplication(id, !application.archived))}>
                {application.archived ? "Unarchive" : "Archive"}
              </Button>
            </div>
          }
        >
          <p className="small muted">
            Folder: <code>{application.path}</code>
          </p>
          <Field label="Title">
            <input
              type="text"
              value={title}
              onChange={(e) => {
                const value = e.target.value;
                setTitle(value);
                updateAppDraft(id, { manageTitle: value });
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
                updateAppDraft(id, { manageLink: value });
              }}
            />
          </Field>
          <Button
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
          <Field label="Linked opportunity" hint="A board item's ID. Leave empty to unlink.">
            <input
              type="text"
              value={opportunity}
              onChange={(e) => {
                const value = e.target.value;
                setOpportunity(value);
                updateAppDraft(id, { manageOpportunity: value });
              }}
            />
          </Field>
          <Button
            size="small"
            onClick={() => {
              const submittedOpportunity = opportunity;
              void run(
                () => api.linkOpportunity(id, submittedOpportunity.trim() || null),
                (updated) => {
                  if (getAppDraft(id).manageOpportunity === submittedOpportunity) {
                    updateAppDraft(id, { manageOpportunity: undefined });
                    setOpportunity(updated.opportunity_id ?? "");
                  }
                },
              );
            }}
          >
            Save link
          </Button>{" "}
          {application.opportunity && (
            <Link to={`/opportunities?view=all&item=${application.opportunity.id}`}>{application.opportunity.title}</Link>
          )}
          <details
            style={{ marginTop: 12 }}
            onToggle={(e) => {
              if (e.currentTarget.open && !plan) api.forgetPreview(id).then(setPlan, (x: Error) => setError(x.message));
            }}
          >
            <summary>Forget Completely</summary>
            <ErrorNote error={error} />
            {plan && (
              <>
                <p className="small">This permanently removes:</p>
                <ForgetDetails plan={plan} />
                <ConfirmWord
                  word="FORGET"
                  label="Forget Completely"
                  onConfirm={() => api.forgetApplication(id, "FORGET").then(onForgotten, (x: Error) => setError(x.message))}
                />
              </>
            )}
          </details>
        </Card>
      </div>
    </details>
  );
}
