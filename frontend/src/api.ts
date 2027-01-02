// Typed client for the local server. Every request carries the session cookie
// automatically (same origin); writes also send the header the server requires.

export type Kind = "section" | "entry" | "bullet";

export interface Section {
  id: string;
  label: string;
  path: string;
  error: string | null;
}

export interface ToolStatus {
  name: string;
  status: "ok" | "stale" | "error";
  detail: string[];
}

export interface WorkspaceStatus {
  root: string;
  version: string;
  status: "current" | "stale" | "error";
  findings: string[];
  tools: ToolStatus[];
}

export interface WorkspaceSettings {
  agent_files: boolean;
}

export interface DiagnosticsStatus {
  enabled: boolean;
  retention_days: number;
  cap_mb: number;
  total_bytes: number;
  application_count: number;
}

export interface DiagnosticsCleared extends DiagnosticsStatus {
  cleared_apps: number;
  cleared_bytes: number;
}

export interface ApplicationDiagnosticsReport {
  application_id: string;
  enabled: boolean;
  event_count: number;
  markdown: string;
}

/** The one daily collection task: on for this workspace, or the other workspace it runs for. */
export interface DailyCollection {
  enabled: boolean;
  other_workspace: string | null;
}

export interface Evidence {
  id: string;
  title: string;
  body: string;
  source_path: string | null;
}

export interface Variant {
  id: string;
  text: string;
  source: "manual" | "ai";
  request_id: string | null;
}

export interface Bullet {
  id: string;
  text: string;
  library_text: string;
  override_text: string | null;
  variant_id: string | null;
  raw_typst: string | null;
  keep_wording?: boolean;
  hidden: boolean;
  variants: Variant[];
  evidence: Evidence[];
}

export interface Entry {
  id: string;
  kind: string;
  title: string;
  url: string | null;
  tech: string;
  details: string;
  subtitle: string;
  location: string;
  dates: string;
  note: string;
  /** What the student did themselves, apart from the team's result. */
  contribution?: string;
  hidden: boolean;
  evidence: Evidence[];
  bullets: Bullet[];
}

export interface ResumeSection {
  id: string;
  title: string;
  kind: string;
  hidden: boolean;
  entries: Entry[];
}

export interface Contact {
  text: string;
  url: string | null;
}

export interface SkillLine {
  label: string;
  value: string;
}

export interface Settings {
  font_size: number;
  spacing: number;
  margin: number;
}

/** An application that links to a resume version. */
export interface ResumeUse {
  application_id: string;
  title: string;
  status: Status;
  path: string;
  open: boolean;
}

export interface Version {
  id: string;
  resume_id: string;
  resume_name: string;
  archived: boolean;
  posting_text: string;
  /** The preserved file this résumé was imported from, if any. */
  source_name?: string | null;
  name: string;
  pinned: boolean;
  template: string;
  settings: Settings;
  header: { name: string; contact: Contact[] };
  skills: SkillLine[];
  updated_at: string;
  sections: ResumeSection[];
  used_by: ResumeUse[];
  versions: { id: string; name: string; used_by: number }[];
}

export interface Box {
  page: number;
  x: number;
  top: number;
  bottom: number;
}

export interface Preview {
  pages: number;
  fill: number;
  page_width: number;
  page_height: number;
  boxes: Record<string, Box>;
  warnings: string[];
  pdf_base64: string;
}

export interface Finding {
  level: "ok" | "warning" | "error";
  code: string;
  message: string;
}

export interface Checks {
  parse: { result: "ok" | "warning" | "error"; pages: number; findings: Finding[] };
  keywords: {
    covered: number;
    missing: number;
    terms: { term: string; count: number; covered: boolean; evidence: { id: string; title: string }[] }[];
  };
}

export interface ResumeImport {
  version_id: string;
  method: "latex" | "ai" | "local";
  notes: string[];
  omitted: string[];
}

export interface ResumeSummary {
  id: string;
  name: string;
  source_name?: string | null;
  archived: boolean;
  created_at: string;
  updated_at: string;
  versions: {
    id: string;
    name: string;
    template: string;
    updated_at: string;
    pinned: boolean;
    used_by: ResumeUse[];
  }[];
}

/** A saved file or link attached to one project, and whether its text can be cited. */
export interface ProjectSource {
  id: string;
  label: string;
  path: string;
  link: boolean;
  readable: boolean;
  reason: string;
  passages: number;
}

export type BulletAction = "improve" | "shorten" | "role" | "ask" | "chat";

/** One assistant edit of one bullet: a working revision with its source, Compare and Undo. */
export interface BulletEdit {
  id: string;
  version_id: string;
  bullet_id: string;
  action: BulletAction;
  label: string;
  request: string;
  before_text: string;
  after_text: string;
  comment: string;
  source: (Evidence & { quote: string | null }) | null;
  created_at: string;
  undone: boolean;
  can_undo: boolean;
}

export interface AssistantEditResult {
  status: "applied" | "unchanged" | "stale" | "needs_source" | "refused";
  message: string;
  edit?: BulletEdit;
  suggestion?: string;
  unreadable: { id: string; label: string; reason: string }[];
  version?: Version;
}

/** One logged edit of a conversation turn, and what it is now. */
export interface ChatChange {
  id: string;
  op: "rewrite" | "hide" | "show" | "add" | string;
  target: string;
  label: string;
  /**
   * Wording for a rewrite; for hide and show, whether the item was hidden. For add, after is the
   * library wording of an added bullet, or how many library bullets came with an added entry.
   */
  before: string | boolean | null;
  after: string | boolean | number | null;
  /** What an edit other than wording changed, in words. */
  detail?: string | null;
  why: string;
  sources: string[];
  status: "applied" | "undone" | "changed" | "not_applied";
  reason: string;
}

export interface ChatTurn {
  id: string;
  created_at: string;
  request: string;
  reply: string;
  notes: string[];
  /** Google's suggestions for what a Gemini model searched, as HTML. */
  search_suggestions?: string[];
  changes: ChatChange[];
  can_undo: boolean;
}

export interface ChatConversation {
  version_id: string;
  /** Why this version is kept as it is: edits then go to a new working version. */
  protected: "pinned" | "submitted" | null;
  turns: ChatTurn[];
  can_undo: boolean;
}

export interface ChatTurnResult {
  version_id: string;
  turn: ChatTurn;
  conversation: ChatConversation;
  version: Version;
}

export interface ChatUndoResult {
  undone: string[];
  skipped: string[];
  conversation: ChatConversation;
  version: Version;
}

export interface HandoffRequest {
  request_path: string;
  request_id: string;
  section: string | null;
  status: string;
  created_at: string | null;
  imported_variants: number;
}

export type Status =
  | "not-started"
  | "in-progress"
  | "submitted"
  | "interview"
  | "offered"
  | "rejected"
  | "withdrawn";

export interface Deadline {
  date: string;
  time: string | null;
  time_zone: string | null;
  source: "student" | "verified" | "stated";
}

export interface AgentRequest {
  request_id: string;
  path: string;
  artifact_type: string;
  request_text: string;
  target: { kind: string; section?: string; version?: string; [key: string]: unknown };
  links: { kind: string; id: string }[];
  created_at: string | null;
  response_status: string;
  response_errors: string[];
  artifacts: string[];
}

export type PreparationStatus =
  | "running"
  | "waiting_for_student"
  | "paused"
  | "failed"
  | "interrupted"
  | "cancelled"
  | "ready_for_review";

export type FailureReason =
  | "provider_error"
  | "usage_limit"
  | "sign_in_expired"
  | "disconnected"
  | "bad_source"
  | "empty_result"
  | "workspace_error"
  | "needs_sign_in"
  | "human_check"
  | "needs_code"
  | "call_limit";

export type FailureAction = "retry" | "continue" | "reconnect" | "open_workspace" | "fill_myself" | "edit_source";

/** A shared backend failure: why it stopped, what to say, and what the student can do next. */
export interface Failure {
  reason: FailureReason | "no_provider";
  message: string;
  actions: FailureAction[];
  retry_after: number | null;
}

const FAILURE_DEFAULTS: Record<string, { message: string; actions: FailureAction[] }> = {
  provider_error: {
    message: "The AI service couldn't finish the request. Try again shortly.",
    actions: ["retry", "open_workspace"],
  },
  usage_limit: {
    message: "The AI usage limit was reached. Try again when usage resets.",
    actions: ["retry", "open_workspace"],
  },
  sign_in_expired: {
    message: "The AI sign-in expired or was refused. Reconnect your account.",
    actions: ["reconnect", "open_workspace"],
  },
  disconnected: {
    message: "AI isn't connected. Connect ChatGPT or an API key to continue.",
    actions: ["reconnect", "open_workspace"],
  },
  bad_source: {
    message: "The page couldn't be read. Check the link, or fill it in yourself.",
    actions: ["edit_source", "fill_myself", "retry"],
  },
  empty_result: {
    message: "The check succeeded but returned no results.",
    actions: ["edit_source", "retry"],
  },
  workspace_error: {
    message: "This workspace step couldn't finish.",
    actions: ["open_workspace", "retry"],
  },
  needs_sign_in: {
    message: "The site asks you to sign in or create an account. Sign in yourself in the browser window the app opened, then select Continue.",
    actions: ["continue", "fill_myself"],
  },
  human_check: {
    message: "The site shows a check that only a person can pass. Complete it in the browser window the app opened, then select Continue.",
    actions: ["continue", "fill_myself"],
  },
  needs_code: {
    message: "The site sent a code to you. Enter it yourself in the browser window the app opened, then select Continue.",
    actions: ["continue", "fill_myself"],
  },
  call_limit: {
    message: "The app used its AI calls on this application. Select Continue to allow more.",
    actions: ["continue", "fill_myself"],
  },
};

const FAILURE_ACTIONS: FailureAction[] = [
  "retry",
  "continue",
  "reconnect",
  "open_workspace",
  "fill_myself",
  "edit_source",
];

/**
 * Normalize a backend failure (or a legacy string error) into the shared shape.
 * Missing actions fall back to the backend defaults for the reason, so older
 * paused records without `actions`/`retry_after` still render their actions.
 */
export function normalizeFailure(raw: unknown): Failure | null {
  if (raw == null) return null;
  if (typeof raw === "string") {
    return raw
      ? { reason: "workspace_error", message: raw, actions: [...FAILURE_DEFAULTS.workspace_error.actions], retry_after: null }
      : null;
  }
  if (typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  const reason = typeof record.reason === "string" && record.reason ? record.reason : "workspace_error";
  const canonical = reason === "no_provider" ? "disconnected" : reason;
  const defaults = FAILURE_DEFAULTS[canonical] ?? FAILURE_DEFAULTS.workspace_error;
  const rawActions = record.actions;
  const actions = Array.isArray(rawActions)
    ? rawActions.filter((a): a is FailureAction => typeof a === "string" && FAILURE_ACTIONS.includes(a as FailureAction))
    : [];
  const retryAfter = record.retry_after;
  return {
    reason: reason as Failure["reason"],
    message: typeof record.message === "string" && record.message ? record.message : defaults.message,
    actions: actions.length ? actions : [...defaults.actions],
    retry_after: typeof retryAfter === "number" && Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null,
  };
}

/** What the app read of an application's form: its steps and fields in plain terms. */
export interface FormMapField {
  label: string;
  /** "checkbox_group" for a "select all that apply" question, with the form's own options. */
  type: string;
  required: boolean;
  options: string[];
  multiple?: boolean;
  description: string;
  max_length: number | null;
  max_words: number | null;
  upload: "resume" | "cover_letter" | "transcript" | "portfolio" | "other" | null;
  consent: boolean;
}

export interface FormMapStep {
  index: number;
  title: string | null;
  reached_by: { action: string; label: string } | null;
  fields: FormMapField[];
}

export interface FormMap {
  map_id: string;
  status: "complete" | "partial";
  stopped: { reason: string; message: string } | null;
  listing_url: string;
  form_url: string;
  route: { action: string; label: string }[];
  saves_each_step: boolean;
  final_submit: { label: string; step: number } | null;
  autofill: { offered: boolean; uploaded: boolean; fields: string[] } | null;
  listing: { title?: string | null; location?: string | null; pay?: string | null; deadline?: string | null };
  model_calls: number;
  updated_at: string;
  steps: FormMapStep[];
}

export interface FormMapView {
  map: FormMap | null;
}

export type PreparationStepStatus =
  | "pending"
  | "running"
  | "done"
  | "skipped"
  | "blocked"
  | "paused"
  | "failed"
  | "stale";

export interface PreparationStep {
  id: string;
  title: string;
  ai: boolean;
  status: PreparationStepStatus;
  message: string;
  needs_review: boolean;
  produced: Record<string, unknown>;
  input_revision?: Record<string, unknown> | null;
  failure?: Failure | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface PreparationBlocker {
  id: string;
  kind: "question" | "resume";
  field_id: string | null;
  label: string;
  message: string;
  resolved: boolean;
  resolution: null | "answered" | "do_myself";
  options?: { label: string }[];
}

export interface PreparationPaused extends Failure {
  steps: string[];
}

export interface PreparationError extends Failure {
  step?: string;
}

/** Work left when the job is read again: finishing it goes through the existing Retry route. */
export interface PreparationResume {
  available: boolean;
  steps: string[];
  count: number;
  paid_calls_expected: number;
  reason: string | null;
}

export interface PreparationLinks {
  resume_version: { version_id: string; label?: string | null } | null;
  resume_pdf: string | null;
  document: { title?: string | null; origin?: string | null } | null;
  package_hash: string | null;
  answers: number;
  unscanned: boolean;
}

export interface PreparationSuggestion {
  step: string;
  title?: string;
  text?: string;
  proposal?: Record<string, unknown>;
}

export interface PreparationJob {
  job_id: string;
  application_id: string;
  status: PreparationStatus;
  active: boolean;
  cancel_requested: boolean;
  trigger: "automatic" | "student";
  run_trigger?: "automatic" | "student" | "retry" | "answer" | "resume_choice";
  created_at: string;
  updated_at: string;
  based_on: {
    application_updated_at: string;
    posting_sha256: string | null;
    package_hash: string | null;
  };
  ai: { source: AiConnection; model: string } | null;
  resume_choice?: { version_id: string | null; do_myself?: boolean } | null;
  paused: PreparationPaused | null;
  error: PreparationError | null;
  resume?: PreparationResume | null;
  progress: { done: number; total: number };
  steps: PreparationStep[];
  blockers: PreparationBlocker[];
  questions: PreparationBlocker[];
  missing_files?: string[];
  suggestions?: PreparationSuggestion[];
  links: PreparationLinks;
}

export interface PreparationView {
  job: PreparationJob | null;
  auto_prepare: boolean;
  ai_connected: boolean;
}

export interface PreparationSummary {
  job_id: string;
  status: PreparationStatus;
  progress: { done: number; total: number };
  questions: number;
  /** Required uploads that still have no file. */
  files?: number;
  /** Confirmed, so filling in the form is what's left. */
  confirmed?: boolean;
  updated_at: string;
}

export interface PreparationSettings {
  auto_prepare: boolean;
}

export interface DraftingFieldOption {
  value: string;
  label: string;
  disabled: boolean;
}

export interface DraftingFormField {
  /** The upload the résumé goes to. */
  resume_upload?: boolean;
  id: string;
  identity?: string;
  descriptor?: string;
  label: string;
  action: string;
  kind: string;
  options: DraftingFieldOption[];
  multiple: boolean;
  required: boolean;
  hidden: boolean;
  offscreen: boolean;
  disabled: boolean;
  voluntary: boolean;
  never_held: boolean;
  attestation: boolean;
  max_length: number | null;
  max_words?: number | null;
  step?: number | null;
  student_only?: boolean;
  agreement?: boolean;
  private: string | null;
  labelled_by_ai?: boolean;
  /** One box of a "select all that apply" group: the form's own question, labels and order. */
  group?: DraftingCheckboxGroup;
  /** This box's own option label, without the group's question. */
  choice?: string;
  /** The key of the group whose "Other" choice this text box belongs to. */
  group_other?: string;
}

export interface DraftingCheckboxGroup {
  key: string;
  question: string;
  options: string[];
  multiple: boolean;
  position: number;
}

export interface DraftingAttachment {
  path: string;
  name: string;
  sha256: string;
}

export interface DraftingResumeMark {
  path: string | null;
  name?: string;
  version_id?: string;
  label?: string;
  marked: boolean;
}

export interface DraftingPackage {
  url: string;
  fields: DraftingFormField[];
  answers: Record<string, string>;
  files: DraftingAttachment[];
  uploads?: Record<string, string[]>;
  resume?: DraftingResumeMark | null;
  student_resume_choice?: boolean;
  submit_url?: string;
  warnings: string[];
}

export interface DraftingRecoveryItem {
  field_id: string;
  identity: string;
  label: string;
  kind: string;
  value: string;
  /** The words of a chosen option, when the value is the site's own ID. */
  shown?: string;
  reason: string;
  target_field_id: string | null;
  target_identity?: string | null;
  scanned_at: string;
}

export interface DraftingView {
  title?: string;
  saved_url: string | null;
  hash: string | null;
  confirmed: boolean;
  valid?: boolean;
  resume_stale?: boolean;
  package: DraftingPackage | null;
  selectable_files: { path: string }[];
  resume_versions?: { version_id: string; label: string }[];
  recovery?: DraftingRecoveryItem[];
  /** Questions that ask for a reusable profile fact (field id → fact key). */
  /** Answers Profile holds for questions nobody has answered or cleared. */
  known_answers?: Record<string, string>;
  reusable_keys?: Record<string, string>;
  /** What each saved detail puts in its field (field id → text). */
  private_values?: Record<string, string>;
  /** Fields asking for a detail that isn't saved in Profile. */
  unsaved_details?: string[];
}

/** The one readiness result the page's counts, links and final check share (F4). */
export interface ReadinessIssue {
  key: string;
  severity: "blocking" | "caution" | "info";
  message: string;
  action: string;
  field: string | null;
  file: string | null;
}

export interface Application {
  application_id: string;
  title: string;
  path: string;
  opportunity_id: string | null;
  opportunity: { id: string; title: string; organization: string | null; link: string | null } | null;
  link: string | null;
  posting: { text: string; kind: "excerpt" | "full"; copied_at: string } | null;
  status: Status;
  history: { status: Status; on: string; interview_on: string | null; note: string | null }[];
  interview_on: string | null;
  has_recorded_submission?: boolean;
  deadline: Deadline | null;
  effective_deadline: Deadline | null;
  next_action: { text: string; date: string | null } | null;
  resume: { version_id: string; label: string; deleted: boolean } | null;
  archived: boolean;
  open: boolean;
  notes: string[];
  updated_at: string;
  preparation?: PreparationSummary | null;
}

export interface AppFile {
  path: string;
  source: "folder" | "drafts" | "revisions";
  request: string | null;
  kind: "pdf" | "markdown" | "text" | "word" | "other";
  bytes: number;
}

export interface Submission {
  method?: "manual" | "student" | "automated";
  confirmation_source?: "student";
  interrupted?: boolean;
  folder: string;
  path: string;
  submission_id?: string;
  submitted_on?: string;
  recorded_at?: string;
  note?: string | null;
  corrects?: string | null;
  resume?: { kind: "studio" | "file"; label?: string; version_id?: string; file: string; structure: string } | null;
  files?: { name: string; sha256: string; bytes: number; from: string }[];
  problems: string[];
}

export type RecallMaterial =
  | { kind: "outline"; sections: { title: string; entries: string[] }[] }
  | { kind: "lines"; lines: string[]; corrected: boolean };

/** The AI connections, in the order the app prefers them (as in agent/connections.py). */
export const AI_CONNECTIONS = ["chatgpt", "api_key", "claude", "gemini"] as const;
export type AiConnection = (typeof AI_CONNECTIONS)[number];
/** Which connections can be used now. One that's missing isn't connected. */
export type AiConnected = Partial<Record<AiConnection, boolean>>;
export const connectionNames: Record<AiConnection, string> = {
  chatgpt: "ChatGPT",
  api_key: "OpenAI API key",
  claude: "Claude API key",
  gemini: "Gemini API key",
};
/** Who receives what a connection sends. */
export const connectionServices: Record<AiConnection, string> = {
  chatgpt: "OpenAI",
  api_key: "OpenAI",
  claude: "Anthropic (Claude)",
  gemini: "Google (Gemini)",
};
export const hasConnection = (settings: AiConnected | null | undefined) =>
  AI_CONNECTIONS.some((name) => settings?.[name]);
export interface PracticeMaterial {
  binding: string;
  lines: { line: number; text: string; entry: string }[];
}
export interface PracticeTurn {
  line: number;
  question: string;
  answer: string;
}
export interface PracticeStep {
  source: AiConnection;
  model: string;
  binding: string;
  line: number | null;
  walkthrough: string;
  turns: PracticeTurn[];
  action: "question" | "finish";
}
export type PracticeResult =
  | { kind: "question"; line: number; question: string }
  | { kind: "debrief"; items: { line: number; note_target: string; quote: string; observation: string; practice: string }[] };
export type PracticeNoteKind = "original" | "later" | "gap";
type PracticeNoteContent = { kind: PracticeNoteKind; text: string; resolved: boolean };
export type PracticeNote = PracticeNoteContent & { id: string; revision: number; target: string | null };
export type PracticeNotes = {
  targets: { id: string; label: string }[];
  notes: PracticeNote[];
};
export type PracticeNoteChange =
  | (PracticeNoteContent & { action: "create"; target: string; consent: true })
  | (PracticeNoteContent & { action: "edit"; id: string; revision: number })
  | { action: "delete"; id: string; revision: number };

export interface FullApplication extends Application {
  requests: AgentRequest[];
  request_problems: { path: string; error: string }[];
  files: AppFile[];
  submissions: Submission[];
  suggested_action: string;
}

export interface SubmissionBody {
  on?: string;
  note?: string;
  files: string[];
  answers: { prompt: string; text: string }[];
  version_id?: string;
  resume_file?: string;
  resume_lines?: string[];
  corrects?: string;
}

export interface WordDiff {
  change: "same" | "added" | "removed";
  text: string;
}

export interface WordingRow {
  index: number;
  problem?: string;
  key: string;
  bullet_id: string;
  entry: string | null;
  based_on: string;
  current: string | null;
  in_version: boolean;
  conflict: boolean;
  proposed: string;
  diff: WordDiff[];
  evidence: { id: string; title: string; body: string }[];
  unknown_evidence: string[];
  no_evidence: boolean;
  pages_if_used: number | null;
  decision: { choice: "use" | "keep" | "reject" } | null;
}

export interface WordingReview {
  request_path: string;
  version_id: string;
  version: string;
  resume_name: string;
  section: string | null;
  pages_now: number;
  rows: WordingRow[];
}

export interface DocumentRef {
  ref: string;
  kind: "studio" | "pdf" | "markdown" | "text" | "word";
  name: string;
  source?: string;
}

export type ChangeRow =
  | { change: "same"; lines: number; text: string[] }
  | { change: "changed"; old: string; new: string; words: WordDiff[] }
  | { change: "removed"; old: string }
  | { change: "added"; new: string };

export interface ReviewComment {
  index: number;
  key: string;
  quote: string;
  kind: string;
  comment: string;
  suggestion: string | null;
  state: "current" | "outdated" | "not-found";
  decision: { choice: string; revision?: string } | null;
  accept: "revision" | "copy" | "choose" | null;
  bullet_id?: string;
  proposed?: string;
}

export interface DocumentReview {
  document: DocumentRef & { readable: boolean };
  text: string | null;
  unreadable?: string;
  compare_options: DocumentRef[];
  changes: { with: string; rows: ChangeRow[] } | null;
  checks: Finding[];
  requests: { path: string; created_at: string | null; response_status: string; request_text: string }[];
  request_path?: string;
  revision?: string;
  comments: ReviewComment[];
  comment_problems: string[];
}

export interface ApplicationList {
  applications: Application[];
  problems: { path: string; error: string }[];
  duplicates: { application_id: string; paths: string[] }[];
  folders: string[];
  statuses: Status[];
}

export interface ForgetPlan {
  title: string;
  folder: string;
  files: string[];
  submissions: string[];
  requests: string[];
  kept_requests: string[];
  resume_kept: string | null;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function request<T>(method: "GET" | "POST", path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = {};
  const file = body instanceof Blob; // a file's bytes are sent as they are
  if (method !== "GET") {
    headers["Content-Type"] = file ? "application/octet-stream" : "application/json";
    headers["X-Student-Workspace"] = "1"; // required by the server for every write
  }
  const response = await fetch(path, {
    method,
    headers,
    body: method === "GET" ? undefined : file ? body : JSON.stringify(body ?? {}),
    credentials: "same-origin",
    signal,
  }).catch((reason: Error) => {
    // The browser's own words for this are "Failed to fetch".
    throw reason instanceof TypeError ? new Error("The app isn't responding. Try again; if it keeps happening, close and reopen Student Workspace.") : reason;
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    let data = {} as { detail?: unknown };
    try {
      data = await response.json();
      if (typeof data.detail === "string") message = data.detail;
    } catch {
      // not JSON: keep the status line
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

const app = (id: string, rest = "") => `/api/applications/${encodeURIComponent(id)}${rest}`;
const studio = (path: string) => `/api/studio${path}`;
const v = (id: string, rest = "") => studio(`/versions/${encodeURIComponent(id)}${rest}`);

export const api = {
  sections: () => request<Section[]>("GET", "/api/sections"),
  workspace: () => request<WorkspaceStatus>("GET", "/api/workspace"),
  workspaceSettings: () => request<WorkspaceSettings>("GET", "/api/workspace/settings"),
  setUpAgentFiles: () => request<WorkspaceSettings>("POST", "/api/workspace/agent-files", {}),
  diagnostics: () => request<DiagnosticsStatus>("GET", "/api/workspace/diagnostics"),
  setDiagnostics: (enabled: boolean) =>
    request<DiagnosticsStatus>("POST", "/api/workspace/diagnostics", { enabled }),
  clearDiagnostics: () => request<DiagnosticsCleared>("POST", "/api/workspace/diagnostics/clear", {}),
  applicationDiagnosticsReport: (id: string) =>
    request<ApplicationDiagnosticsReport>("GET", app(id, "/diagnostics/report")),
  dailyCollection: () => request<DailyCollection>("GET", "/api/tools/opportunity-discovery/daily-collection"),
  setDailyCollection: (enabled: boolean) =>
    request<DailyCollection>("POST", "/api/tools/opportunity-discovery/daily-collection", { enabled }),

  applications: (forHome = false) => request<ApplicationList>("GET", forHome ? "/api/applications?for_home=true" : "/api/applications"),
  application: (id: string) => request<FullApplication>("GET", app(id)),
  startApplication: (body: {
    title?: string;
    link?: string;
    opportunity_id?: string;
    folder?: string;
    applied_on?: string;
  }) => request<FullApplication>("POST", "/api/applications", body),
  addFolder: (body: { folder: string; title?: string; link?: string; opportunity_id?: string }) =>
    request<FullApplication>("POST", "/api/applications/add-folder", body),
  keepDuplicate: (path: string) => request<FullApplication>("POST", "/api/applications/keep-duplicate", { path }),
  setStatus: (id: string, body: { status: string; on?: string; interview_on?: string; note?: string }) =>
    request<FullApplication>("POST", app(id, "/status"), body),
  setDetails: (
    id: string,
    body: {
      title?: string;
      link?: string | null;
      deadline?: { date: string; time: string | null; time_zone: string | null } | null;
      next_action?: { text: string; date: string | null } | null;
    },
  ) => request<FullApplication>("POST", app(id, "/details"), body),
  setApplicationPosting: (id: string, text: string) => request<FullApplication>("POST", app(id, "/posting"), { text }),
  linkOpportunity: (id: string, opportunity_id: string | null) =>
    request<FullApplication>("POST", app(id, "/opportunity"), { opportunity_id }),
  linkResume: (id: string, version_id: string | null, expected_version_id?: string | null) =>
    request<FullApplication>("POST", app(id, "/resume"), { version_id, expected_version_id }),
  archiveApplication: (id: string, archived: boolean) =>
    request<FullApplication>("POST", app(id, "/archive"), { archived }),
  requestForApplication: (id: string, body: { artifact_type: string; request_text: string; references: string[] }) =>
    request<FullApplication>("POST", app(id, "/requests"), body),
  previewText: (id: string, path: string) =>
    request<{ kind: string; path: string; text: string }>("GET", app(id, `/preview?path=${encodeURIComponent(path)}`)),
  previewUrl: (id: string, path: string) => app(id, `/preview?path=${encodeURIComponent(path)}`),
  openFolder: (id: string) => request<{ opened: string }>("POST", app(id, "/open-folder")),
  recordSubmission: (id: string, body: SubmissionBody) => request<FullApplication>("POST", app(id, "/submissions"), body),
  submissionFileUrl: (id: string, folder: string, name: string) =>
    app(id, `/submissions/${encodeURIComponent(folder)}/${encodeURIComponent(name)}`),
  recallMaterial: (id: string, submissionId: string, signal: AbortSignal) =>
    request<RecallMaterial>("GET", app(id, `/interview-prep/${encodeURIComponent(submissionId)}`), undefined, signal),
  practiceSettings: (signal: AbortSignal) =>
    request<AiConnected>("GET", "/api/ai/settings", undefined, signal),
  practiceMaterial: (id: string, submissionId: string, signal: AbortSignal) =>
    request<PracticeMaterial>("GET", app(id, "/interview-prep/" + encodeURIComponent(submissionId) + "/guided"), undefined, signal),
  practiceStep: (id: string, submissionId: string, body: PracticeStep, signal: AbortSignal) =>
    request<PracticeResult>("POST", app(id, "/interview-prep/" + encodeURIComponent(submissionId) + "/guided"), body, signal),
  practiceNotes: (id: string, submissionId: string, signal: AbortSignal) =>
    request<PracticeNotes>("GET", app(id, "/interview-prep/" + encodeURIComponent(submissionId) + "/notes"), undefined, signal),
  changePracticeNote: (id: string, submissionId: string, body: PracticeNoteChange, signal: AbortSignal) =>
    request<{ saved: boolean }>("POST", app(id, "/interview-prep/" + encodeURIComponent(submissionId) + "/notes"), body, signal),

  extractedLines: (id: string, path: string) =>
    request<{ lines: string[] }>("GET", app(id, `/extracted-lines?path=${encodeURIComponent(path)}`)),
  documents: (id: string) => request<DocumentRef[]>("GET", app(id, "/documents")),
  documentReview: (
    id: string,
    params: { document: string; compare_with?: string; request_path?: string; words?: number; characters?: number },
  ) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== "") query.set(key, String(value));
    return request<DocumentReview>("GET", app(id, `/review?${query}`));
  },
  requestReview: (id: string, document: string, request_text: string) =>
    request<{ request_path: string }>("POST", app(id, "/review/request"), { document, request_text }),
  chooseComment: (id: string, body: { document: string; request_path: string; key: string; choice: string }) =>
    request<DocumentReview>("POST", app(id, "/review/choose"), body),
  forgetPreview: (id: string) => request<ForgetPlan>("GET", app(id, "/forget")),
  forgetApplication: (id: string, confirm: string) => request<ForgetPlan>("POST", app(id, "/forget"), { confirm }),

  preparation: (id: string, signal?: AbortSignal) =>
    request<PreparationView>("GET", app(id, "/preparation"), undefined, signal),
  startPreparation: (id: string, body: { source?: AiConnection; model?: string } = {}) =>
    request<PreparationView>("POST", app(id, "/preparation/start"), body),
  cancelPreparation: (id: string, job_id?: string) =>
    request<PreparationView>("POST", app(id, "/preparation/cancel"), { job_id }),
  retryPreparation: (id: string, body: { source?: AiConnection; model?: string; job_id?: string } = {}) =>
    request<PreparationView>("POST", app(id, "/preparation/retry"), body),
  answerPreparation: (id: string, body: { blocker_id: string; value?: string; do_myself?: boolean; job_id?: string }) =>
    request<PreparationView>("POST", app(id, "/preparation/answer"), body),
  choosePreparationResume: (id: string, version_id: string, job_id?: string) =>
    request<PreparationView>("POST", app(id, "/preparation/resume-choice"), { version_id, job_id }),
  resetDraftingResumeChoice: (id: string, binding: string) =>
    request<DraftingView>("POST", app(id, "/drafting/resume-choice/reset"), { binding }),
  formMap: (id: string) => request<FormMapView>("GET", app(id, "/drafting/form-map")),
  preparationSettings: () => request<PreparationSettings>("GET", "/api/preparation/settings"),
  setPreparationSettings: (auto_prepare: boolean) =>
    request<PreparationSettings>("POST", "/api/preparation/settings", { auto_prepare }),

  resumes: () => request<ResumeSummary[]>("GET", studio("/resumes")),
  recentResumes: () => request<{ id: string; name: string; version_id: string }[]>("GET", studio("/resumes/recent")),
  renameResume: (id: string, text: string) => request<{ status: string }>("POST", studio(`/resumes/${id}/rename`), { text }),
  deleteResume: (id: string, confirmed: boolean) =>
    request<{ status: string }>("POST", studio(`/resumes/${id}/delete`), { confirmed }),
  archiveResume: (id: string, archived: boolean) =>
    request<{ status: string }>("POST", studio(`/resumes/${id}/archive`), { archived }),
  createResume: (body: {
    resume_name: string;
    name: string;
    template: string;
    contact?: Contact[];
    tex?: string;
    copy_from?: string;
  }) => request<Version>("POST", studio("/resumes"), body),

  version: (id: string, signal?: AbortSignal) => request<Version>("GET", v(id), undefined, signal),
  preview: (id: string, signal?: AbortSignal) => request<Preview>("GET", v(id, "/preview"), undefined, signal),
  checks: (id: string, application?: string, signal?: AbortSignal) =>
    request<Checks>(
      "GET",
      v(id, `/checks${application ? `?application=${encodeURIComponent(application)}` : ""}`),
      undefined,
      signal,
    ),
  downloadUrl: (id: string, kind: "pdf" | "typ") => v(id, `/download/${kind}`),
  importResume: (
    options: { name: string; file_name: string; template: string; use_ai: boolean },
    content: Blob,
  ) =>
    request<ResumeImport>(
      "POST",
      studio(`/resumes/import?${new URLSearchParams({ ...options, use_ai: String(options.use_ai) })}`),
      content,
    ),
  originalFileUrl: (resumeId: string) => studio(`/resumes/${encodeURIComponent(resumeId)}/source`),
  aiSettings: () => request<AiConnected>("GET", "/api/ai/settings"),

  editBullet: (id: string, bullet: string, text: string) => request<Version>("POST", v(id, `/bullets/${bullet}/edit`), { text }),
  saveToLibrary: (id: string, bullet: string) => request<Version>("POST", v(id, `/bullets/${bullet}/save-to-library`)),
  chooseVariant: (id: string, bullet: string, variant_id: string | null) =>
    request<Version>("POST", v(id, `/bullets/${bullet}/variant`), { variant_id }),
  addVariant: (id: string, bullet: string, text: string) => request<Version>("POST", v(id, `/bullets/${bullet}/variants`), { text }),
  setRaw: (id: string, bullet: string, text: string | null) => request<Version>("POST", v(id, `/bullets/${bullet}/raw`), { text }),
  removeBullet: (id: string, bullet: string) => request<Version>("POST", v(id, `/bullets/${bullet}/remove`)),
  addBullet: (id: string, entry: string, text: string) => request<Version>("POST", v(id, `/entries/${entry}/bullets`), { text }),
  updateEntry: (id: string, entry: string, fields: Partial<Entry>) => request<Version>("POST", v(id, `/entries/${entry}`), fields),
  hide: (id: string, kind: Kind, target: string, hidden: boolean) => request<Version>("POST", v(id, "/hide"), { kind, id: target, hidden }),
  move: (id: string, kind: Kind, target: string, position: number) =>
    request<Version>("POST", v(id, "/move"), { kind, id: target, position }),
  addSection: (id: string, title: string, kind: string) => request<Version>("POST", v(id, "/sections"), { title, kind }),
  addEntry: (id: string, section: string, fields: Partial<Entry> & { entry_id?: string }) =>
    request<Version>("POST", v(id, `/sections/${section}/entries`), fields),
  setTemplate: (id: string, template: string) => request<Version>("POST", v(id, "/template"), { template }),
  setSettings: (id: string, settings: Partial<Settings>) => request<Version>("POST", v(id, "/settings"), settings),
  setHeader: (id: string, header: { name: string; contact: Contact[] }) => request<Version>("POST", v(id, "/header"), header),
  setSkills: (id: string, skills: SkillLine[]) => request<Version>("POST", v(id, "/skills"), skills),
  setPosting: (id: string, text: string) => request<Version>("POST", v(id, "/posting"), { text }),
  renameVersion: (id: string, text: string) => request<Version>("POST", v(id, "/rename"), { text }),
  setPinned: (id: string, pinned: boolean) => request<Version>("POST", v(id, "/pin"), { pinned }),
  newVersion: (id: string) => request<Version>("POST", v(id, "/new-version")),
  deleteVersion: (id: string, confirmed: boolean) => request<Version>("POST", v(id, "/delete"), { confirmed }),
  requests: (id: string) => request<HandoffRequest[]>("GET", v(id, "/requests")),
  assistantEdit: (
    id: string,
    bullet: string,
    body: {
      action: BulletAction;
      request: string;
      base_text: string;
      sources: string[];
      application_id: string | null;
      use_role: boolean;
    },
  ) => request<AssistantEditResult>("POST", v(id, `/bullets/${bullet}/assistant`), body),
  chat: (id: string) => request<ChatConversation>("GET", v(id, "/chat")),
  chatTurn: (id: string, body: { message: string; application_id: string | null; use_role: boolean }) =>
    request<ChatTurnResult>("POST", v(id, "/chat"), body),
  chatUndo: (id: string, turn: string | null) => request<ChatUndoResult>("POST", v(id, "/chat/undo"), { turn_id: turn }),
  bulletEdits: (id: string, bullet: string) => request<BulletEdit[]>("GET", v(id, `/bullets/${bullet}/edits`)),
  undoEdit: (edit: string) =>
    request<{ edit: BulletEdit; version: Version }>("POST", studio(`/edits/${encodeURIComponent(edit)}/undo`)),
  projectSources: (entry: string) => request<ProjectSource[]>("GET", studio(`/entries/${encodeURIComponent(entry)}/sources`)),
  linkProjectSource: (entry: string, path: string, label: string) =>
    request<ProjectSource[]>("POST", studio(`/entries/${encodeURIComponent(entry)}/sources`), { path, label }),
  unlinkProjectSource: (entry: string, note: string) =>
    request<ProjectSource[]>("POST", studio(`/entries/${encodeURIComponent(entry)}/sources/${encodeURIComponent(note)}/remove`)),
  setContribution: (entry: string, text: string) =>
    request<{ status: string }>("POST", studio(`/entries/${encodeURIComponent(entry)}/contribution`), { text }),
  sourceFiles: () => request<{ path: string; name: string }[]>("GET", studio("/source-files")),
  wordingReview: (request_path: string, version_id?: string) =>
    request<WordingReview>(
      "GET",
      studio(`/review?request_path=${encodeURIComponent(request_path)}${version_id ? `&version_id=${encodeURIComponent(version_id)}` : ""}`),
    ),
  chooseWording: (body: { request_path: string; key: string; choice: string; version_id?: string }) =>
    request<WordingReview>("POST", studio("/review"), body),

  evidence: () => request<Evidence[]>("GET", studio("/evidence")),
  importEvidence: (path: string) => request<{ ids: string[] }>("POST", studio("/evidence/import"), { path }),
  linkEvidence: (note: string, kind: "entry" | "bullet", target_id: string, linked: boolean) =>
    request<{ status: string }>("POST", studio(`/evidence/${note}/links`), { kind, target_id, linked }),
};
