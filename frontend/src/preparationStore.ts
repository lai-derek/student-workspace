// In-memory store for application preparation summaries and dismissed no-AI notices.
// Never persists to browser storage so workspaces never mix.
import { useSyncExternalStore } from "react";
import type { Application, PreparationJob, PreparationSummary } from "./api";

export interface TrackedPreparation {
  application_id: string;
  title: string;
  summary: PreparationSummary;
}

const summaries = new Map<string, TrackedPreparation>();
const dismissedNoAi = new Set<string>();
const listeners = new Set<() => void>();
let snapshot: TrackedPreparation[] = [];

function rebuildSnapshot(): void {
  snapshot = Array.from(summaries.values());
}

function emit(): void {
  rebuildSnapshot();
  for (const listener of listeners) listener();
}

function toSummary(job: PreparationJob | PreparationSummary): PreparationSummary {
  if ("steps" in job) {
    return {
      job_id: job.job_id,
      status: job.status,
      progress: job.progress,
      questions: job.questions.length,
      updated_at: job.updated_at,
    };
  }
  return job;
}

export function setPreparationRecord(
  applicationId: string,
  title: string | undefined,
  jobOrSummary: PreparationJob | PreparationSummary | null | undefined,
): void {
  if (!jobOrSummary) {
    if (summaries.delete(applicationId)) emit();
    return;
  }
  const summary = toSummary(jobOrSummary);
  const existing = summaries.get(applicationId);
  const nextTitle = title ?? existing?.title ?? applicationId;
  if (
    existing &&
    existing.title === nextTitle &&
    existing.summary.job_id === summary.job_id &&
    existing.summary.status === summary.status &&
    existing.summary.progress.done === summary.progress.done &&
    existing.summary.progress.total === summary.progress.total &&
    existing.summary.questions === summary.questions &&
    existing.summary.updated_at === summary.updated_at
  ) {
    return;
  }
  summaries.set(applicationId, { application_id: applicationId, title: nextTitle, summary });
  emit();
}

export function syncPreparationsFromList(applications: Application[]): void {
  const next = new Map<string, TrackedPreparation>();
  for (const item of applications) {
    if (item.open && item.preparation) {
      next.set(item.application_id, {
        application_id: item.application_id,
        title: item.title,
        summary: item.preparation,
      });
    }
  }
  let changed = next.size !== summaries.size;
  if (!changed) {
    for (const [id, entry] of next) {
      const prev = summaries.get(id);
      if (
        !prev ||
        prev.title !== entry.title ||
        prev.summary.job_id !== entry.summary.job_id ||
        prev.summary.status !== entry.summary.status ||
        prev.summary.progress.done !== entry.summary.progress.done ||
        prev.summary.progress.total !== entry.summary.progress.total ||
        prev.summary.questions !== entry.summary.questions ||
        prev.summary.updated_at !== entry.summary.updated_at
      ) {
        changed = true;
        break;
      }
    }
  }
  if (!changed) return;
  summaries.clear();
  for (const [id, entry] of next) summaries.set(id, entry);
  emit();
}

export function isNoAiNoticeDismissed(applicationId: string): boolean {
  return dismissedNoAi.has(applicationId);
}

export function dismissNoAiNotice(applicationId: string): void {
  if (dismissedNoAi.has(applicationId)) return;
  dismissedNoAi.add(applicationId);
  emit();
}

export function useTrackedPreparations(): TrackedPreparation[] {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => snapshot,
    () => snapshot,
  );
}

export function usePreparationSummary(applicationId: string): PreparationSummary | null {
  const list = useTrackedPreparations();
  return list.find((item) => item.application_id === applicationId)?.summary ?? null;
}

export function resetPreparationStore(): void {
  const hadData = summaries.size > 0 || dismissedNoAi.size > 0;
  summaries.clear();
  dismissedNoAi.clear();
  if (hadData) emit();
}
