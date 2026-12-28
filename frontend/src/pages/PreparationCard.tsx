import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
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
import { saveFile } from "../download";
import { nextRequestSeq } from "../draftStore";
import { resumePickerHref, sectionHref } from "../inlineLinks";
import { Badge, Button, Card, ErrorNote, Field, Meter, preparationLabel, sentence, today, versionLabel, words } from "../kit";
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
  /** What the student needs to do it themselves, shown in place of the link. */
  byHand?: ReactNode;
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
  byHand,
  editSourceHref = "/settings",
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
              variant={byHand && normalized.actions.includes("fill_myself") ? "secondary" : "primary"}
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
              Connect AI
            </Link>
          );
        }
        if (action === "open_workspace") {
          // Connecting AI happens on the Assistant page; a second link to Settings adds nothing.
          if (normalized.actions.includes("reconnect")) return null;
          return (
            <Link key={action} className="btn btn-small" to="/settings">
              Open Settings
            </Link>
          );
        }
        if (action === "fill_myself") {
          return byHand ? <Fragment key={action}>{byHand}</Fragment> : (
            <Link key={action} className="btn btn-small" to={fillMyselfHref}>
              Do it myself
            </Link>
          );
        }
        if (action === "edit_source") {
          return (
            <Link key={action} className="btn btn-small" to={editSourceHref}>
              Change the link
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

const REDO: Record<string, string> = {
  form_scan: "Read the form again",
  tailor: "Tailor the résumé again",
  documents: "Draft the letter again",
  answers: "Draft the answers again",
};

export default function PreparationCard({
  application,
  resumes,
  onRefreshApplication,
  onJobChange,
  packageRevision = 0,
  answersBelow = false,
  confirmed = false,
}: {
  application: FullApplication;
  resumes: ResumeSummary[];
  onRefreshApplication: () => void;
  /** Called with each preparation job the card shows, so the sections below follow it. */
  onJobChange?: (job: PreparationJob | null) => void;
  /** Goes up when the package was changed below: an answer saved there settles a question here. */
  packageRevision?: number;
  /** The form's questions are shown below, so they are counted here and answered there. */
  answersBelow?: boolean;
  /** The student confirmed what is prepared: the form is next. */
  confirmed?: boolean;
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
            .map((v) => ({ id: v.id, label: `${r.name} · ${versionLabel(v.name)}` })),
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
  const below = answersBelow ? unresolved.filter((row) => row.kind === "question" && row.field_id) : [];
  const here = unresolved.filter((row) => !below.includes(row));
  const pausedFailure = job ? normalizeFailure(job.paused as unknown) : null;
  const errorFailure = job ? normalizeFailure(job.error as unknown) : null;
  // Everything else is ready: only the posting's text is missing, so nothing needs retrying or sending by hand.
  const postingMissing = !!job && ["ready_for_review", "waiting_for_student"].includes(job.status)
    && (job.error as { step?: string } | null)?.step === "posting";
  const activeFailure = job?.status === "paused" ? pausedFailure : postingMissing ? null : errorFailure;
  const showNoAiNotice = Boolean(
    prepView &&
      !prepView.ai_connected &&
      !noAiDismissed &&
      (!job ||
        (job.status === "paused" &&
          (pausedFailure?.reason === "no_provider" || pausedFailure?.reason === "disconnected"))),
  );
  // When the paused failure already says this and offers the links, the notice above isn't needed.
  const noAiNoticeLinksDuplicated = Boolean(
    job?.status === "paused" &&
      activeFailure?.actions.includes("reconnect") &&
      activeFailure?.actions.includes("open_workspace"),
  );
  const resume = job?.resume ?? null;
  // A paused job without its own Retry (AI disconnected) still needs a way to go on.
  const canRetry = Boolean(activeFailure?.actions.some((action) => action === "retry" || action === "continue"));
  const stopped = !!job && (["paused", "failed", "interrupted", "cancelled"].includes(job.status)
    || (!!activeFailure && job.status !== "running"));
  // The badge already says it's paused; this is the one button that goes on with what is left.
  // After an edit to the answers alone nothing is left to do: "Check and send" names what is missing.
  const onlyCheck = job?.status === "ready_for_review" && resume?.steps.every((step) => step === "package");
  // Finished steps that no longer match what they were made from, by what pressing the button does.
  const outdated = (job?.steps ?? []).filter((step) => step.status === "stale" && REDO[step.id]);
  // Without the posting there's nothing new to work from; the note above says to add it.
  const onlyPosting = postingMissing && !application.posting && !outdated.length;
  const goOn = job && resume?.available && !canRetry && !onlyCheck && !onlyPosting ? (
    <div className="row">
      <Button size="small" disabled={busy || retryRemaining > 0}
        onClick={() => void runAction(() => api.retryPreparation(id, { job_id: job.job_id }))}>
        {outdated.length === 1 ? REDO[outdated[0].id]
          : outdated.length || job.status === "ready_for_review" || job.missing_files?.length ? "Update after changes"
          : "Continue preparing"}
      </Button>
      {outdated.length > 0 && <span className="small muted">The posting, résumé or your details changed since.</span>}
    </div>
  ) : null;

  const hasTailorSuggestion = job?.suggestions?.some((s) => s.step === "tailor") ?? false;
  const documentSuggestion = job?.suggestions?.find((s) => s.step === "documents") ?? null;

  return (
    <Card
      title={job ? "Preparation" : "Prepare this application"}
      actions={
        job ? (
          <div className="row">
            <Badge tone={JOB_TONE[job.status]}>{confirmed && job.status === "ready_for_review" ? "Confirmed" : preparationLabel(job.status)}</Badge>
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

      {showNoAiNotice && !noAiNoticeLinksDuplicated && (
        <div className="prep-notice" role="status">
          <div className="row" style={{ flexWrap: "wrap" }}>
            <span className="grow">Connect AI to tailor your résumé and draft the answers.</span>
            <Link className="btn btn-small btn-primary" to="/assistant">
              Connect AI
            </Link>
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
              ? "Without AI, this reads the posting and the form."
              : !prepView.auto_prepare
                ? "Automatic preparation is off in Settings. You can still start it here."
                : "AI reads the posting and form, tailors your résumé and drafts the answers. You review everything before it is sent."}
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
          {job.status === "running" && (
            <div className="row" style={{ marginBottom: 10 }}>
              <Meter
                value={job.progress.total > 0 ? job.progress.done / job.progress.total : 0}
                label={`${job.progress.done}/${job.progress.total} steps`}
              />
              <span className="small muted" role="status">
                {(() => {
                  const step = job.steps.find((one) => one.status === "running");
                  return step ? `${step.title}${step.message ? `: ${step.message}` : ""}…` : "Starting…";
                })()}
              </span>
            </div>
          )}
          {job.status === "running" && pausedFailure && (
            <p style={{ margin: "0 0 8px" }}>
              {pausedFailure.message}
              {pausedFailure.actions.includes("continue") && " Continue appears here once the other steps finish."}
            </p>
          )}
          {job.status === "ready_for_review" && (
            <p style={{ margin: "0 0 8px" }}>{confirmed ? "Fill in the form below, then submit it." : "Check the résumé, answers and files below, then confirm."}</p>
          )}
          {postingMissing && !confirmed && !application.posting && (
            <p className="small" style={{ margin: "0 0 8px" }}>
              The link's posting text couldn't be read. <Link to={sectionHref(id, "posting")}>Add it</Link> to
              tailor the résumé to it.
            </p>
          )}
          {below.length > 0 && (
            <p style={{ margin: "0 0 8px" }}>
              <Link to={sectionHref(id, "answers")}>
                {below.length === 1 ? "1 question needs" : `${below.length} questions need`} your answer
              </Link>
            </p>
          )}
          {!!job.missing_files?.length && (
            <p style={{ margin: "0 0 8px" }}>
              <Link to={sectionHref(id, "attachments")}>Attach a file</Link> for: {job.missing_files.join(", ")}
            </p>
          )}
          <details className="prep-log">
            <summary className="small muted">
              {job.status === "running" ? "All steps" : "What was done"}
            </summary>
            {job.ai && <p className="small muted">Model: {job.ai.model}</p>}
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
                  <Badge tone={STEP_TONE[step.status]}>{step.status === "stale" ? "Before your edit" : sentence(words(step.status))}</Badge>
                </div>
                {step.message && <div className="small muted">{step.message}</div>}
                {stepFailure && stepFailure.message !== step.message && (
                  <div className="small muted">{stepFailure.message}</div>
                )}
                {step.id === "tailor" && hasTailorSuggestion && (
                  <div className="small muted">
                    You changed the résumé while preparation ran, so your version was kept. An AI version is
                    saved.{" "}
                    <Link to={sectionHref(id, "tailoring")}>See it</Link>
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
              {job.status !== "running" && (
                <div style={{ marginTop: 8 }}>
                  <Button
                    size="small"
                    disabled={busy}
                    onClick={() => setResumePickerOpen((prev) => !prev)}
                  >
                    Start from a different résumé
                  </Button>
                  {resumePickerOpen && (
                    <div className="disclosure-panel" style={{ marginTop: 8 }}>
                      {pinnedVersions.length > 0 ? (
                        <div className="row" style={{ flexWrap: "wrap" }}>
                          <Field label="Starting résumé">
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
                          No starting résumé yet.{" "}
                          <Link className="btn btn-primary" to={resumePickerHref(id, job.job_id)}>
                            Choose a résumé
                          </Link>
                        </p>
                      )}
                    </div>
                  )}
                </div>
              )}
          </details>

          {stopped && (
            <div className="prep-issue" role="status">
              <p style={{ margin: "0 0 6px" }}>
                {activeFailure?.message ||
                  (job.status === "paused"
                    ? "Preparation paused."
                    : job.status === "interrupted"
                      ? "Stopped when Student Workspace closed."
                      : job.status === "cancelled"
                        ? "Stopped before finishing remaining steps."
                        : "A step failed.")}
              </p>
              <div className="row" style={{ flexWrap: "wrap" }}>
                <FailureActions
                  failure={
                    activeFailure ?? { reason: "workspace_error", message: "", actions: ["retry"], retry_after: null }
                  }
                  onRetry={() => void runAction(() => api.retryPreparation(id, { job_id: job.job_id }))}
                  retryDisabled={busy}
                  retryRemaining={retryRemaining}
                  countdownKey={countdownKey}
                  byHand={application.link && (
                    <>
                      <a className="btn btn-small" href={application.link} target="_blank" rel="noopener noreferrer">Open the site</a>
                      {application.resume && !application.resume.deleted && (
                        <Button size="small" onClick={() => {
                          const name = `Resume - ${application.opportunity?.organization || application.title}.pdf`;
                          saveFile(api.downloadUrl(application.resume!.version_id, "pdf"), name).catch((e: Error) => setError(e.message));
                        }}>Download résumé</Button>
                      )}
                      <Button size="small" disabled={busy} onClick={() => {
                        api.setStatus(id, { status: "submitted", on: today() }).then(onRefreshApplication, (e: Error) => setError(e.message));
                      }}>I sent it</Button>
                    </>
                  )}
                  fillMyselfHref={sectionHref(id, "prepare")}
                  editSourceHref={`/applications/${id}#details`}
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
                {goOn}
              </div>
            </div>
          )}

          {!stopped && goOn}

          {here.length > 0 && (
            <section className="prep-blockers" aria-label="Questions needing your input">
              {here.map((blocker) => (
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

        </>
      )}
    </Card>
  );
}
