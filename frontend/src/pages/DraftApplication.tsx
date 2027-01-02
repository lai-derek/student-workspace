import { Fragment, Suspense, lazy, useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import {
  api,
  ApiError,
  request,
  type DraftingAttachment as Attachment,
  type DraftingFormField as FormField,
  type DraftingRecoveryItem as RecoveryItem,
  type DraftingView as DraftView,
  type PreparationJob,
  hasConnection, type AiConnected,
} from "../api";
import {
  type DraftEditMeta,
  type DraftingDraft,
  getDraftingDraft,
  getLatestDraftingSeq,
  nextRequestSeq,
  sameStringArray,
  sameStringRecord,
  setLatestDraftingSeq,
  updateDraftingDraft,
} from "../draftStore";
import { Badge, Button, Card, ErrorNote, Field, Section, versionLabel, sentence, words } from "../kit";
import DraftDocument from "./DraftDocument";
import AnswerReview from "./AnswerReview";
import TailoredResume from "./TailoredResume";
import { useModelChoice } from "../modelChoice";
import { profileFacts } from "../profileFacts";
import { setSaveState } from "../notifications";

// Loaded only when the attached résumé is shown: pdf.js is large.
const PdfView = lazy(() => import("../PdfView"));

interface FieldConflict {
  kind: "field";
  key: string;
  priorFieldId: string;
  label: string;
  reason: string;
  localValue: string;
  latestValue: string | null;
  canKeepLocal: boolean;
  targetField?: FormField;
}
interface FilesConflict {
  kind: "files";
  reason: string;
  localFiles: string[];
  latestFiles: string[];
  localFileFields: Record<string, string>;
  latestFileFields: Record<string, string>;
  localResumeMark: string | undefined;
  latestResumeMark: string;
}
type ConflictItem = FieldConflict | FilesConflict;
interface CopySheet {
  url: string;
  hash: string;
  answers: { id: string; label: string; answer: string; attestation: boolean }[];
  files: Attachment[];
}
interface BrowserRun {
  binding?: string;
  state: string;
  message?: string;
  step?: { current: number; count: number };
  differences?: { field: string; detail: string }[];
  notes?: string[];
  draft?: DraftView;
}
const manual = "[fill this in yourself]";
const basename = (path: string) => path.slice(path.lastIndexOf("/") + 1);
// The answers the application browser reads as a checked box.
const CHECKED = new Set(["check", "true", "yes", "on", "1"]);

/** The boxes of one "select all that apply" group, in the form's order. */
function groupMembers(fields: FormField[], key: string): FormField[] {
  return fields
    .filter((field) => field.group?.key === key)
    .sort((a, b) => (a.group?.position ?? 0) - (b.group?.position ?? 0));
}

/** Whether a group's answers choose something: a checked box, or filling it in yourself. */
function groupChosen(members: FormField[], answer: (field: FormField) => string): boolean {
  return members.some((field) => {
    const value = answer(field);
    return value === manual || CHECKED.has(value.toLowerCase());
  });
}

function isAllowedDraftField(field: FormField): boolean {
  return !field.attestation && !field.private && !field.never_held && !field.agreement && !field.voluntary && !field.student_only;
}

function buildFieldMeta(field: FormField, baseValue: string): DraftEditMeta {
  return {
    ...(field.identity ? { identity: field.identity } : {}),
    label: field.label,
    kind: field.kind,
    action: field.action,
    ...(field.descriptor ? { descriptor: field.descriptor } : {}),
    max_length: field.max_length,
    ...(field.max_words !== undefined ? { max_words: field.max_words } : {}),
    multiple: field.multiple,
    baseValue,
  };
}

function findMatchingField(
  fields: FormField[],
  fieldId: string,
  meta?: DraftEditMeta,
  priorField?: FormField,
): FormField | undefined {
  const identity = meta?.identity ?? priorField?.identity;
  if (identity) {
    const matches = fields.filter((field) => field.identity === identity);
    return matches.length === 1 ? matches[0] : undefined;
  }
  return fields.find((field) => field.id === fieldId);
}

function isSemanticallyCompatible(
  matched: FormField,
  meta?: DraftEditMeta,
  priorField?: FormField,
  localVal?: string,
): boolean {
  if (!isAllowedDraftField(matched) || unavailable(matched)) return false;
  const expectedKind = priorField?.kind ?? meta?.kind;
  const expectedAction = priorField?.action ?? meta?.action;
  const expectedDescriptor = priorField?.descriptor ?? meta?.descriptor;
  const expectedMultiple = priorField?.multiple ?? meta?.multiple;
  const expectedMaxLength = priorField ? priorField.max_length : meta?.max_length;
  const expectedMaxWords = priorField ? priorField.max_words : meta?.max_words;
  const hasIdentity = !!(meta?.identity ?? priorField?.identity);
  if (!hasIdentity) {
    const expectedLabel = priorField?.label ?? meta?.label;
    if (expectedLabel !== undefined && matched.label !== expectedLabel) return false;
  }
  if (expectedKind !== undefined && matched.kind !== expectedKind) return false;
  if (expectedAction !== undefined && matched.action !== expectedAction) return false;
  if (expectedDescriptor !== undefined && matched.descriptor !== expectedDescriptor) return false;
  if (expectedMultiple !== undefined && matched.multiple !== expectedMultiple) return false;
  if (expectedMaxLength !== undefined && matched.max_length !== expectedMaxLength) return false;
  if (expectedMaxWords !== undefined && matched.max_words !== expectedMaxWords) return false;
  if (matched.options.length > 0 && localVal) {
    const allowedOptions = new Set(matched.options.filter((item) => !item.disabled).map((item) => item.value));
    const selected = matched.multiple ? localVal.split("\n").filter(Boolean) : [localVal];
    if (selected.some((item) => !allowedOptions.has(item))) return false;
  }
  return true;
}

function resolveHydratedEdits(value: DraftView, draft: DraftingDraft): {
  edits: Record<string, string>;
  editMeta: Record<string, DraftEditMeta>;
  unmatched: NonNullable<DraftingDraft["unmatched"]>;
  stale: boolean;
  changed: boolean;
} {
  const fields = value.package?.fields ?? [];
  const edits: Record<string, string> = {};
  const editMeta: Record<string, DraftEditMeta> = {};
  const unmatched = [...(draft.unmatched ?? [])];
  let stale = false;
  let changed = false;
  for (const [key, val] of Object.entries(draft.edits)) {
    const meta = draft.editMeta?.[key];
    const matched = findMatchingField(fields, key, meta);
    if (!matched || !isSemanticallyCompatible(matched, meta, undefined, val)) {
      if (meta?.label && !unmatched.some((item) => item.label === meta.label && item.value === val)) {
        unmatched.push({ label: meta.label, value: val });
      }
      changed = true;
      continue;
    }
    if (matched.id !== key) changed = true;
    edits[matched.id] = val;
    const latest = value.package?.answers?.[matched.id] ?? "";
    if (meta?.baseValue !== undefined && meta.baseValue !== latest && val !== latest) stale = true;
    editMeta[matched.id] = meta ?? buildFieldMeta(matched, latest);
  }
  // What Profile learned after the form was read fills in like typing, and saves the same way.
  for (const field of value.confirmed ? [] : fields) {
    const known = value.known_answers?.[field.id];
    if (known && !(field.id in edits)) edits[field.id] = known;
  }
  return { edits, editMeta, unmatched, stale, changed };
}

/** Where an earlier answer can go on this form, with a choice matched to the form's own options. */
function reusable(item: RecoveryItem, fields: FormField[]): { field: FormField; value: string } | undefined {
  if (!item.target_field_id || item.reason === "sensitive_changed") return undefined;
  const target = fields.find((field) => field.id === item.target_field_id);
  if (!target || !isAllowedDraftField(target) || unavailable(target)) return undefined;
  if (target.kind === "checkbox" || target.kind === "file") return undefined;
  if (!target.options.length) return { field: target, value: item.value };
  const wanted = target.multiple ? item.value.split("\n") : [item.value];
  const chosen = wanted.map((value) => {
    const word = wanted.length === 1 ? item.shown ?? value : value;
    const open = target.options.filter((option) => !option.disabled);
    return (open.find((option) => option.label === word) ?? open.find((option) => option.value === value))?.value;
  });
  return chosen.every((value) => value) ? { field: target, value: chosen.join("\n") } : undefined;
}

function serverUploadsMap(value: DraftView): Record<string, string> {
  return Object.fromEntries(
    Object.entries(value.package?.uploads ?? {}).flatMap(([id, paths]) => paths.map((path) => [path, id])),
  );
}

/**
 * Where the package goes and what it holds, folded under the Confirm button's section. The résumé
 * PDF loads only once it is opened, so a folded package costs no PDF rendering.
 */
function PackageDetails({ hash, preview, children }: { hash?: string; preview: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="package-details" data-package={hash} open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>What will be sent, and where</summary>
      {children}
      {open && preview}
    </details>
  );
}

/** A written answer: long text, or a limit that allows a paragraph (matches readiness.is_essay). */
function isEssay(field: FormField): boolean {
  if (field.options?.length || (field.kind !== "textarea" && field.kind !== "text")) return false;
  if ((field.max_words ?? 0) >= 60 || (field.max_length ?? 0) >= 500) return true;
  return field.kind === "textarea" && field.max_length == null;
}

type ProfileNoteState =
  | { kind: "saved"; key: string; value: string; undo: string }
  | { kind: "conflict"; key: string; value: string; profile: string; applicationId: string };

/** After a reusable answer is saved: "Saved to Profile" with Undo, or the conflict question. */
function ProfileNote({ note, onDone }: { note: ProfileNoteState; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  async function act(work: () => Promise<unknown>, done: string) {
    setBusy(true);
    try { await work(); setMessage(done); window.setTimeout(onDone, 2500); }
    catch (reason) { setMessage(reason instanceof Error ? reason.message : "That didn't work."); }
    finally { setBusy(false); }
  }
  if (message) return <p className="small" role="status">{message}</p>;
  return note.kind === "saved" ? (
    <p className="small" role="status">
      Saved to Profile.{" "}
      <button type="button" className="link" disabled={busy}
        onClick={() => void act(() => profileFacts.undo(note.key, note.undo), "Profile restored. This answer stays here.")}>Undo</button>
      {" · "}
      <button type="button" className="link" disabled={busy}
        onClick={() => void act(() => profileFacts.undo(note.key, note.undo), "Kept for this application only.")}>Only this application</button>
    </p>
  ) : (
    <p className="small" role="status">
      Profile has {note.profile}.{" "}
      <button type="button" className="link" disabled={busy}
        onClick={() => void act(() => profileFacts.remember({ key: note.key, value: note.value, application_id: note.applicationId, replace: true }), "Profile updated.")}>Update Profile</button>
      {" · "}
      <button type="button" className="link" disabled={busy} onClick={onDone}>Keep for this application</button>
    </p>
  );
}

let autosaveDelay = 1500;
/** Tests that drive saving by hand turn autosave off (a negative delay). */
export function setAutosaveDelayForTests(milliseconds: number) {
  autosaveDelay = milliseconds;
}

/** Which files go in which field, whatever order the fields are listed in. */
function byField(uploads: Record<string, string[]> = {}) {
  return JSON.stringify(Object.entries(uploads).sort(([a], [b]) => (a < b ? -1 : 1)));
}

/** A label that is the page's own code for a control, or a trap for robots, and no question. */
const UNNAMED = /\w_\w|\[|^\S+-\S+-\S+$|^Field \d+$|\bleave\b.*\bblank\b/i;

function unavailable(field: FormField) {
  if (field.never_held) return "Fill this in yourself";
  if (field.agreement) return "Check this yourself in the application browser";
  if (field.voluntary) return "Voluntary question";
  if (field.hidden) return "The app couldn't see this on the form. Check it there";
  if (field.offscreen) return "Not shown on the form";
  if (field.disabled) return "Locked on the form";
  if (field.kind === "file") return "Attach a file";
  return "";
}

/**
 * The application's drafted answers, attachments and confirmation, on the application page.
 * `job` is the preparation job the page shows (null when there is none); it is read, never polled
 * here. `revision`
 * changes when another part of the page changed what the package rests on (the link, the résumé).
 */
export default function DraftApplication({
  applicationId,
  job: prepJob,
  revision = "",
  submitted = false,
  past = false,
  onPackageChange,
  onApplicationChange,
}: {
  applicationId: string;
  job: PreparationJob | null;
  revision?: string;
  /** Called after the package was changed here, so the preparation card reads its questions again. */
  onPackageChange?: () => void;
  /** Whether a submission is already recorded. */
  submitted?: boolean;
  /** Marked submitted or later, so open questions no longer need the student. */
  past?: boolean;
  /** Called when a submission is recorded or a tailored résumé linked here, so the page shows it. */
  onApplicationChange?: () => void;
}) {
  const base = "/api/applications/" + encodeURIComponent(applicationId) + "/drafting";
  const [view, setView] = useState<DraftView>();
  const [pending, setPending] = useState("");
  const [error, setError] = useState<string | null>(() => getDraftingDraft(applicationId).saveError ?? null);
  const [letterDrafted, setLetterDrafted] = useState(false);
  const [writing, setWriting] = useState(false);
  const [staleSave, setStaleSave] = useState(() => !!getDraftingDraft(applicationId).staleSave);
  const [notice, setNotice] = useState("");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [files, setFiles] = useState<string[]>([]);
  const [fileFields, setFileFields] = useState<Record<string, string>>({});
  // The attachment the student marks as the résumé ("" for none); undefined keeps the saved choice.
  const [resumeMark, setResumeMark] = useState<string>();
  const [unmatchedEdits, setUnmatchedEdits] = useState<NonNullable<DraftingDraft["unmatched"]>>([]);
  const [browser, setBrowser] = useState<BrowserRun>();
  const [sheet, setSheet] = useState<CopySheet>();
  const [sent, setSent] = useState(false);
  const [conflicts, setConflicts] = useState<ConflictItem[]>([]);
  const [settings, setSettings] = useState<AiConnected>();
  const [saved, setSaved] = useState<Record<string, ProfileNoteState>>({});
  // Saved details the student chose to answer differently in this form.
  const [changing, setChanging] = useState<Set<string>>(new Set());
  // Before the first draft every box is empty and looks like the student's to fill; the AI fills most.
  // A run that goes on after an answer keeps them, and so does anything typed here.
  const [answerNow, setAnswerNow] = useState(false);
  const beingFilled = !answerNow && prepJob?.status === "running" && prepJob.run_trigger !== "answer" && !Object.keys(edits).length &&
    prepJob.steps.some((step) => step.id === "answers" && (step.status === "pending" || step.status === "running"));
  const stickyNeeds = useRef<{ app: string; ids: Set<string> }>({ app: "", ids: new Set() });
  // Questions the student answered on this page, whose edits are gone once they're saved.
  const answeredHere = useRef<Set<string>>(new Set());
  // AI actions use the one saved model choice from Assistant; the server resolves it.
  const choice = useModelChoice({ load: hasConnection(settings) });
  const model = choice.view?.effective?.model ?? "";
  function reviewHelp() {
    if (choice.loadError) return "Check AI settings in Assistant to review this answer";
    if (choice.saving) return "Saving AI settings…";
    if (model) return "";
    const problem = choice.view?.problem?.problem;
    if (problem === "no_connection" || (!choice.view && settings && !hasConnection(settings))) {
      return "Connect AI in Assistant to review this answer";
    }
    if (problem === "choose_connection") return "Choose a connection in Assistant to review this answer";
    return choice.view ? "Choose a model in Assistant to review this answer" : "Checking AI settings…";
  }
  // The server resolves the model; it refuses with the choices when none can be used.
  const aiLabel = model || "your saved model";

  const mountedRef = useRef(true);
  const activeAppIdRef = useRef(applicationId);
  activeAppIdRef.current = applicationId;
  const editsRef = useRef(edits);
  editsRef.current = edits;
  const filesRef = useRef(files);
  filesRef.current = files;
  const fileFieldsRef = useRef(fileFields);
  fileFieldsRef.current = fileFields;
  const resumeMarkRef = useRef(resumeMark);
  resumeMarkRef.current = resumeMark;
  const prepSignatureRef = useRef<string | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  function show(value: DraftView, targetId = activeAppIdRef.current) {
    if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
    hydrateFromServer(value, targetId);
    onPackageChange?.();
  }

  function hydrateFromServer(value: DraftView, targetId: string) {
    const draft = getDraftingDraft(targetId);
    const { edits: preservedEdits, editMeta: preservedMeta, unmatched, stale, changed } = resolveHydratedEdits(value, draft);
    if (changed) {
      updateDraftingDraft(targetId, (currentDraft) => ({
        ...currentDraft,
        edits: preservedEdits,
        editMeta: preservedMeta,
        unmatched,
      }));
    }
    setView(value);
    setEdits(preservedEdits);
    setUnmatchedEdits(unmatched);
    setFiles(draft.files ?? (value.package?.files.map((item) => item.path) ?? []));
    setFileFields(draft.fileFields ?? serverUploadsMap(value));
    setResumeMark(draft.resumeMark);
    setError(draft.saveError ?? null);
    setStaleSave(!!draft.staleSave || stale);
    setConflicts([]);
    setSheet(undefined);
    setSent(false);
  }

  function refreshFromPreparation(value: DraftView, targetId: string) {
    const draft = getDraftingDraft(targetId);
    const { edits: preservedEdits, editMeta: preservedMeta, unmatched, stale, changed } = resolveHydratedEdits(value, draft);
    if (changed) {
      updateDraftingDraft(targetId, (currentDraft) => ({
        ...currentDraft,
        edits: preservedEdits,
        editMeta: preservedMeta,
        unmatched,
      }));
    }
    const mergedEdits: Record<string, string> = { ...preservedEdits };
    for (const [key, val] of Object.entries(editsRef.current)) {
      if (!(key in mergedEdits)) mergedEdits[key] = val;
    }
    setView(value);
    setEdits(mergedEdits);
    setUnmatchedEdits(unmatched);
    if (draft.files === undefined) {
      setFiles(value.package?.files.map((item) => item.path) ?? []);
    }
    if (draft.fileFields === undefined) {
      setFileFields(serverUploadsMap(value));
    }
    if (stale) {
      setStaleSave(true);
      updateDraftingDraft(targetId, (currentDraft) => ({ ...currentDraft, staleSave: true }));
    }
  }

  useEffect(() => {
    const targetId = applicationId;
    const seq = nextRequestSeq();
    const initialDraft = getDraftingDraft(targetId);
    setView(undefined);
    setEdits({});
    setUnmatchedEdits([]);
    setFiles([]);
    setFileFields({});
    setResumeMark(undefined);
    setBrowser(undefined);
    setSheet(undefined);
    setSent(false);
    setNotice("");
    setPending("");
    setConflicts([]);
    setError(initialDraft.saveError ?? null);
    setStaleSave(!!initialDraft.staleSave);
    request<DraftView>("GET", base).then(
      (value) => {
        if (seq < getLatestDraftingSeq(targetId)) return;
        setLatestDraftingSeq(targetId, seq);
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          hydrateFromServer(value, targetId);
        }
      },
      (reason: Error) => {
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          setError(reason.message);
        }
      },
    );
    // The form may still be open from before the student left this page.
    request<BrowserRun>("GET", base + "/browser").then((value) => {
      if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
      if (value?.state && !["closed", "submitted"].includes(value.state)) setBrowser((current) => current ?? value);
    }, () => undefined);
    request<AiConnected>("GET", "/api/ai/settings").then(
      (value) => {
        if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
        setSettings(value);
      },
      (reason: Error) => {
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          setError(reason.message);
        }
      },
    );
  }, [base, applicationId]);

  const connected = hasConnection(settings);

  async function perform(label: string, work: (targetId: string, targetBase: string) => Promise<void>) {
    const targetId = activeAppIdRef.current;
    const targetBase = "/api/applications/" + encodeURIComponent(targetId) + "/drafting";
    setPending(label);
    setError(null);
    setNotice("");
    try { await work(targetId, targetBase); }
    catch (reason) {
      if (mountedRef.current && activeAppIdRef.current === targetId) {
        setError(reason instanceof Error ? reason.message : "The application package could not be updated.");
      }
    }
    finally {
      if (mountedRef.current && activeAppIdRef.current === targetId) {
        setPending("");
      }
    }
  }

  async function letPreparationManageResume() {
    const binding = view?.hash;
    if (!binding || view?.confirmed) return;
    await perform("Letting preparation manage the résumé…", async (targetId, targetBase) => {
      try {
        const result = await api.resetDraftingResumeChoice(targetId, binding);
        if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
        show(result, targetId);
      } catch (reason) {
        // A stale binding or a package confirmed meanwhile is refused (400; 409 kept
        // for parity with other stale checks): reload the latest view, never retry.
        const refused = reason instanceof ApiError && (reason.status === 400 || reason.status === 409);
        if (refused && mountedRef.current && activeAppIdRef.current === targetId) {
          try {
            const seq = nextRequestSeq();
            const latest = await request<DraftView>("GET", targetBase);
            if (seq >= getLatestDraftingSeq(targetId) && mountedRef.current && activeAppIdRef.current === targetId) {
              setLatestDraftingSeq(targetId, seq);
              show(latest, targetId);
            }
          } catch {
            // Keep the refusal message; perform reports it once this rethrows.
          }
        }
        throw reason;
      }
    });
  }

  function copyText(text: string, label: string) {
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(
        () => setNotice(`Copied saved text for "${label}".`),
        () => setNotice(`Select and copy the saved text for "${label}" below.`),
      );
      return;
    }
    setNotice(`Select and copy the saved text for "${label}" below.`);
  }

  function updateFieldEdit(field: FormField, text: string) {
    const targetId = activeAppIdRef.current;
    const baseAnswer = view?.package?.answers?.[field.id] ?? "";
    setEdits((prev) => ({ ...prev, [field.id]: text }));
    if (isAllowedDraftField(field)) {
      updateDraftingDraft(targetId, (draft) => ({
        ...draft,
        edits: { ...draft.edits, [field.id]: text },
        editMeta: {
          ...(draft.editMeta ?? {}),
          [field.id]: draft.editMeta?.[field.id] ?? buildFieldMeta(field, baseAnswer),
        },
      }));
    }
    setSheet(undefined);
  }

  function buildUploads(fileList: string[], fieldMap: Record<string, string>) {
    const map: Record<string, string[]> = {};
    for (const path of fileList) {
      const id = fieldMap[path];
      if (id) (map[id] ??= []).push(path);
    }
    return map;
  }

  async function savePackage(refreshFirst: boolean, refreshResume?: { path: string; versionId: string }) {
    const targetId = activeAppIdRef.current;
    const targetBase = "/api/applications/" + encodeURIComponent(targetId) + "/drafting";
    const priorView = view;
    const capturedEdits = { ...editsRef.current };
    const capturedFiles = [...filesRef.current];
    const capturedFileFields = { ...fileFieldsRef.current };
    const capturedResumeMark = resumeMarkRef.current;
    const capturedMeta = { ...(getDraftingDraft(targetId).editMeta ?? {}) };

    setPending(refreshResume ? "Attaching the current résumé PDF…" : "Saving package…");
    setSaveState("saving");
    setError(null);
    setNotice("");
    setConflicts([]);
    updateDraftingDraft(targetId, (draft) => ({ ...draft, saveError: undefined }));

    let activeView = priorView;
    let submittedEdits = capturedEdits;
    let submittedFiles = capturedFiles;
    let submittedFileFields = capturedFileFields;
    try {
      if (refreshFirst || !activeView?.hash) {
        const refreshSeq = nextRequestSeq();
        const latest = await request<DraftView>("GET", targetBase);
        if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
        if (!sameStringRecord(editsRef.current, capturedEdits) ||
            !sameStringArray(filesRef.current, capturedFiles) ||
            !sameStringRecord(fileFieldsRef.current, capturedFileFields) ||
            resumeMarkRef.current !== capturedResumeMark) {
          setNotice("Your newer edits are still here. Retry when you’re ready to save them.");
          return;
        }
        if (refreshSeq >= getLatestDraftingSeq(targetId)) {
          setLatestDraftingSeq(targetId, refreshSeq);
          activeView = latest;
          setView(latest);
        }
        if (refreshFirst && priorView && activeView) {
          const latestFields = activeView.package?.fields ?? [];
          const priorFields = priorView.package?.fields ?? [];
          const nextConflicts: ConflictItem[] = [];
          const resolvedEdits: Record<string, string> = {};
          const resolvedMeta: Record<string, DraftEditMeta> = {};

          for (const [fieldId, localVal] of Object.entries(capturedEdits)) {
            const meta = capturedMeta[fieldId];
            const priorField = priorFields.find((field) => field.id === fieldId);
            const baseVal = meta?.baseValue ?? priorView.package?.answers?.[fieldId] ?? "";
            const matched = findMatchingField(latestFields, fieldId, meta, priorField);

            if (!matched || !isSemanticallyCompatible(matched, meta, priorField, localVal)) {
              nextConflicts.push({
                kind: "field",
                key: matched?.id ?? fieldId,
                priorFieldId: fieldId,
                label: priorField?.label ?? meta?.label ?? fieldId,
                reason: matched
                  ? "This question changed since you started editing."
                  : "This question is no longer on the form.",
                localValue: localVal,
                latestValue: matched ? (activeView.package?.answers?.[matched.id] ?? "") : null,
                canKeepLocal: false,
              });
              continue;
            }

            const latestVal = activeView.package?.answers?.[matched.id] ?? "";
            if (latestVal !== baseVal && latestVal !== localVal) {
              nextConflicts.push({
                kind: "field",
                key: matched.id,
                priorFieldId: fieldId,
                label: matched.label,
                reason: "Another window changed this answer.",
                localValue: localVal,
                latestValue: latestVal,
                canKeepLocal: true,
                targetField: matched,
              });
              resolvedEdits[matched.id] = localVal;
              resolvedMeta[matched.id] = buildFieldMeta(matched, baseVal);
            } else {
              resolvedEdits[matched.id] = localVal;
              resolvedMeta[matched.id] = buildFieldMeta(matched, latestVal);
            }
          }

          const baseFiles = priorView.package?.files.map((item) => item.path) ?? [];
          const latestFiles = activeView.package?.files.map((item) => item.path) ?? [];
          const baseFileFields = serverUploadsMap(priorView);
          const latestFileFields = serverUploadsMap(activeView);
          const baseResumeMark = priorView.package?.resume?.path ?? "";
          const latestResumeMark = activeView.package?.resume?.path ?? "";
          const localFilesChanged = !sameStringArray(capturedFiles, baseFiles);
          const localFileFieldsChanged = !sameStringRecord(capturedFileFields, baseFileFields);
          if (!localFilesChanged) submittedFiles = latestFiles;
          if (!localFileFieldsChanged) submittedFileFields = latestFileFields;

          const filesConflict =
            localFilesChanged &&
            !sameStringArray(latestFiles, baseFiles) &&
            !sameStringArray(capturedFiles, latestFiles);
          const fileFieldsConflict =
            localFileFieldsChanged &&
            !sameStringRecord(latestFileFields, baseFileFields) &&
            !sameStringRecord(capturedFileFields, latestFileFields);
          const resumeConflict =
            capturedResumeMark !== undefined &&
            capturedResumeMark !== baseResumeMark &&
            latestResumeMark !== baseResumeMark &&
            capturedResumeMark !== latestResumeMark;

          const uploadFieldsChanged = localFileFieldsChanged && Object.values(capturedFileFields).some((id) => {
            const before = priorFields.find((field) => field.id === id);
            const after = latestFields.find((field) => field.id === id);
            return !before || !after || before.identity !== after.identity ||
              before.descriptor !== after.descriptor || before.action !== after.action || before.label !== after.label;
          });

          if (filesConflict || fileFieldsConflict || resumeConflict || uploadFieldsChanged) {
            if (uploadFieldsChanged) submittedFileFields = latestFileFields;
            nextConflicts.push({
              kind: "files",
              reason: uploadFieldsChanged ? "The upload fields changed. Check the file assignments again."
                : "Another window changed the attached files or résumé selection.",
              localFiles: submittedFiles,
              latestFiles,
              localFileFields: submittedFileFields,
              latestFileFields,
              localResumeMark: capturedResumeMark,
              latestResumeMark,
            });
          }

          if (nextConflicts.length > 0) {
            const conflictMsg = "Another window updated this package. Review the conflict before saving.";
            setEdits(resolvedEdits);
            setFiles(submittedFiles);
            setFileFields(submittedFileFields);
            setConflicts(nextConflicts);
            setStaleSave(false);
            setError(conflictMsg);
            updateDraftingDraft(targetId, (draft) => ({
              ...draft,
              edits: resolvedEdits,
              editMeta: resolvedMeta,
              saveError: conflictMsg,
              staleSave: undefined,
            }));
            return;
          }

          submittedEdits = resolvedEdits;
          if (!sameStringRecord(resolvedEdits, capturedEdits)) {
            setEdits(resolvedEdits);
            updateDraftingDraft(targetId, (draft) => ({
              ...draft,
              edits: resolvedEdits,
              editMeta: resolvedMeta,
            }));
          }
        }
      }
      const binding = activeView?.hash;
      if (!binding) {
        throw new Error("Scan the form before saving this package.");
      }

      let submittedResumeMark = capturedResumeMark;
      if (refreshResume) {
        const saved = activeView?.package?.resume;
        if (saved?.path !== refreshResume.path || saved.version_id !== refreshResume.versionId) {
          throw new Error("The package's résumé changed. Review the saved attachment before replacing it.");
        }
        const { attached } = await request<DraftView & { attached: string }>("POST", targetBase + "/resume-pdf", {
          version_id: refreshResume.versionId,
          replace_path: refreshResume.path,
        });
        if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
        submittedFiles = [...new Set(submittedFiles.map((path) => path === refreshResume.path ? attached : path))];
        const { [refreshResume.path]: field, [attached]: _previousField, ...otherFields } = submittedFileFields;
        submittedFileFields = field ? { ...otherFields, [attached]: field } : otherFields;
        submittedResumeMark = attached;
      }
      const submittedUploads = buildUploads(submittedFiles, submittedFileFields);
      const assignment =
        Object.keys(submittedUploads).length || Object.keys(activeView?.package?.uploads ?? {}).length
          ? { uploads: submittedUploads }
          : {};
      const seq = nextRequestSeq();

      const result = await request<DraftView>("POST", targetBase + "/edit", {
        binding,
        answers: submittedEdits,
        files: submittedFiles,
        ...assignment,
        ...(submittedResumeMark === undefined ? {} : { resume: submittedResumeMark }),
      });
      // A reusable fact the student typed is offered to Profile once the answer is saved.
      for (const [fieldId, value] of Object.entries(submittedEdits)) {
        const key = (result.reusable_keys ?? activeView?.reusable_keys ?? {})[fieldId];
        if (!key || !value.trim() || value.startsWith("{{")) continue;
        profileFacts.remember({ key, value, application_id: targetId }).then((outcome) => {
          if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
          if (outcome.status === "saved") setSaved((now) => ({ ...now, [fieldId]: { kind: "saved", key, value, undo: outcome.undo } }));
          if (outcome.status === "conflict") {
            setSaved((now) => ({ ...now, [fieldId]: { kind: "conflict", key, value, profile: outcome.profile_value, applicationId: targetId } }));
          }
        }, () => undefined);
      }

      // Acknowledge only exact submitted values in the scoped store, even if unmounted or on another screen.
      updateDraftingDraft(targetId, (draft) => {
        const nextEdits = { ...draft.edits };
        const nextMeta = { ...(draft.editMeta ?? {}) };
        for (const [key, submittedVal] of Object.entries(submittedEdits)) {
          if (nextEdits[key] === submittedVal) {
            delete nextEdits[key];
            delete nextMeta[key];
          }
        }
        const nextFiles =
          draft.files !== undefined && sameStringArray(draft.files, capturedFiles) ? undefined : draft.files;
        const nextFileFields =
          draft.fileFields !== undefined && sameStringRecord(draft.fileFields, capturedFileFields)
            ? undefined
            : draft.fileFields;
        const nextResumeMark =
          draft.resumeMark !== undefined && draft.resumeMark === capturedResumeMark ? undefined : draft.resumeMark;
        return {
          unmatched: draft.unmatched,
          edits: nextEdits,
          ...(Object.keys(nextMeta).length > 0 ? { editMeta: nextMeta } : {}),
          ...(nextFiles !== undefined ? { files: nextFiles } : {}),
          ...(nextFileFields !== undefined ? { fileFields: nextFileFields } : {}),
          ...(nextResumeMark !== undefined ? { resumeMark: nextResumeMark } : {}),
        };
      });

      // Typed while this save was running, on a page that has since been left: save that too.
      const late = getDraftingDraft(targetId).edits;
      if (!mountedRef.current && result.hash && Object.keys(late).length) {
        await request<DraftView>("POST", targetBase + "/edit", { binding: result.hash, answers: late, files: submittedFiles, ...assignment });
        updateDraftingDraft(targetId, (draft) => ({
          ...draft,
          edits: Object.fromEntries(Object.entries(draft.edits).filter(([key, value]) => late[key] !== value)),
        }));
      }

      if (mountedRef.current && activeAppIdRef.current === targetId) {
        const currentEdits = editsRef.current;
        const nextLocalEdits: Record<string, string> = {};
        for (const [key, val] of Object.entries(currentEdits)) {
          if (!(key in submittedEdits) || val !== submittedEdits[key]) {
            nextLocalEdits[key] = val;
          }
        }
        const filesAcknowledged = sameStringArray(filesRef.current, capturedFiles);
        const fileFieldsAcknowledged = sameStringRecord(fileFieldsRef.current, capturedFileFields);
        const resumeAcknowledged = resumeMarkRef.current === capturedResumeMark;

        setEdits(nextLocalEdits);
        if (seq >= getLatestDraftingSeq(targetId)) {
          setLatestDraftingSeq(targetId, seq);
          setView(result);
          if (filesAcknowledged) setFiles(result.package?.files.map((item) => item.path) ?? []);
          if (fileFieldsAcknowledged) setFileFields(serverUploadsMap(result));
        }
        if (resumeAcknowledged) setResumeMark(undefined);
        setSheet(undefined);
        if (refreshResume) setBrowser(undefined);
        setSent(false);
        setStaleSave(false);
        setConflicts([]);
        onPackageChange?.();
      }
      setSaveState("saved");
    } catch (reason) {
      setSaveState("failed");
      const message = reason instanceof Error ? reason.message : "The application package could not be updated.";
      updateDraftingDraft(targetId, (draft) => ({
        ...draft,
        saveError: message,
        staleSave: true,
      }));
      if (mountedRef.current && activeAppIdRef.current === targetId) {
        setError(message);
        setStaleSave(true);
      }
    } finally {
      if (mountedRef.current && activeAppIdRef.current === targetId) {
        setPending("");
      }
    }
  }

  const appHeading = view?.title ?? "";
  const current = view?.package;
  const uploadFields = current?.fields.filter((field) => field.kind === "file" &&
    !field.hidden && !field.disabled && !field.offscreen && !field.never_held) ?? [];
  const uploads: Record<string, string[]> = {};
  for (const path of files) {
    const id = fileFields[path];
    if (id) (uploads[id] ??= []).push(path);
  }
  const unfilled = uploadFields.filter((field) => field.required && !field.voluntary && !field.resume_upload &&
    !(uploads[field.id]?.length ?? current?.uploads?.[field.id]?.length));
  const letterField = uploadFields.find((field) => /cover letter/i.test(field.label));
  const letterMissing = letterDrafted && !!letterField && !view?.confirmed && !uploads[letterField.id]?.length;
  /** The finished cover letter takes the place of an earlier one in the form's field. */
  const attachLetter = (path: string) => {
    if (!letterField) return;
    const nextFiles = [...filesRef.current.filter((item) => fileFieldsRef.current[item] !== letterField.id && item !== path), path];
    const nextFileFields = { ...fileFieldsRef.current, [path]: letterField.id };
    setFiles(nextFiles);
    setFileFields(nextFileFields);
    updateDraftingDraft(applicationId, (draft) => ({ ...draft, files: nextFiles, fileFields: nextFileFields }));
    setSheet(undefined);
  };
  // What changes who does what is said beside Confirm, not folded with the other notes: a site that
  // saves answers before Submit, and a form the app can read only in part.
  const partly = current?.warnings.some((warning) => warning.startsWith("The app can read only")) ?? false;
  const upFront = current?.warnings.filter((warning) => /^(This site saves each|The app can read only)/.test(warning)) ?? [];
  const notes = current?.warnings.filter((warning) => !upFront.includes(warning)) ?? [];
  const formActions = [...new Set(current?.fields.map((field) => field.action) ?? [])]
    .filter((action) => action && action !== current?.url);
  const showResumeChoiceReset = current?.student_resume_choice === true && !view?.confirmed;
  const savedResume = current?.resume?.path ?? "";
  const shownResume = resumeMark ?? (files.includes(savedResume) ? savedResume : "");
  const ownFiles = files.filter((path) => path !== "{{transcript}}");
  const staleResumeVersion = view?.resume_stale ? current?.resume?.version_id : undefined;
  const dirty = !!Object.keys(edits).length || JSON.stringify(files) !== JSON.stringify(current?.files.map((item) => item.path) ?? []) ||
    byField(uploads) !== byField(current?.uploads) ||
    (resumeMark !== undefined && resumeMark !== savedResume);
  const busy = !!pending;
  const approved = !!view?.confirmed && !dirty && conflicts.length === 0 && view.valid !== false;
  const withheld = current?.fields.filter((field) => field.never_held) ?? [];
  const readForm = () => {
    const scanUrl = view!.saved_url;
    void perform("Scanning form…", async (targetId, targetBase) => {
      show(await request<DraftView>("POST", targetBase + "/scan", { url: scanUrl }), targetId);
    });
  };

  // Autosave permitted edits shortly after typing stops. A confirmed package, a conflict or a
  // failed save waits for the student (Save package / Retry save stay visible).
  const autosaveKey = JSON.stringify([edits, files, uploads, resumeMark]);
  const canAutosave = dirty && !busy && !conflicts.length && !error && !!view?.hash && !view.confirmed && autosaveDelay >= 0;
  useEffect(() => {
    if (!canAutosave) return;
    const timer = window.setTimeout(() => { void savePackage(staleSave); }, autosaveDelay);
    return () => window.clearTimeout(timer);
  }, [autosaveKey, dirty, busy, conflicts.length, error, view?.hash, view?.confirmed]); // eslint-disable-line react-hooks/exhaustive-deps
  // Leaving the page or the window (closing the app included) saves at once instead.
  const saveNow = useRef<(() => void) | undefined>(undefined);
  saveNow.current = canAutosave ? () => { void savePackage(staleSave); } : undefined;
  useEffect(() => {
    const save = () => saveNow.current?.();
    window.addEventListener("blur", save);
    return () => { window.removeEventListener("blur", save); save(); };
  }, []);

  // What must be resolved before this exact package can be confirmed: a stale attached
  // résumé, preparation questions still waiting, and required answers or uploads missing.
  const blockers: string[] = [];
  const asked = new Set<string>(); // Fields already listed through preparation's question.
  if (current) {
    if (view?.resume_stale) {
      blockers.push(
        "The attached résumé PDF no longer matches the working Studio version.",
      );
    }
    for (const question of (prepJob?.questions ?? []).filter((row) => row.kind === "question" && !row.resolved)) {
      const fieldId = question.field_id ?? "";
      if (edits[fieldId] ?? current.answers[fieldId]) continue; // Answered below, as the server counts it.
      asked.add(fieldId);
      blockers.push(`Answer "${question.label}" — preparation is waiting for you.`);
    }
    const askedGroups = new Set<string>();
    for (const field of current.fields) {
      if (!field.required || field.hidden || field.offscreen || field.disabled || field.voluntary || field.never_held) {
        continue;
      }
      if (field.group) {
        // A "select all that apply" question is one answer: at least one box, as the server counts it.
        if (askedGroups.has(field.group.key)) continue;
        askedGroups.add(field.group.key);
        const members = groupMembers(current.fields, field.group.key);
        if (members.some((item) => asked.has(item.id))) continue;
        if (!groupChosen(members, (item) => edits[item.id] ?? current.answers[item.id] ?? "")) {
          blockers.push(`Answer "${field.group.question || field.label}" (choose at least one, or fill it in yourself).`);
        }
        continue;
      }
      if (field.kind === "file") {
        const assigned = uploads[field.id]?.length ?? current.uploads?.[field.id]?.length ?? 0;
        if (!assigned) blockers.push(`Attach a file for "${field.label.replace(/[\s*.]+$/, "")}".`);
      } else if (field.agreement || field.student_only || field.kind === "hidden" || field.kind === "password") {
        // Settled in the application browser, as the server's confirm check treats it.
        continue;
      } else if (!asked.has(field.id) && !(edits[field.id] ?? current.answers[field.id] ?? "")) {
        blockers.push(`Answer "${field.label}" (or choose "Fill this in myself" where offered).`);
      }
    }
  }
  const uniqueBlockers = [...new Set(blockers)];

  const prepSignature = (job: PreparationJob) => {
    const watched = ["form_scan", "tailor", "documents", "answers", "attach", "package"]
      .map((stepId) => `${stepId}:${job.steps.find((s) => s.id === stepId)?.status ?? ""}`)
      .join(",");
    // `updated_at` covers an answer given in the card while other questions keep the job waiting.
    return `${job.job_id}|${job.status}|${job.progress.done}|${job.updated_at}|${watched}`;
  };

  const refreshDraftForPrep = (targetId: string) => {
    const targetBase = "/api/applications/" + encodeURIComponent(targetId) + "/drafting";
    const seq = nextRequestSeq();
    request<DraftView>("GET", targetBase).then(
      (nextDraft) => {
        if (seq < getLatestDraftingSeq(targetId)) return;
        setLatestDraftingSeq(targetId, seq);
        if (mountedRef.current && activeAppIdRef.current === targetId) {
          refreshFromPreparation(nextDraft, targetId);
        }
      },
      () => undefined,
    );
  };

  // When preparation moves on (a step finished, an answer was drafted), read the draft again
  // without touching what the student has typed since.
  const prepSignatureNow = prepJob ? prepSignature(prepJob) : null;
  useEffect(() => {
    const before = prepSignatureRef.current;
    prepSignatureRef.current = prepSignatureNow;
    if (before !== null && prepSignatureNow !== null && before !== prepSignatureNow) {
      refreshDraftForPrep(applicationId);
    }
  }, [applicationId, prepSignatureNow]);

  const revisionRef = useRef(revision);
  useEffect(() => {
    if (revisionRef.current === revision) return;
    revisionRef.current = revision;
    refreshDraftForPrep(applicationId);
  }, [applicationId, revision]);

  useEffect(() => {
    if (!["manual_submit", "student_control", "unverified"].includes(browser?.state ?? "")) return;
    const targetId = applicationId;
    const timer = window.setInterval(() => {
      request<BrowserRun>("GET", base + "/browser").then((result) => {
        if (mountedRef.current && activeAppIdRef.current === targetId) setBrowser(result);
      }, () => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [applicationId, base, browser?.state]);

  const justSent = browser?.state === "submitted";
  useEffect(() => {
    if (justSent) onApplicationChange?.();
  }, [justSent]); // eslint-disable-line react-hooks/exhaustive-deps

  async function browserAction(action: string, targetId: string, targetBase: string) {
    const result = await request<BrowserRun>("POST", targetBase + "/browser/" + action, {
      binding: view?.hash,
    });
    if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
    if (result.draft) show(result.draft, targetId);
    setBrowser(result);
    if (result.state === "submitted") setSheet(undefined);
  }

  function resolveFieldConflict(conflict: FieldConflict, choice: "local" | "latest") {
    const targetId = activeAppIdRef.current;
    if (choice === "local" && conflict.canKeepLocal && conflict.targetField) {
      const targetField = conflict.targetField;
      setEdits((prev) => ({ ...prev, [targetField.id]: conflict.localValue }));
      updateDraftingDraft(targetId, (draft) => ({
        ...draft,
        edits: { ...draft.edits, [targetField.id]: conflict.localValue },
        editMeta: {
          ...(draft.editMeta ?? {}),
          [targetField.id]: buildFieldMeta(targetField, conflict.latestValue ?? ""),
        },
      }));
    } else {
      setEdits((prev) => {
        const next = { ...prev };
        delete next[conflict.priorFieldId];
        delete next[conflict.key];
        return next;
      });
      updateDraftingDraft(targetId, (draft) => {
        const nextEdits = { ...draft.edits };
        const nextMeta = { ...(draft.editMeta ?? {}) };
        delete nextEdits[conflict.priorFieldId];
        delete nextEdits[conflict.key];
        delete nextMeta[conflict.priorFieldId];
        delete nextMeta[conflict.key];
        return { ...draft, edits: nextEdits, editMeta: nextMeta };
      });
    }
    setConflicts((prev) => {
      const remaining = prev.filter((item) => item !== conflict);
      if (remaining.length === 0) {
        setError(null);
        updateDraftingDraft(targetId, (draft) => ({ ...draft, saveError: undefined, staleSave: undefined }));
      }
      return remaining;
    });
  }

  function resolveFilesConflict(conflict: FilesConflict, choice: "local" | "latest") {
    const targetId = activeAppIdRef.current;
    if (choice === "latest") {
      setFiles(conflict.latestFiles);
      setFileFields(conflict.latestFileFields);
      setResumeMark(undefined);
      updateDraftingDraft(targetId, (draft) => ({
        ...draft,
        files: undefined,
        fileFields: undefined,
        resumeMark: undefined,
      }));
    }
    setConflicts((prev) => {
      const remaining = prev.filter((item) => item !== conflict);
      if (remaining.length === 0) {
        setError(null);
        updateDraftingDraft(targetId, (draft) => ({ ...draft, saveError: undefined, staleSave: undefined }));
      }
      return remaining;
    });
  }

  // What each folded part says about itself, and whether it still needs the student.
  // Counted before duplicates go: two questions can share their words.
  const questionsLeft = blockers.filter((item) => item.startsWith("Answer"));
  const otherBlockers = uniqueBlockers.filter((item) => !item.startsWith("Answer"));
  const answerBlocked = !past && questionsLeft.length > 0;
  const attachBlocked = !past && uniqueBlockers.some(
    (item) => item.startsWith("Attach") || item.startsWith("The attached résumé"),
  );

  return (
    <div id="prepare" className="drafting">
      <ErrorNote
        error={error}
        onClose={() => {
          setError(null);
          setStaleSave(false);
          updateDraftingDraft(applicationId, (draft) => ({
            ...draft,
            saveError: undefined,
            staleSave: undefined,
          }));
        }}
      />
      {staleSave && conflicts.length === 0 && (
        <div className="row" style={{ marginBottom: 12 }}>
          <Button size="small" variant="primary" disabled={busy || !view?.saved_url} onClick={() => void savePackage(true)}>
            Retry save
          </Button>
        </div>
      )}
      {pending && <p role="status">{pending}</p>}
      {notice && <p role="status">{notice}</p>}
      {conflicts.length > 0 && (
        <Card title="Save conflict">
          <p className="small muted">Choose whether to keep your unsaved changes or use the latest saved package.</p>
          {conflicts.map((conflict, index) => (
            <section key={conflict.kind === "field" ? conflict.key + ":" + index : "files"} className="comment">
              {conflict.kind === "field" ? (
                <>
                  <p><strong>{conflict.label}</strong> · {conflict.reason}</p>
                  <p className="small muted">Your unsaved text</p>
                  <blockquote>{conflict.localValue || "(empty)"}</blockquote>
                  <p className="small muted">Latest saved value</p>
                  <blockquote>{conflict.latestValue === null ? "(removed)" : (conflict.latestValue || "(empty)")}</blockquote>
                  <div className="row">
                    {conflict.canKeepLocal && (
                      <Button size="small" variant="primary" onClick={() => resolveFieldConflict(conflict, "local")}>
                        Keep my text
                      </Button>
                    )}
                    <Button size="small" onClick={() => resolveFieldConflict(conflict, "latest")}>
                      Use latest saved
                    </Button>
                    <Button size="small" variant="ghost" onClick={() => copyText(conflict.localValue, conflict.label)}>
                      Copy my text
                    </Button>
                  </div>
                </>
              ) : (
                <>
                  <p><strong>Attachments</strong> · {conflict.reason}</p>
                  <p className="small">Your selection: {conflict.localFiles.join(", ") || "none"}{conflict.localResumeMark !== undefined ? ` (résumé: ${conflict.localResumeMark || "none"})` : ""}</p>
                  <p className="small">Latest saved: {conflict.latestFiles.join(", ") || "none"}{conflict.latestResumeMark ? ` (résumé: ${conflict.latestResumeMark})` : ""}</p>
                  <div className="row">
                    <Button size="small" variant="primary" onClick={() => resolveFilesConflict(conflict, "local")}>
                      Keep my file selection
                    </Button>
                    <Button size="small" onClick={() => resolveFilesConflict(conflict, "latest")}>
                      Use latest saved files
                    </Button>
                  </div>
                </>
              )}
            </section>
          ))}
        </Card>
      )}
      {/* Most forms ask for no letter: then it waits under Do a step by hand. */}
      <DraftDocument hidden={!letterField && !letterDrafted && !writing} due={letterMissing}
        revision={prepJob?.steps.find((step) => step.id === "documents")?.status} endpoint={base + "/document"} model={connected ? aiLabel : ""} onDraft={setLetterDrafted}
        onAttach={letterField && !view?.confirmed ? attachLetter : undefined} onFilesChanged={() => {
        const targetId = applicationId;
        request<DraftView>("GET", base + "?refresh=1").then((updated) => {
          if (mountedRef.current && activeAppIdRef.current === targetId) {
            setView((previous) => previous && ({ ...previous, selectable_files: updated.selectable_files }));
          }
        }, (reason: Error) => {
          if (mountedRef.current && activeAppIdRef.current === targetId) setError(reason.message);
        });
      }} />
      {!!view?.recovery?.length && (
        <Card title="Answers from an earlier version of the form">
          <p className="small muted">These questions changed or were removed. Use or copy anything you still need.</p>
          {view.recovery.map((item, index) => {
            const reuse = reusable(item, current?.fields ?? []);
            return (
              <section key={item.field_id + ":" + item.scanned_at + ":" + index} className="comment">
                <div className="row">
                  <strong>{item.label}</strong>
                  <Badge tone="neutral">{sentence(words(item.reason))}</Badge>
                </div>
                <blockquote>{item.shown ?? item.value}</blockquote>
                <div className="row">
                  <Button size="small" onClick={() => copyText(item.shown ?? item.value, item.label)}>
                    Copy
                  </Button>
                  {reuse && (
                    <Button size="small" onClick={() => {
                      updateFieldEdit(reuse.field, reuse.value);
                      setNotice(`Added to "${reuse.field.label}". Review before saving.`);
                    }}>
                      {reuse.field.label === item.label ? "Use this answer" : `Use in ${reuse.field.label}`}
                    </Button>
                  )}
                </div>
              </section>
            );
          })}
        </Card>
      )}
      {unmatchedEdits.length > 0 && (
        <Card title="Unsaved answers from an earlier form">
          {unmatchedEdits.map(({ label, value }, index) => (
            <section key={index} className="comment">
              <strong>{label}</strong>
              <blockquote>{value}</blockquote>
              <Button size="small" onClick={() => copyText(value, label)}>Copy</Button>
            </section>
          ))}
        </Card>
      )}
      {current && beingFilled && (
        <div className="row">
          <span className="muted">The AI is filling in the form. What's left for you will appear here.</span>
          <Button size="small" variant="ghost" onClick={() => setAnswerNow(true)}>Start answering now</Button>
        </div>
      )}
      {current && !beingFilled && (
        <>
          <Section
            id="answers"
            title="Answers"
            note={answerBlocked ? undefined : view?.valid === false ? "Out of date" : "Ready"}
            done={!answerBlocked && view?.valid !== false}
          >
                        {view?.valid === false && (
              <div className="row" role="status">
                <span>The form’s link or your details changed since these were filled in.</span>
                <Button size="small" variant="primary" disabled={busy || !view.hash} onClick={() => void savePackage(true)}>Update the answers</Button>
              </div>
            )}
            {(() => {
            const renderField = (field: FormField) => {
              const value = edits[field.id] ?? current.answers[field.id] ?? "";
              const blocked = unavailable(field);
              const update = (text: string) => updateFieldEdit(field, text);
              const fromSaved = view?.private_values?.[field.id];
              // A saved detail is already filled in: show what will be sent, with a way to change it.
              if (!blocked && field.private && !field.multiple && fromSaved !== undefined &&
                value === "{{" + field.private + "}}" && !changing.has(field.id)) {
                return (
                  <section key={field.id} className="comment saved-detail">
                    <p>
                      <span className="muted">{field.label}</span>{" "}
                      <strong>{fromSaved}</strong>{" "}
                      <span className="small muted">from Personal details</span>{" "}
                      <button type="button" className="link small" aria-label={`Change ${field.label}`}
                        onClick={() => setChanging((current) => new Set(current).add(field.id))}>Change</button>
                    </p>
                    {field.attestation && (
                      <p className="small" role="note">This is a statement about you. Check that the answer is true before confirming.</p>
                    )}
                  </section>
                );
              }
              const options = field.options.filter((item) => !item.disabled);
              const visibleOptions = options.filter((item) => item.value);
              // Drafted choice answers may be stored as labels; map them to the matching
              // option value for display only, leaving the stored answer untouched.
              const displayOptionValue = (stored: string) => {
                if (visibleOptions.some((item) => item.value === stored)) return stored;
                return visibleOptions.find((item) => (item.label || item.value) === stored)?.value ?? stored;
              };
              const displayValue = field.multiple
                ? value.split("\n").filter(Boolean).map(displayOptionValue)
                : displayOptionValue(value);
              const hasMatchingOption = (stored: string) =>
                visibleOptions.some((item) => item.value === stored || (item.label || item.value) === stored);
              return (
                <section key={field.id} className="comment">
                  <div className="row">
                    {field.labelled_by_ai && <Badge tone="neutral">Label suggested by AI</Badge>}
                    {!!field.step && <Badge tone="neutral">{"Page " + field.step}</Badge>}
                    {field.student_only && <Badge tone="warning">You answer this</Badge>}
                  </div>
                  {blocked ? <p>{field.label} · {blocked}</p> : (
                    <Field label={field.required || /\boptional\b/i.test(field.label) ? field.label : `${field.label} (optional)`} hint={field.max_words ? "Limit " + field.max_words + " words"
                      : field.max_length == null || field.max_length >= 200 ? undefined : "Limit " + field.max_length + " characters"}>
                      {field.private ? (
                        <select multiple={field.multiple} value={field.multiple ? value.split("\n") : value}
                          onChange={(event) => update(field.multiple
                            ? Array.from(event.target.selectedOptions, (option) => option.value).join("\n")
                            : event.target.value)}>
                          {!field.multiple && <option value="">{unitRequired(field) ? "Choose…" : "Leave empty"}</option>}
                          {(fromSaved !== undefined || value.includes("{{" + field.private + "}}")) &&
                            <option value={"{{" + field.private + "}}"}>{fromSaved ? `${fromSaved} (saved)` : `Use my saved ${words(field.private)}`}</option>}
                          <option value={manual}>Fill this in myself</option>
                        </select>
                      ) : options.length ? (
                        <select multiple={field.multiple} value={displayValue}
                          onChange={(event) => update(field.multiple
                            ? Array.from(event.target.selectedOptions, (option) => option.value).join("\n")
                            : event.target.value)}>
                          {!field.multiple && <option value="">{unitRequired(field) ? "Choose…" : "Leave empty"}</option>}
                          {visibleOptions.map((item, index) => (
                            <option key={index} value={item.value}>{item.label || item.value}</option>
                          ))}
                          {!field.multiple && value && !hasMatchingOption(value) &&
                            <option value={value}>{value === manual ? "Fill this in myself" : value}</option>}
                        </select>
                      ) : field.kind === "checkbox" ? (
                        <select value={value} onChange={(event) => update(event.target.value)}>
                          <option value="">Leave blank</option>
                          <option value="Check">Check</option>
                          <option value="Leave unchecked">Leave unchecked</option>
                        </select>
                      ) : field.kind === "date" ? (
                        <input type="date" value={value} onChange={(event) => update(event.target.value)} />
                      ) : isEssay(field) ? (
                        <textarea value={value} rows={5} maxLength={field.max_length ?? 60000}
                          onChange={(event) => update(event.target.value)} />
                      ) : (
                        <input type="text" value={value} maxLength={field.max_length ?? 2000}
                          onChange={(event) => update(event.target.value)} />
                      )}
                    </Field>
                  )}
                  {!blocked && !submitted && !view?.confirmed && view?.hash && !field.private &&
                    !field.student_only && !field.agreement && !field.attestation && !field.voluntary &&
                    !field.never_held && !field.options.length && value !== manual &&
                    (field.kind === "textarea" || isEssay(field)) && (
                      <AnswerReview key={base + (field.identity ?? field.id) + field.label}
                        base={base} binding={view.hash} field={field} answer={value}
                        help={reviewHelp()}
                        disabled={busy || !!conflicts.length || view.valid === false} onUse={update} />
                    )}
                  {field.attestation && value && value !== manual && (
                    <p className="small" role="note">This is a statement about you. Check that the answer is true before confirming.</p>
                  )}
                  {!blocked && (!value || value === manual) && view?.unsaved_details?.includes(field.id) && (
                    <p className="small muted"><Link to="/profile">Save this in Profile</Link> to have it filled in for you.</p>
                  )}
                  {saved[field.id] && <ProfileNote note={saved[field.id]} onDone={() => setSaved(({ [field.id]: _gone, ...rest }) => rest)} />}
                </section>
              );
            };
            // Unresolved required questions first, written answers always editable, and the
            // completed ordinary answers folded into one list.
            const answerOf = (field: FormField) => edits[field.id] ?? current.answers[field.id] ?? "";
            // A "select all that apply" group is one question, shown at its first box, with its
            // "Other" text box inside it.
            const groupKeys = new Set(current.fields.flatMap((field) => (field.group ? [field.group.key] : [])));
            const leads = new Set(
              [...groupKeys].map((key) => groupMembers(current.fields, key).find((field) => !unavailable(field))?.id),
            );
            const units = current.fields.filter((field) =>
              field.group ? leads.has(field.id) : !(field.group_other && groupKeys.has(field.group_other)));
            const unitAnswered = (field: FormField) =>
              field.group ? groupChosen(groupMembers(current.fields, field.group.key), answerOf) : !!answerOf(field);
            const savedAnswered = (field: FormField) =>
              field.group
                ? groupChosen(groupMembers(current.fields, field.group.key), (item) => current.answers[item.id] ?? "")
                : !!current.answers[field.id];
            const unitRequired = (field: FormField) =>
              field.group ? groupMembers(current.fields, field.group.key).some((item) => item.required) : field.required;
            const renderGroup = (lead: FormField) => {
              const group = lead.group!;
              const members = groupMembers(current.fields, group.key).filter((field) => !unavailable(field));
              const myself = members.length > 0 && members.every((field) => answerOf(field) === manual);
              const checked = (field: FormField) => CHECKED.has(answerOf(field).toLowerCase());
              // Every box gets an explicit answer, so the application browser checks exactly the chosen ones.
              const choose = (target: FormField | null, on: boolean) => {
                for (const field of members) {
                  const value = target === null
                    ? (on ? manual : "Leave unchecked")
                    : (field.id === target.id ? on : checked(field)) ? "Check" : "Leave unchecked";
                  updateFieldEdit(field, value);
                }
              };
              const other = current.fields.find((field) => field.group_other === group.key);
              const question = group.question || lead.label;
              return (
                <section key={group.key} className="comment">
                  <div className="row">
                    {!!lead.step && <Badge tone="neutral">{"Page " + lead.step}</Badge>}
                  </div>
                  <fieldset className="checkbox-group">
                    <legend>{question}</legend>
                    {!/^yes,no$/i.test(group.options.join()) && <p className="small muted">Select all that apply.</p>}
                    {members.map((field) => (
                      <label key={field.id} className="checkbox-option">
                        <input type="checkbox" checked={checked(field)} disabled={myself}
                          onChange={(event) => choose(field, event.target.checked)} /> {field.choice || field.label}
                      </label>
                    ))}
                    <label className="checkbox-option small muted">
                      <input type="checkbox" checked={myself} onChange={(event) => choose(null, event.target.checked)} />{" "}
                      Fill this in myself in the application browser
                    </label>
                  </fieldset>
                  {other && !unavailable(other) && renderField(other)}
                </section>
              );
            };
            const renderUnit = (field: FormField) => (field.group ? renderGroup(field) : renderField(field));
            // A question the student is answering stays under Needs your input while this page is
            // open, so answering it never moves the field mid-keystroke. One the app filled in leaves.
            if (stickyNeeds.current.app !== applicationId) {
              stickyNeeds.current = { app: applicationId, ids: new Set() };
              answeredHere.current = new Set();
            }
            for (const id of Object.keys(edits)) answeredHere.current.add(id);
            const byStudent = (field: FormField) =>
              (field.group ? groupMembers(current.fields, field.group.key) : [field]).some((item) =>
                edits[item.id] !== undefined || answeredHere.current.has(item.id));
            for (const field of units) {
              if (savedAnswered(field) && !byStudent(field)) stickyNeeds.current.ids.delete(field.id);
              if (unitRequired(field) && !unavailable(field) && field.kind !== "file" && !field.student_only &&
                !savedAnswered(field)) stickyNeeds.current.ids.add(field.id);
            }
            const needs = units.filter((field) => stickyNeeds.current.ids.has(field.id) && !unavailable(field));
            const open = needs.filter((field) => !unitAnswered(field)).length;
            const essays = units.filter((field) => !needs.includes(field) && isEssay(field) && !unavailable(field) && answerOf(field) !== manual);
            // What the student chose, or the app left, to be typed on the site isn't answered yet.
            const mine = units.filter((field) => !needs.includes(field) && !unavailable(field) && answerOf(field) === manual);
            const completed = units.filter((field) => !needs.includes(field) && !essays.includes(field) && !mine.includes(field) &&
              unitAnswered(field) && !field.attestation);
            const others = units.filter((field) => !needs.includes(field) && !essays.includes(field) && !mine.includes(field) && !completed.includes(field));
            // Files have their own part below, and what the app can't fill is only listed.
            const onSite = others.filter((field) => !field.group && unavailable(field) && field.kind !== "file");
            // The page's own values and unnamed copies of a list mean nothing to the student.
            const onSiteGroups = [...groupKeys].map((key) => groupMembers(current.fields, key))
              .filter((members) => members.every((field) => unavailable(field)));
            const onSiteNames = [...new Set([...onSite, ...onSiteGroups.map(([first]) => first)]
              .filter((field) => field.kind !== "hidden" && !((field.hidden || field.voluntary) && UNNAMED.test(field.label)))
              .map((field) => `${field.group?.question || field.label} · ${unavailable(field)}`))];
            const rest = others.filter((field) => !onSite.includes(field) && field.kind !== "file");
            return (
              <>
                {needs.length > 0 && (
                  <section id="needs-input" aria-label="Needs your input" className="needs-input">
                    <h3>Needs your input {open > 0 ? <Badge tone="warning">{open}</Badge> : <Badge tone="ok">Done</Badge>}</h3>
                    {needs.map(renderUnit)}
                  </section>
                )}
                {essays.map(renderUnit)}
                {rest.map(renderUnit)}
                {completed.length > 0 && (
                  <details className="completed-answers">
                    <summary>{completed.length} completed {completed.length === 1 ? "answer" : "answers"}</summary>
                    {completed.map(renderUnit)}
                  </details>
                )}
                {onSiteNames.length + mine.length > 0 && (
                  <details className="completed-answers" open={mine.some((field) => field.required) || undefined}>
                    <summary>{onSiteNames.length + mine.length} left for you on the site</summary>
                    {mine.map(renderUnit)}
                    <ul className="small">{onSiteNames.map((line) => <li key={line}>{line}</li>)}</ul>
                  </details>
                )}
                {notes.length > 0 && (
                  <details className="completed-answers">
                    <summary>{notes.length} {notes.length === 1 ? "note" : "notes"} about this form</summary>
                    <ul className="small">{notes.map((warning) => <li key={warning}>{warning.replace(/^AI flag: /, "")}</li>)}</ul>
                  </details>
                )}
              </>
            );
            })()}
            <div className="row">
              {connected ? (
                <Button disabled={!view?.hash || dirty || busy} onClick={() => {
                  const draftBinding = view!.hash;
                  void perform("Drafting answers…", async (targetId, targetBase) => {
                    show(await request<DraftView>("POST", targetBase + "/draft", { binding: draftBinding }), targetId);
                  });
                }}>{Object.keys(current.answers).length ? "Draft the answers again" : "Draft the answers"}</Button>
              ) : <Link to="/assistant">Connect AI to draft answers</Link>}
            </div>
          </Section>
          <Section
            id="attachments"
            title="Files to send"
            note={attachBlocked ? "A file is missing" : uploadFields.length === 0 ? partly ? "None in the part the app can read" : "The form asks for none" : files.length === 1 ? "1 file" : `${files.length} files`}
            done={!attachBlocked && (files.length > 0 || uploadFields.length === 0)}
          >
            {/* The letter's own text is edited above; its PDF is what's sent. */}
            {view?.selectable_files.filter(({ path }) => files.includes(path) || !/-rev-[0-9a-f]{12}\.(md|txt)$/.test(path)).map(({ path }) => (
              <div key={path} className="row file-row">
                <label className="grow"><input type="checkbox" checked={files.includes(path)} onChange={(event) => {
                  const nextFiles = event.target.checked ? [...files, path] : files.filter((item) => item !== path);
                  setFiles(nextFiles);
                  updateDraftingDraft(applicationId, (draft) => ({ ...draft, files: nextFiles }));
                  setSheet(undefined);
                }} /> {path === "{{transcript}}" ? "Transcript" : basename(path)}</label>
                {files.includes(path) && uploadFields.length > 0 && (
                  <>
                    <span className="small muted">Send as</span>
                    <select aria-label={"Send " + (path === "{{transcript}}" ? "the transcript" : basename(path)) + " as"} value={fileFields[path] ?? ""} onChange={(event) => {
                      const nextFileFields = { ...fileFields, [path]: event.target.value };
                      setFileFields(nextFileFields);
                      updateDraftingDraft(applicationId, (draft) => ({ ...draft, fileFields: nextFileFields }));
                      setSheet(undefined);
                    }}>
                      <option value="">Choose a field</option>
                      {uploadFields.map((field) => <option key={field.id} value={field.id}>{field.label}</option>)}
                    </select>
                  </>
                )}
              </div>
            ))}
            {files.length > 0 && uploadFields.length === 0 && (
              <p className="small">{partly
                ? "The part the app can read has no place for a file. If a later step asks for one, attach it there."
                : "This form has no place for a file, so the app won't send one."}</p>
            )}
            {view?.selectable_files.length === 0 && <p>No files to attach yet.</p>}
            {unfilled.map((field) => (
              <p key={field.id}>
                <strong>{field.label.replace(/[\s*]+$/, "")}</strong>{" "}
                {/transcript/i.test(field.label) ? (
                  view?.selectable_files.some(({ path }) => path === "{{transcript}}")
                    ? "Tick Transcript above and choose this field."
                    : <><Link to="/profile">Add your transcript in Profile</Link>, then tick it here.</>
                ) : field === letterField && letterDrafted ? (
                  <>Your draft is ready. <Link to="#documents">Read it</Link>, then choose Attach to the form.</>
                ) : (
                  <>Put the file in <Button size="small" onClick={() => {
                    // Coming back from the folder shows what was added.
                    window.addEventListener("focus", () => refreshDraftForPrep(applicationId), { once: true });
                    api.openFolder(applicationId).catch((e: Error) => setError(e.message));
                  }}>this application's folder</Button>, then tick it here.</>
                )}
              </p>
            ))}
            {view?.resume_versions?.filter((version) => view.resume_stale
              || version.version_id !== current.resume?.version_id || !files.includes(savedResume)).map((version) => (
              <Button key={version.version_id} disabled={busy}
                onClick={() => void perform("Saving the résumé PDF…", async (targetId, targetBase) => {
                  const result = await request<DraftView & { attached: string }>("POST", targetBase + "/resume-pdf", {
                    version_id: version.version_id,
                  });
                  const currentFiles = filesRef.current;
                  const nextFiles = currentFiles.includes(result.attached) ? currentFiles : [...currentFiles, result.attached];
                  if (!currentFiles.includes(result.attached)) {
                    updateDraftingDraft(targetId, (draft) => ({ ...draft, files: nextFiles }));
                  }
                  if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
                  setView((previous) => previous && ({
                    ...previous, selectable_files: result.selectable_files, resume_versions: result.resume_versions,
                  }));
                  if (!currentFiles.includes(result.attached)) {
                    setFiles(nextFiles);
                  }
                  setSheet(undefined);
                })}>Attach {versionLabel(version.label)}</Button>
            ))}
            {/* A file sent in the form's résumé field needs no second answer. */}
            {(ownFiles.length > 1 || (ownFiles.length === 1 && shownResume !== ownFiles[0]))
              && !(shownResume && uploadFields.some((field) => field.resume_upload && field.id === fileFields[shownResume])) && (
              <Field label="Which file is the résumé"
                hint={current.resume && !current.resume.marked && resumeMark === undefined ? "Chosen by the app" : undefined}>
                <select value={shownResume} onChange={(event) => {
                  const value = event.target.value;
                  setResumeMark(value);
                  updateDraftingDraft(applicationId, (draft) => ({ ...draft, resumeMark: value }));
                  setSheet(undefined);
                }}>
                  <option value="">No résumé</option>
                  {ownFiles.map((path) => (
                    <option key={path} value={path}>{basename(path)}</option>
                  ))}
                </select>
              </Field>
            )}
            {showResumeChoiceReset && (
              <div style={{ marginTop: 12 }}>
                <p className="small muted" style={{ margin: "0 0 8px" }} role="status">
                  You chose this résumé yourself, so preparing again keeps it.
                </p>
                <Button size="small" disabled={busy || !view?.hash} onClick={() => void letPreparationManageResume()}>
                  Use the tailored one instead
                </Button>
              </div>
            )}
          </Section>
          {/* Sent another way: there is nothing left here to confirm. */}
          {(!past || view?.confirmed) && (
          <Section
            id="confirm"
            title="Check and send"
            note={view?.confirmed ? "Confirmed" : undefined}
          >
            {view?.resume_stale && (
              <div>
                <p role="status">Your résumé changed after its PDF was attached.</p>
                {staleResumeVersion && savedResume && (
                  <Button variant="primary"
                    disabled={busy || !view.hash || conflicts.length > 0 || shownResume !== savedResume}
                    onClick={() => void savePackage(staleSave, { path: savedResume, versionId: staleResumeVersion })}>
                    Attach the current résumé
                  </Button>
                )}
              </div>
            )}
            {letterMissing && (
              <p role="status">
                Your cover letter draft isn't attached. <a href="#documents">Read it</a>, then choose Attach to the form.
              </p>
            )}
            {uniqueBlockers.length > 0 && (
              <div aria-label="Before you can confirm" role="group">
                {questionsLeft.length > 0 && (
                  <p><a href="#needs-input">{questionsLeft.length === 1 ? "1 question" : `${questionsLeft.length} questions`}</a> above {questionsLeft.length === 1 ? "needs" : "need"} your answer first.</p>
                )}
                {otherBlockers.length > 0 && <ul>{otherBlockers.map((blocker) => <li key={blocker}>{blocker}</li>)}</ul>}
              </div>
            )}
            {withheld.length > 0 && (
              <div>
                <p>
                  You’ll need to fill in this form yourself, because it asks for something the app never handles:{" "}
                  {withheld.map((field) => field.label).join(", ")}. If that looks wrong, read the form again.
                </p>
                <Button disabled={!view?.saved_url || busy} onClick={readForm}>Read the form again</Button>
              </div>
            )}
            {/* What the package holds and where it goes: folded, one click away. */}
            <PackageDetails
              hash={view?.hash?.slice(0, 12)}
              preview={current.resume?.path && current.resume.path !== "{{transcript}}" && /\.pdf$/i.test(current.resume.path) && (
                <Suspense fallback={<p className="muted">Loading résumé preview…</p>}>
                  <PdfView url={api.previewUrl(applicationId, current.resume.path)} />
                </Suspense>
              )}
            >
              {appHeading && <p><strong>{appHeading}</strong></p>}
              <p style={{ overflowWrap: "anywhere" }}>Destination {current.url}</p>
              {formActions.map((action) => <p key={action} style={{ overflowWrap: "anywhere" }}>Form action {action}</p>)}
              {current.submit_url && (
                <p style={{ overflowWrap: "anywhere" }}>Greenhouse submission destination {current.submit_url}</p>
              )}
              <p>{"Résumé: " + (current.resume?.name ?? "none") +
                (current.resume?.label ? " (Studio version " + current.resume.label + ")" : "")}</p>
            </PackageDetails>
            {!view?.confirmed && upFront.map((warning) => <p key={warning} className="small">{warning}</p>)}
            <div className="row">
            {dirty && <Button disabled={busy || !view?.hash || conflicts.length > 0} onClick={() => void savePackage(staleSave)}>Save changes</Button>}
            {!view?.confirmed && <Button variant="primary" disabled={busy || dirty || conflicts.length > 0 || uniqueBlockers.length > 0 || !view?.hash || view.valid === false}
              onClick={() => {
                const confirmBinding = view!.hash;
                void perform("Confirming package…", async (targetId, targetBase) => {
                  show(await request<DraftView>("POST", targetBase + "/confirm", { binding: confirmBinding }), targetId);
                });
              }}>Confirm: this is what I want to send</Button>}
            {view?.confirmed && !submitted && <Button disabled={busy || dirty || conflicts.length > 0 || view.valid === false}
              onClick={() => void perform("Opening copy sheet…", async (targetId, targetBase) => {
                const nextSheet = await request<CopySheet>("GET", targetBase + "/copy-sheet");
                if (mountedRef.current && activeAppIdRef.current === targetId) setSheet(nextSheet);
              })}>I’ll fill it in myself</Button>}
            </div>
          </Section>
          )}
          {((approved && !withheld.length && !submitted) || browser?.message) && <Card title="Fill in and submit">
            {browser?.step && <p>{"Step " + browser.step.current + " of " + browser.step.count}</p>}
            {browser?.message && <p role="status">{browser.message}</p>}
            {browser?.notes?.map((note) => <p key={note}>{note}</p>)}
            {!!browser?.differences?.length && <ul>{browser.differences.map((item, index) => (
              <li key={index}><strong>{item.field}</strong> {item.detail}</li>
            ))}</ul>}
            <div className="row">
              {approved && !withheld.length && !submitted && (
                <Button variant={["ready", "submitted", "manual_submit", "student_control"].includes(browser?.state ?? "") ? "secondary" : "primary"} disabled={busy || browser?.state === "submitted"}
                  onClick={() => void perform("Opening the application browser…", (targetId, targetBase) => browserAction("start", targetId, targetBase))}>
                  Open and fill in the form
                </Button>
              )}
              {approved && browser?.binding === view.hash &&
                ["blocked", "handoff", "cookies", "captcha"].includes(browser.state) && (
                  <Button disabled={busy} onClick={() => void perform("Comparing the form…", (targetId, targetBase) => browserAction("recheck", targetId, targetBase))}>
                    Check the form again
                  </Button>
                )}
              {approved && browser?.binding === view.hash && browser.state === "ready" && (
                <Button disabled={busy} variant="primary"
                  onClick={() => void perform("Submitting the confirmed package…", (targetId, targetBase) => browserAction("submit", targetId, targetBase))}>
                  Submit application
                </Button>
              )}
              {browser?.binding === view.hash && browser.state === "student_control" && (
                <Button variant="primary" disabled={busy} onClick={() => void perform("Recording receipt…", (targetId, targetBase) => browserAction("record", targetId, targetBase))}>
                  The site received my application
                </Button>
              )}
              {browser && browser.state !== "closed" && <Button disabled={busy}
                onClick={() => void perform("Closing the application browser…", (targetId, targetBase) => browserAction("close", targetId, targetBase))}>
                Close the browser
              </Button>}
            </div>
          </Card>}
        </>
      )}
      {sheet && (
        <Card title="Your answers to copy">
          <a href={sheet.url} target="_blank" rel="noreferrer">Open the application form</a>
          <dl>{sheet.answers.map((item) => (
            <Fragment key={item.id}><dt>{item.label}</dt><dd style={{ whiteSpace: "pre-wrap" }}>{item.answer || "Leave blank"}</dd></Fragment>
          ))}</dl>
          {sheet.files.length > 0 && <ul>{sheet.files.map((file) => <li key={file.path}>
            {file.path === "{{transcript}}" ? <a href={base + "/transcript"}>Download transcript</a> : file.name}
          </li>)}</ul>}
          <label><input type="checkbox" checked={sent} onChange={(event) => setSent(event.target.checked)} />
            I submitted this application myself
          </label>
          <Button disabled={!sent || busy} onClick={() => {
            const sheetHash = sheet.hash;
            const sheetSent = sent;
            void perform("Recording submission…", async (targetId, targetBase) => {
              await request("POST", targetBase + "/record", { binding: sheetHash, sent: sheetSent });
              if (!mountedRef.current || activeAppIdRef.current !== targetId) return;
              setNotice("Manual submission recorded.");
              onApplicationChange?.();
              setSheet(undefined);
              setSent(false);
            });
          }}>Save what I sent</Button>
        </Card>
      )}
      <details className="more-tools">
        <summary>Do a step by hand</summary>
      {!letterField && !letterDrafted && !writing && (
        <p><Link to="#documents" onClick={() => setWriting(true)}>Write a cover letter or other document</Link></p>
      )}
      <TailoredResume applicationId={applicationId} endpoint={base + "/tailoring"} model={connected ? aiLabel : ""} onSaved={() => {
        onApplicationChange?.();
        const targetId = applicationId;
        request<DraftView>("GET", base + "?refresh=1").then((updated) => {
          if (mountedRef.current && activeAppIdRef.current === targetId) {
            setView((previous) => previous && ({ ...previous, resume_versions: updated.resume_versions }));
          }
        }, (reason: Error) => {
          if (mountedRef.current && activeAppIdRef.current === targetId) setError(reason.message);
        });
      }} />
      <Section key={current ? "read" : "unread"} id="form" title="Application form" note={current ? "Read" : "Not read yet"} done>
        {view?.saved_url ? <p style={{ overflowWrap: "anywhere" }}>{view.saved_url}</p>
          : <p>Add the form’s link under Details first.</p>}
        <div className="row" style={{ flexWrap: "wrap" }}>
          <Button disabled={!view?.saved_url || busy} onClick={readForm}>{current ? "Read it again" : "Read the form"}</Button>
          <Button disabled={!view?.saved_url || busy} onClick={() => void perform("Opening the application browser…", async (targetId, targetBase) => {
            const result = await request<BrowserRun>("POST", targetBase + "/browser/open");
            if (mountedRef.current && activeAppIdRef.current === targetId) setBrowser(result);
          })}>Open to sign in</Button>
        </div>
        {browser?.state === "sign_in" && <>
          <p role="status">{browser.message ?? "Sign in yourself in the application browser if the site asks."}</p>
          <Button disabled={busy} onClick={() => {
            const scanUrl = view!.saved_url;
            void perform("Scanning the open form…", async (targetId, targetBase) => {
              show(await request<DraftView>("POST", targetBase + "/scan", { url: scanUrl, browser: true }), targetId);
            });
          }}>Scan the open form</Button>
        </>}
      </Section>
      </details>
    </div>
  );
}
