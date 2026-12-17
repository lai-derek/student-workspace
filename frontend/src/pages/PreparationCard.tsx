import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import {
  api,
  ApiError,
  normalizeFailure,
  type Failure,
  type FullApplication,
  type PreparationBlocker,
  type PreparationJob,
  type PreparationStepStatus,
  type PreparationView,
  type ResumeSummary,
} from "../api";
import { nextRequestSeq } from "../draftStore";
import { inlineWordingHref, resumePickerHref, sectionHref } from "../inlineLinks";
import { Badge, Button, Card, ErrorNote, Field, Meter, preparationLabel, words } from "../kit";
import {
  dismissNoAiNotice,
  isNoAiNoticeDismissed,
  setPreparationRecord,
  useTrackedPreparations,
} from "../preparationStore";

const POLL_MS = 1500;
const POLL_TIMEOUT_MS = 20_000;

const STEP_TONE: Record<PreparationStepStatus, "ok" | "warning" | "error" | "neutral"> = {
  done: "ok",
  skipped: "neutral",
  running: "neutral",
  pending: "neutral",
  blocked: "warning",
  paused: "warning",
  failed: "error",
  stale: "warning",
};

const JOB_TONE: Record<PreparationJob["status"], "ok" | "warning" | "error" | "neutral"> = {
  ready_for_review: "ok",
  waiting_for_student: "warning",
  paused: "warning",
  interrupted: "warning",
  failed: "error",
  running: "neutral",
  cancelled: "neutral",
};

const PAUSE_REASON_LABEL: Record<Failure["reason"], string> = {
  no_provider: "AI not connected",
  disconnected: "AI not connected",
  usage_limit: "Usage limit reached",
  sign_in_expired: "ChatGPT sign-in expired",
  provider_error: "AI provider error",
  bad_source: "Source couldn't be read",
  empty_result: "No results returned",
  workspace_error: "Workspace error",
  needs_sign_in: "Needs you to sign in",
  human_check: "Needs you to complete a check",
  needs_code: "Needs a code sent to you",
  call_limit: "Reached the AI call limit",
};

function basename(path: string): string {
  const idx = path.lastIndexOf("/");
  return idx >= 0 ? path.slice(idx + 1) : path;
}

function stoppedStepTitles(job: PreparationJob): string[] {
  const byId = new Map(job.steps.map((s) => [s.id, s.title]));
  const ids =
    job.status === "paused" && job.paused?.steps?.length
      ? [...job.paused.steps]
      : job.steps
          .filter((s) => s.status === "paused" || s.status === "failed" || s.status === "blocked")
          .map((s) => s.id);
  const errorStep = job.error && typeof job.error === "object" ? job.error.step : undefined;
  if (errorStep && !ids.includes(errorStep)) ids.push(errorStep);
  const wanted = new Set(ids);
  const ordered = job.steps.filter((s) => wanted.has(s.id)).map((s) => s.title);
  const extra = ids.filter((id) => !byId.has(id)).map((id) => words(id));
  return [...ordered, ...extra];
}

/** Seconds until a provider-requested retry delay elapses. Never retries on its own. */
export function useRetryCountdown(retryAfter: number | null | undefined, key: string): number {
  const seconds = retryAfter && retryAfter > 0 ? Math.ceil(retryAfter) : 0;
  const [remaining, setRemaining] = useState(seconds);
  const remainingRef = useRef(seconds);
  useEffect(() => {
    remainingRef.current = seconds;
    setRemaining(seconds);
    if (seconds <= 0) return;
    const deadline = Date.now() + seconds * 1000;
    const timer = window.setInterval(() => {
      // Count elapsed ticks as well as the wall-clock deadline, so a single
      // large timer advance still lands on the right remaining seconds.
      remainingRef.current = Math.max(0, remainingRef.current - 1);
      const byDeadline = Math.ceil((deadline - Date.now()) / 1000);
      const left = Math.max(0, Math.min(remainingRef.current, byDeadline > 0 ? byDeadline : remainingRef.current));
      remainingRef.current = left;
      setRemaining(left);
      if (left <= 0) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [key, seconds]);
  return remaining;
}

export interface FailureActionsProps {
  failure: Failure | string | null | undefined;
  onRetry?: () => void;
  retryDisabled?: boolean;
  retryRemaining?: number;
  countdownKey?: string;
  fillMyselfHref?: string;
  editSourceHref?: string;
}

/** The buttons/links a backend failure offers, mapped to the app's existing routes. */
export function FailureActions({
  failure,
  onRetry,
  retryDisabled = false,
  retryRemaining: controlledRemaining,
  countdownKey,
  fillMyselfHref = "/opportunities",
  editSourceHref = "/workspace#settings",
}: FailureActionsProps) {
  const normalized = normalizeFailure(failure as unknown);
  const internalRemaining = useRetryCountdown(
    controlledRemaining === undefined ? (normalized?.retry_after ?? null) : null,
    countdownKey ?? (normalized ? `${normalized.reason}|${normalized.message}|${normalized.retry_after ?? ""}` : ""),
  );
  const remaining = controlledRemaining ?? internalRemaining;
  if (!normalized) return null;
  return (
    <div className="row" style={{ flexWrap: "wrap" }}>
      {normalized.actions.map((action) => {
        if (action === "retry") {
          return onRetry ? (
            <Button
              key={action}
              size="small"
              variant="primary"
              disabled={retryDisabled || remaining > 0}
              onClick={onRetry}
            >
              Retry
            </Button>
          ) : null;
        }
        if (action === "continue") {
          return onRetry ? (
            <Button key={action} size="small" variant="primary" disabled={retryDisabled} onClick={onRetry}>
              Continue
            </Button>
          ) : null;
        }
        if (action === "reconnect") {
          return (
            <Link key={action} className="btn btn-small" to="/assistant">
              Reconnect AI
            </Link>
          );
        }
        if (action === "open_workspace") {
          return (
            <Link key={action} className="btn btn-small" to="/workspace">
              Open Workspace
            </Link>
          );
        }
        if (action === "fill_myself") {
          return (
            <Link key={action} className="btn btn-small" to={fillMyselfHref}>
              Fill myself
            </Link>
          );
        }
        if (action === "edit_source") {
          return (
            <Link key={action} className="btn btn-small" to={editSourceHref}>
              Edit source
            </Link>
          );
        }
        return null;
      })}
      {remaining > 0 && <span className="small muted">Try again in {remaining} s</span>}
    </div>
  );
}

/** A failure message with its actions, for status areas outside preparation. */
export function FailureNotice({ failure, ...rest }: FailureActionsProps) {
  const normalized = normalizeFailure(failure as unknown);
  if (!normalized) return null;
  return (
    <div className="prep-issue" role="status">
      <p style={{ margin: "0 0 8px" }}>{normalized.message}</p>
      <FailureActions failure={normalized} {...rest} />
    </div>
  );
}

export default function PreparationCard({
  application,
  resumes,
  onRefreshApplication,
  onJobChange,
  packageRevision = 0,
}: {
  application: FullApplication;
  resumes: ResumeSummary[];
  onRefreshApplication: () => void;
  /** Called with each preparation job the card shows, so the sections below follow it. */
  onJobChange?: (job: PreparationJob | null) => void;
  /** Goes up when the package was changed below: an answer saved there settles a question here. */
  packageRevision?: number;
}) {
  const id = application.application_id;
  const [prepView, setPrepView] = useState<PreparationView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [answersDraft, setAnswersDraft] = useState<Record<string, string>>({});
  const [answerErrors, setAnswerErrors] = useState<Record<string, string>>({});
  const [resumePickerOpen, setResumePickerOpen] = useState(false);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [blockerResumeId, setBlockerResumeId] = useState("");
  const [staleNotice, setStaleNotice] = useState<string | null>(null);
  const [documentDraftOpen, setDocumentDraftOpen] = useState(false);
  // Bumped after an action so the progress poll starts again even if the action cut one short.
  const [pollKick, setPollKick] = useState(0);

  // Subscribe to preparationStore so dismissing no-AI notice triggers a re-render.
  useTrackedPreparations();
  const noAiDismissed = isNoAiNoticeDismissed(id);

  const mountedRef = useRef(true);
  const activeIdRef = useRef(id);
  activeIdRef.current = id;
  const latestSeqRef = useRef(0);
  const activePollAbortRef = useRef<AbortController | null>(null);
  const lastJobSnapshotRef = useRef<string | null>(null);
  // The callbacks and title change with every render of the page above. Reading them through refs
  // keeps the poll below from being torn down and restarted each time.
  const onRefreshRef = useRef(onRefreshApplication);
  onRefreshRef.current = onRefreshApplication;
  const onJobChangeRef = useRef(onJobChange);
  onJobChangeRef.current = onJobChange;
  const titleRef = useRef(application.title);
  titleRef.current = application.title;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const pinnedVersions = useMemo(
    () =>
      resumes
        .filter((r) => !r.archived)
        .flatMap((r) =>
          r.versions
            .filter((v) => v.pinned)
            .map((v) => ({ id: v.id, label: `${r.name} · ${v.name}` })),
        ),
    [resumes],
  );

  useEffect(() => {
    if (pinnedVersions.length > 0 && !pinnedVersions.some((v) => v.id === selectedVersionId)) {
      setSelectedVersionId(pinnedVersions[0].id);
    }
    if (pinnedVersions.length > 0 && !pinnedVersions.some((v) => v.id === blockerResumeId)) {
      setBlockerResumeId(pinnedVersions[0].id);
    }
  }, [pinnedVersions, selectedVersionId, blockerResumeId]);

  const applyPrepView = useCallback(
    (next: PreparationView, targetId: string, { refreshApp }: { refreshApp: boolean }) => {
      if (!mountedRef.current || activeIdRef.current !== targetId) return;
      setPrepView(next);
      setPollError(null);
      setPreparationRecord(targetId, titleRef.current, next.job);
      onJobChangeRef.current?.(next.job);
      const snapshot = next.job
        ? `${next.job.job_id}|${next.job.status}|${next.job.progress.done}|${next.job.updated_at}`
        : "none";
      if (refreshApp && lastJobSnapshotRef.current !== null && lastJobSnapshotRef.current !== snapshot) {
        onRefreshRef.current();
      }
      lastJobSnapshotRef.current = snapshot;
    },
    [],
  );

  // Initial load on mount / applicationId change (never calls POST start).
  useEffect(() => {
    const targetId = id;
    const seq = nextRequestSeq();
    const controller = new AbortController();
    setPrepView(null);
    setError(null);
    setPollError(null);
    setStaleNotice(null);
    setDocumentDraftOpen(false);
    setAnswersDraft({});
    setAnswerErrors({});
    setResumePickerOpen(false);
    lastJobSnapshotRef.current = null;
    if (application.preparation !== undefined) {
      setPreparationRecord(targetId, application.title, application.preparation);
    }

    api.preparation(targetId, controller.signal).then(
      (next) => {
        if (controller.signal.aborted || seq < latestSeqRef.current) return;
        latestSeqRef.current = seq;
        applyPrepView(next, targetId, { refreshApp: false });
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        if (!mountedRef.current || activeIdRef.current !== targetId) return;
        setError(err instanceof Error ? err.message : "Could not load application preparation.");
      },
    );

    return () => {
      controller.abort();
    };
    // Intentionally keyed only on `id` so application reloads don't reset preparation state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const packageRevisionRef = useRef(packageRevision);
  useEffect(() => {
    if (packageRevisionRef.current === packageRevision) return;
    packageRevisionRef.current = packageRevision;
    const seq = nextRequestSeq();
    api.preparation(id).then(
      (next) => {
        if (seq < latestSeqRef.current) return;
        latestSeqRef.current = seq;
        applyPrepView(next, id, { refreshApp: true });
      },
      () => undefined, // The card keeps what it shows; its next read catches up.
    );
  }, [id, packageRevision, applyPrepView]);

  // Poll GET /preparation every 1.5s while status === "running". The poll goes on until the job
  // stops running: a failed, slow or cut-short request only delays the next one.
  const isRunning = prepView?.job?.status === "running";
  useEffect(() => {
    if (!isRunning) return;
    const targetId = id;
    let active = true;
    let timer: number | undefined;
    let failures = 0;

    const schedule = () => {
      if (!active) return;
      timer = window.setTimeout(() => {
        if (!active) return;
        const controller = new AbortController();
        activePollAbortRef.current?.abort();
        activePollAbortRef.current = controller;
        let timedOut = false;
        const limit = window.setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, POLL_TIMEOUT_MS);
        const seq = nextRequestSeq();
        api.preparation(targetId, controller.signal).then(
          (next) => {
            window.clearTimeout(limit);
            if (!active || controller.signal.aborted) return;
            failures = 0;
            try {
              if (seq >= latestSeqRef.current) {
                latestSeqRef.current = seq;
                applyPrepView(next, targetId, { refreshApp: true });
              }
            } finally {
              if (next.job?.status === "running") schedule();
            }
          },
          (err: unknown) => {
            window.clearTimeout(limit);
            if (!active || (controller.signal.aborted && !timedOut)) return;
            failures += 1;
            // A single failed refresh is usually a file briefly in use; report repeated failures.
            if (failures >= 3 && mountedRef.current && activeIdRef.current === targetId) {
              setPollError(err instanceof Error ? err.message : "Could not refresh preparation progress.");
            }
            // Keep polling: one failed refresh must not leave progress frozen.
            schedule();
          },
        );
      }, POLL_MS);
    };

    schedule();
    return () => {
      active = false;
      if (timer !== undefined) window.clearTimeout(timer);
      activePollAbortRef.current?.abort();
      activePollAbortRef.current = null;
    };
  }, [id, isRunning, applyPrepView, pollKick]);

  const countdownJob = prepView?.job ?? null;
  const countdownFailure = countdownJob
    ? normalizeFailure((countdownJob.status === "paused" ? countdownJob.paused : countdownJob.error) as unknown)
    : null;
  const countdownKey = countdownJob
    ? `${countdownJob.job_id}|${countdownJob.status}|${countdownFailure?.reason ?? ""}|${countdownFailure?.message ?? ""}|${countdownJob.updated_at}`
    : "";
  const retryRemaining = useRetryCountdown(countdownFailure?.retry_after ?? null, countdownKey);

  function clearAnswerError(blockerId: string) {
    setAnswerErrors((prev) => {
      if (!(blockerId in prev)) return prev;
      const next = { ...prev };
      delete next[blockerId];
      return next;
    });
  }

  function updateAnswerDraft(blockerId: string, value: string) {
    setAnswersDraft((prev) => ({ ...prev, [blockerId]: value }));
    clearAnswerError(blockerId);
  }

  function clearAnswerDraft(blockerId: string) {
    setAnswersDraft((prev) => {
      const next = { ...prev };
      delete next[blockerId];
      return next;
    });
    clearAnswerError(blockerId);
  }

  async function runAction(
    action: () => Promise<PreparationView>,
    onSuccess?: () => void,
    handlers?: { onError?: (message: string) => void },
  ) {
    const targetId = activeIdRef.current;
    activePollAbortRef.current?.abort();
    const seq = nextRequestSeq();
    setBusy(true);
    setError(null);
    setStaleNotice(null);
    try {
      const next = await action();
      if (seq > latestSeqRef.current) {
        latestSeqRef.current = seq;
      }
      onSuccess?.();
      applyPrepView(next, targetId, { refreshApp: true });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // The displayed job is stale: show the latest preparation without retrying the action.
        if (mountedRef.current && activeIdRef.current === targetId) {
          setStaleNotice("This preparation changed. Showing the latest.");
        }
        try {
          const reloadSeq = nextRequestSeq();
          const next = await api.preparation(targetId);
          if (reloadSeq > latestSeqRef.current) {
            latestSeqRef.current = reloadSeq;
          }
          applyPrepView(next, targetId, { refreshApp: true });
        } catch {
          // Keep the stale notice; a later refresh/poll will load the latest view.
        }
      } else if (mountedRef.current && activeIdRef.current === targetId) {
        const message =
          err instanceof ApiError || err instanceof Error ? err.message : "Preparation action failed.";
        if (handlers?.onError) {
          handlers.onError(message);
        } else {
          setError(message);
        }
      }
    } finally {
      if (mountedRef.current && activeIdRef.current === targetId) {
        setBusy(false);
        setPollKick((count) => count + 1);
      }
    }
  }

  // If the backend isn't wired up in an isolated 0.7.8 test (no preparation field & fetch not mocked),
  // stay silent unless there is an explicit error or loaded view.
  if (prepView === null && !error && !staleNotice && !application.preparation) {
    return null;
  }

  const job = prepView?.job ?? null;
  const unresolved: PreparationBlocker[] = job
    ? (job.questions?.length ? job.questions : job.blockers).filter((row) => !row.resolved)
    : [];
  const pausedFailure = job ? normalizeFailure(job.paused as unknown) : null;
  const errorFailure = job ? normalizeFailure(job.error as unknown) : null;
  const activeFailure = job?.status === "paused" ? pausedFailure : errorFailure;
  const showNoAiNotice = Boolean(
    prepView &&
      !prepView.ai_connected &&
      !noAiDismissed &&
      (!job ||
        (job.status === "paused" &&
          (pausedFailure?.reason === "no_provider" || pausedFailure?.reason === "disconnected"))),
  );
  // When the paused failure already offers these links, don't repeat them in the notice above.
  const noAiNoticeLinksDuplicated = Boolean(
    job?.status === "paused" &&
      activeFailure?.actions.includes("reconnect") &&
      activeFailure?.actions.includes("open_workspace"),
  );
  const resume = job?.resume ?? null;
  const resumeCount = resume ? (resume.count ?? resume.steps?.length ?? 0) : 0;
  const resumePaidCalls = resume?.paid_calls_expected ?? 0;

  const tailorStep = job?.steps.find((s) => s.id === "tailor");
  // The working résumé is there once the tailor step saved a version, whatever the job is doing now
  // and whether or not the step is waiting for the student's review.
  const producedVersion = tailorStep?.produced?.version_id;
  const workingResume =
    job?.links.resume_version ??
    (typeof producedVersion === "string" && producedVersion
      ? {
          version_id: producedVersion,
          label: typeof tailorStep?.produced?.label === "string" ? tailorStep.produced.label : undefined,
        }
      : null);
  const workingResumePending =
    !workingResume &&
    job?.status === "running" &&
    (tailorStep?.status === "pending" || tailorStep?.status === "running");
  const hasTailorSuggestion = job?.suggestions?.some((s) => s.step === "tailor") ?? false;
  const documentSuggestion = job?.suggestions?.find((s) => s.step === "documents") ?? null;
  const wordingReviews = Array.isArray(tailorStep?.produced?.wording_reviews)
    ? (tailorStep.produced.wording_reviews as string[])
    : [];
  const answersStep = job?.steps.find((s) => s.id === "answers");
  const packageStep = job?.steps.find((s) => s.id === "package");
  const showResults = Boolean(
    job &&
      (job.status === "ready_for_review" ||
        workingResume ||
        job.links.resume_pdf ||
        job.links.document ||
        job.links.answers > 0 ||
        job.links.package_hash ||
        answersStep?.status === "done" ||
        packageStep?.status === "done"),
  );
  const stoppedSteps = job ? stoppedStepTitles(job) : [];

  return (
    <Card
      title="Application preparation"
      actions={
        job ? (
          <div className="row">
            <Badge tone={JOB_TONE[job.status]}>{preparationLabel(job.status)}</Badge>
            {job.status === "running" && (
              <Button
                size="small"
                disabled={busy || job.cancel_requested}
                onClick={() => void runAction(() => api.cancelPreparation(id, job.job_id))}
              >
                {job.cancel_requested ? "Cancelling…" : "Cancel"}
              </Button>
            )}
          </div>
        ) : undefined
      }
    >
      <ErrorNote error={error} onClose={() => setError(null)} />
      <ErrorNote error={pollError} onClose={() => setPollError(null)} />

      {staleNotice && (
        <div className="prep-notice" role="status">
          {staleNotice}
        </div>
      )}

      {showNoAiNotice && (
        <div className="prep-notice" role="status">
          <div className="row" style={{ flexWrap: "wrap" }}>
            <span className="grow">No AI agent connected. Automatic drafts are paused.</span>
            {!noAiNoticeLinksDuplicated && (
              <>
                <Link className="btn btn-small btn-primary" to="/assistant">
                  Connect AI
                </Link>
                <Link className="btn btn-small" to="/workspace">
                  Open Workspace
                </Link>
              </>
            )}
            <Button size="small" variant="ghost" onClick={() => dismissNoAiNotice(id)}>
              Dismiss
            </Button>
          </div>
        </div>
      )}

      {prepView && !job && (
        <div className="row" style={{ flexWrap: "wrap" }}>
          <p className="small muted grow" style={{ margin: 0 }}>
            {!prepView.ai_connected
              ? "You can still run local preparation steps (posting and form scan) now, or connect AI first."
              : !prepView.auto_prepare
                ? "Automatic preparation is turned off in Workspace settings."
                : "Prepare a tailored résumé, cover letter draft, and form answers for review."}
          </p>
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => void runAction(() => api.startPreparation(id))}
          >
            Prepare application
          </Button>
        </div>
      )}

      {!prepView && application.preparation && (
        <p className="small muted" style={{ margin: 0 }}>
          {preparationLabel(application.preparation.status)} · {application.preparation.progress.done}/
          {application.preparation.progress.total} steps
        </p>
      )}

      {job && (
        <>
          <div className="row" style={{ marginBottom: 10 }}>
            <Meter
              value={job.progress.total > 0 ? job.progress.done / job.progress.total : 0}
              label={`${job.progress.done}/${job.progress.total} steps`}
            />
            {job.ai && (
              <span className="small muted">
                {job.ai.source === "chatgpt" ? "ChatGPT" : "API key"} · {job.ai.model}
              </span>
            )}
          </div>

          {workingResume && (
            <div style={{ marginBottom: 10 }}>
              <Link className="btn btn-small btn-primary" to={`/resumes/${workingResume.version_id}`}>
                Open working résumé in Studio
              </Link>
            </div>
          )}
          {workingResumePending && <p className="small muted">Working résumé is being prepared…</p>}

          <ul className="prep-steps">
            {job.steps.map((step) => {
              const stepFailure = normalizeFailure(step.failure as unknown);
              return (
              <li key={step.id} className="prep-step">
                <div className="row">
                  <span className="grow">
                    <strong>{step.title}</strong>
                  </span>
                  {step.needs_review && <Badge tone="warning">Needs review</Badge>}
                  <Badge tone={STEP_TONE[step.status]}>{words(step.status)}</Badge>
                </div>
                {step.message && <div className="small muted">{step.message}</div>}
                {stepFailure && stepFailure.message !== step.message && (
                  <div className="small muted">{stepFailure.message}</div>
                )}
                {step.status === "stale" && (
                  <div className="small muted">Needs updating after your edit.</div>
                )}
                {step.id === "tailor" && hasTailorSuggestion && (
                  <div className="small muted">
                    You changed the résumé while preparation ran, so your version was kept. An AI version is
                    saved.{" "}
                    <Link to={sectionHref(id, "tailoring")}>Review your résumé tailoring</Link>
                  </div>
                )}
                {step.id === "documents" && documentSuggestion && (
                  <div className="small muted">
                    You were editing the document while preparation ran, so your draft was kept. An AI draft is
                    saved.{" "}
                    <Button
                      size="small"
                      variant="ghost"
                      aria-expanded={documentDraftOpen}
                      onClick={() => setDocumentDraftOpen((prev) => !prev)}
                    >
                      Show AI draft
                    </Button>
                    {documentDraftOpen && (
                      <div className="disclosure-panel">
                        {documentSuggestion.title && (
                          <div>
                            <strong>{documentSuggestion.title}</strong>
                          </div>
                        )}
                        {documentSuggestion.text && (
                          <div style={{ whiteSpace: "pre-wrap" }}>{documentSuggestion.text}</div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </li>
              );
            })}
          </ul>

          {(job.status === "paused" ||
            job.status === "failed" ||
            job.status === "interrupted" ||
            job.status === "cancelled" ||
            (activeFailure && job.status !== "running")) && (
            <div className="prep-issue" role="status">
              <p style={{ margin: "0 0 6px" }}>
                <strong>
                  {job.status === "paused" && activeFailure
                    ? `Paused (${PAUSE_REASON_LABEL[activeFailure.reason] ?? words(activeFailure.reason)})`
                    : job.status === "paused"
                      ? "Paused"
                      : job.status === "interrupted"
                        ? preparationLabel(job.status)
                        : job.status === "cancelled"
                          ? preparationLabel(job.status)
                          : job.status === "failed"
                            ? preparationLabel(job.status)
                            : "Preparation needs attention"}
                </strong>
                {": "}
                {activeFailure?.message ||
                  (job.status === "paused"
                    ? "Preparation paused."
                    : job.status === "interrupted"
                      ? "Stopped when Student Workspace closed."
                      : job.status === "cancelled"
                        ? "Stopped before finishing remaining steps."
                        : "A step failed.")}
              </p>
              {stoppedSteps.length > 0 && job.status !== "ready_for_review" && (
                <p className="small muted" style={{ margin: "0 0 8px" }}>
                  Stopped steps: {stoppedSteps.join(", ")}
                </p>
              )}
              <div className="row" style={{ flexWrap: "wrap" }}>
                <FailureActions
                  failure={
                    activeFailure ?? { reason: "workspace_error", message: "", actions: ["retry"], retry_after: null }
                  }
                  onRetry={() => void runAction(() => api.retryPreparation(id, { job_id: job.job_id }))}
                  retryDisabled={busy}
                  retryRemaining={retryRemaining}
                  countdownKey={countdownKey}
                  fillMyselfHref={sectionHref(id, "prepare")}
                  editSourceHref={`/applications/${id}`}
                />
                {job.status === "cancelled" && (
                  <Button
                    size="small"
                    disabled={busy}
                    onClick={() => void runAction(() => api.startPreparation(id))}
                  >
                    Start over
                  </Button>
                )}
              </div>
            </div>
          )}

          {resume?.available && (
            <div className="prep-notice" role="status">
              <div className="row" style={{ flexWrap: "wrap" }}>
                <Button
                  size="small"
                  variant="primary"
                  disabled={busy || retryRemaining > 0}
                  onClick={() => void runAction(() => api.retryPreparation(id, { job_id: job.job_id }))}
                >
                  {`Resume unfinished work (${resumeCount} ${resumeCount === 1 ? "step" : "steps"})`}
                </Button>
                <span className="small muted">
                  {resumePaidCalls > 0
                    ? `Uses AI for ${resumePaidCalls} ${resumePaidCalls === 1 ? "step" : "steps"}`
                    : "No AI needed"}
                </span>
              </div>
            </div>
          )}

          {(job.status === "waiting_for_student" || unresolved.length > 0) && (
            <section className="prep-blockers" aria-label="Questions needing your input">
              <h3 style={{ marginBottom: 8 }}>Needs your input</h3>
              {unresolved.map((blocker) => (
                <div key={blocker.id} className="prep-blocker">
                  {blocker.kind === "question" ? (
                    <>
                      <Field label={blocker.label} hint={blocker.message}>
                        {(blocker.options?.length ?? 0) > 0 ? (
                          <select
                            value={answersDraft[blocker.id] ?? ""}
                            disabled={busy}
                            onChange={(e) => updateAnswerDraft(blocker.id, e.target.value)}
                          >
                            <option value="">Choose…</option>
                            {(blocker.options ?? []).map((option, index) => (
                              <option key={`${option.label}-${index}`} value={option.label}>
                                {option.label}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            type="text"
                            value={answersDraft[blocker.id] ?? ""}
                            disabled={busy}
                            onChange={(e) => updateAnswerDraft(blocker.id, e.target.value)}
                          />
                        )}
                      </Field>
                      <ErrorNote
                        error={answerErrors[blocker.id] ?? null}
                        onClose={() => clearAnswerError(blocker.id)}
                      />
                      <div className="row">
                        <Button
                          variant="primary"
                          disabled={busy || !(answersDraft[blocker.id] ?? "").trim()}
                          onClick={() => {
                            clearAnswerError(blocker.id);
                            const selected = answersDraft[blocker.id] ?? "";
                            const value = (blocker.options?.length ?? 0) > 0 ? selected : selected.trim();
                            void runAction(
                              () => api.answerPreparation(id, { blocker_id: blocker.id, value, job_id: job.job_id }),
                              () => clearAnswerDraft(blocker.id),
                              {
                                onError: (message) =>
                                  setAnswerErrors((prev) => ({ ...prev, [blocker.id]: message })),
                              },
                            );
                          }}
                        >
                          Submit answer
                        </Button>
                        <Button
                          disabled={busy}
                          onClick={() => {
                            clearAnswerError(blocker.id);
                            void runAction(
                              () => api.answerPreparation(id, { blocker_id: blocker.id, do_myself: true, job_id: job.job_id }),
                              () => clearAnswerDraft(blocker.id),
                              {
                                onError: (message) =>
                                  setAnswerErrors((prev) => ({ ...prev, [blocker.id]: message })),
                              },
                            );
                          }}
                        >
                          Do this myself
                        </Button>
                      </div>
                    </>
                  ) : (
                    <>
                      <p style={{ margin: "0 0 4px" }}>
                        <strong>{blocker.label}</strong>
                      </p>
                      <p className="small muted" style={{ margin: "0 0 8px" }}>
                        {blocker.message}
                      </p>
                      <div className="row" style={{ flexWrap: "wrap" }}>
                        {pinnedVersions.length > 0 ? (
                          <>
                            <select
                              aria-label="Choose starting résumé"
                              value={blockerResumeId}
                              style={{ width: "auto" }}
                              disabled={busy}
                              onChange={(e) => setBlockerResumeId(e.target.value)}
                            >
                              {pinnedVersions.map((v) => (
                                <option key={v.id} value={v.id}>
                                  {v.label}
                                </option>
                              ))}
                            </select>
                            <Button
                              variant="primary"
                              disabled={busy || !blockerResumeId}
                              onClick={() =>
                                void runAction(() => api.choosePreparationResume(id, blockerResumeId, job.job_id))
                              }
                            >
                              Use this résumé
                            </Button>
                            <Link className="btn btn-secondary" to={resumePickerHref(id, job.job_id)}>
                              Choose from all résumés
                            </Link>
                          </>
                        ) : (
                          <Link className="btn btn-primary" to={resumePickerHref(id, job.job_id)}>
                            Choose a résumé
                          </Link>
                        )}
                        <Button
                          disabled={busy}
                          onClick={() =>
                            void runAction(() =>
                              api.answerPreparation(id, { blocker_id: blocker.id, do_myself: true, job_id: job.job_id }),
                            )
                          }
                        >
                          Do this myself
                        </Button>
                      </div>
                    </>
                  )}
                </div>
              ))}
            </section>
          )}

          {showResults && (
            <section className="prep-results" aria-label="Prepared materials">
              <h3 style={{ marginBottom: 6 }}>Prepared materials</h3>
              {job.status === "ready_for_review" && (
                <p className="small muted" style={{ margin: "0 0 8px" }}>
                  Ready for your review. Nothing has been confirmed or sent.
                </p>
              )}
              <ul className="small prep-links">
                {workingResume && (job.status !== "running" || wordingReviews.length > 0) && (
                  <li>
                    {job.status !== "running" && (
                      <>
                        Working résumé version:{" "}
                        <strong>{workingResume.label ?? workingResume.version_id}</strong>
                      </>
                    )}
                    {wordingReviews.map((url, idx) => (
                      <span key={url}>
                        {(job.status !== "running" || idx > 0) && " · "}
                        <Link to={inlineWordingHref(id, url)}>
                          Review wording{wordingReviews.length > 1 ? ` ${idx + 1}` : ""}
                        </Link>
                      </span>
                    ))}
                  </li>
                )}
                {job.links.resume_pdf && (
                  <li>
                    Attached PDF:{" "}
                    <Link to={`/applications/${id}/review?document=${encodeURIComponent(job.links.resume_pdf)}`}>
                      {basename(job.links.resume_pdf)}
                    </Link>
                  </li>
                )}
                {job.links.document && (
                  <li>
                    Drafted document: <strong>{job.links.document.title ?? "Cover letter"}</strong> ·{" "}
                    <Link to={sectionHref(id, "documents")}>Open document draft</Link>
                  </li>
                )}
                {(job.links.answers > 0 || job.links.package_hash || answersStep?.status === "done") && (
                  <li>
                    Form package: {job.links.answers} answer{job.links.answers === 1 ? "" : "s"} ·{" "}
                    <Link to={sectionHref(id, "answers")}>Review answers</Link>
                  </li>
                )}
                {job.links.unscanned && (
                  <li className="muted">
                    Form was not scanned automatically.{" "}
                    <Link to={sectionHref(id, "form")}>Scan the form</Link>
                  </li>
                )}
              </ul>
              {!!job.suggestions?.length && (
                <p className="small muted" style={{ margin: "6px 0" }}>
                  Your own draft was kept; an AI draft suggestion was saved on this preparation job.
                </p>
              )}
              {job.status !== "running" && (
                <div style={{ marginTop: 8 }}>
                  <Button
                    size="small"
                    disabled={busy}
                    onClick={() => setResumePickerOpen((prev) => !prev)}
                  >
                    Use a different starting résumé
                  </Button>
                  {resumePickerOpen && (
                    <div className="disclosure-panel" style={{ marginTop: 8 }}>
                      {pinnedVersions.length > 0 ? (
                        <div className="row" style={{ flexWrap: "wrap" }}>
                          <Field label="Pinned starting résumé">
                            <select
                              aria-label="Starting résumé"
                              value={selectedVersionId}
                              onChange={(e) => setSelectedVersionId(e.target.value)}
                            >
                              {pinnedVersions.map((v) => (
                                <option key={v.id} value={v.id}>
                                  {v.label}
                                </option>
                              ))}
                            </select>
                          </Field>
                          <Button
                            variant="primary"
                            disabled={busy || !selectedVersionId}
                            onClick={() =>
                              void runAction(
                                () => api.choosePreparationResume(id, selectedVersionId, job.job_id),
                                () => setResumePickerOpen(false),
                              )
                            }
                          >
                            Tailor from this résumé
                          </Button>
                          <Link className="btn btn-secondary" to={resumePickerHref(id, job.job_id)}>
                            Choose from all résumés
                          </Link>
                        </div>
                      ) : (
                        <p className="small muted" style={{ margin: 0 }}>
                          No résumé is pinned as a starting point yet.{" "}
                          <Link className="btn btn-primary" to={resumePickerHref(id, job.job_id)}>
                            Choose a résumé
                          </Link>
                        </p>
                      )}
                    </div>
                  )}
                </div>
              )}
            </section>
          )}
        </>
      )}
    </Card>
  );
}
