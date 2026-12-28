import { resetPreparationStore } from "./preparationStore";
import { setUnsaved } from "./unsaved";

// In-memory, application-scoped draft store for the current SPA session.
// Never writes to localStorage/sessionStorage so workspaces cannot mix and
// sensitive/attestation/forbidden inputs are never persisted to browser storage.

export interface AppPageDraft {
  nextActionText?: string;
  nextActionDate?: string;
  postingText?: string;
  postingEditing?: boolean;
  requestKind?: string;
  requestText?: string;
  requestReferences?: string;
  manageTitle?: string;
  manageLink?: string;
  manageOpportunity?: string;
  statusNote?: string;
  saveError?: string | null;
}

export interface DraftEditMeta {
  identity?: string;
  label?: string;
  kind?: string;
  action?: string;
  descriptor?: string;
  max_length?: number | null;
  max_words?: number | null;
  multiple?: boolean;
  baseValue?: string;
}

export interface DraftingDraft {
  edits: Record<string, string>;
  editMeta?: Record<string, DraftEditMeta>;
  unmatched?: { label: string; value: string }[];
  files?: string[];
  fileFields?: Record<string, string>;
  resumeMark?: string;
  saveError?: string | null;
  staleSave?: boolean;
}

let seqCounter = 0;
const appDrafts = new Map<string, AppPageDraft>();
const appViewSeq = new Map<string, number>();
const draftingDrafts = new Map<string, DraftingDraft>();
const draftingViewSeq = new Map<string, number>();

export function nextRequestSeq(): number {
  seqCounter += 1;
  return seqCounter;
}

export function getLatestAppSeq(applicationId: string): number {
  return appViewSeq.get(applicationId) ?? 0;
}

export function setLatestAppSeq(applicationId: string, seq: number): void {
  if (seq > (appViewSeq.get(applicationId) ?? 0)) {
    appViewSeq.set(applicationId, seq);
  }
}

export function getAppDraft(applicationId: string): AppPageDraft {
  return appDrafts.get(applicationId) ?? {};
}

export function updateAppDraft(applicationId: string, patch: Partial<AppPageDraft>): void {
  const current = appDrafts.get(applicationId) ?? {};
  const next: AppPageDraft = { ...current, ...patch };
  for (const key of Object.keys(next) as (keyof AppPageDraft)[]) {
    if (next[key] === undefined) delete next[key];
  }
  if (Object.keys(next).length === 0) {
    appDrafts.delete(applicationId);
  } else {
    appDrafts.set(applicationId, next);
  }
  const typed = [
    next.nextActionText, next.nextActionDate, next.postingText, next.requestText, next.requestReferences,
    next.manageTitle, next.manageLink, next.statusNote,
  ];
  setUnsaved(`application/${applicationId}`, "an application", typed.some((text) => text?.trim()));
}

export function getLatestDraftingSeq(applicationId: string): number {
  return draftingViewSeq.get(applicationId) ?? 0;
}

export function setLatestDraftingSeq(applicationId: string, seq: number): void {
  if (seq > (draftingViewSeq.get(applicationId) ?? 0)) {
    draftingViewSeq.set(applicationId, seq);
  }
}

export function getDraftingDraft(applicationId: string): DraftingDraft {
  return draftingDrafts.get(applicationId) ?? { edits: {} };
}

export function updateDraftingDraft(
  applicationId: string,
  updater: (current: DraftingDraft) => DraftingDraft,
): DraftingDraft {
  const current = getDraftingDraft(applicationId);
  const clonedMeta = current.editMeta
    ? Object.fromEntries(Object.entries(current.editMeta).map(([key, meta]) => [key, { ...meta }]))
    : undefined;
  const next = updater({
    edits: { ...current.edits },
    ...(clonedMeta !== undefined ? { editMeta: clonedMeta } : {}),
    ...(current.unmatched !== undefined ? { unmatched: [...current.unmatched] } : {}),
    ...(current.files !== undefined ? { files: [...current.files] } : {}),
    ...(current.fileFields !== undefined ? { fileFields: { ...current.fileFields } } : {}),
    ...(current.resumeMark !== undefined ? { resumeMark: current.resumeMark } : {}),
    ...(current.saveError !== undefined ? { saveError: current.saveError } : {}),
    ...(current.staleSave !== undefined ? { staleSave: current.staleSave } : {}),
  });
  if (next.editMeta && Object.keys(next.editMeta).length === 0) {
    delete next.editMeta;
  }
  const empty =
    Object.keys(next.edits).length === 0 &&
    next.editMeta === undefined &&
    !next.unmatched?.length &&
    next.files === undefined &&
    next.fileFields === undefined &&
    next.resumeMark === undefined &&
    !next.saveError &&
    !next.staleSave;
  if (empty) {
    draftingDrafts.delete(applicationId);
  } else {
    draftingDrafts.set(applicationId, next);
  }
  return next;
}

export function sameStringArray(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index]);
}

export function sameStringRecord(a: Record<string, string>, b: Record<string, string>): boolean {
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  return keysA.length === keysB.length && keysA.every((key) => a[key] === b[key]);
}

export function resetDraftStore(): void {
  seqCounter = 0;
  appDrafts.clear();
  appViewSeq.clear();
  draftingDrafts.clear();
  draftingViewSeq.clear();
  resetPreparationStore();
}
