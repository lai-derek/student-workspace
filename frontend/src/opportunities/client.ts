// Types and routes of Opportunity Discovery's section, served below /api/tools/opportunity-discovery.
import { request, type AgentRequest, type Deadline, type Failure, type ForgetPlan, type Status } from "../api";
import type { HomeWindow } from "./homeClient";

export interface Overlap {
  title: string;
  status: string;
  plan_dates: string;
  certain: boolean;
}

export interface Screening {
  state: string;
  lane: string;
  origin: string;
  screened_at?: string;
  focus: { mode: string | null; match: string };
  reasons: { message: string; evidence: string; field?: string }[];
  questions: string[];
}

export interface Candidate {
  opportunity_id: string;
  title: string | null;
  organization: string | null;
  canonical_url: string | null;
  location_text: string | null;
  engagement_type: string | null;
  routing_state: string | null;
  generic_score: number | null;
  first_seen: string | null;
  stated_deadline: string | null;
  description_excerpt: string | null;
  requirements_text: string | null;
  graduation_window_language: string | null;
  major_language: string | null;
  compensation_text: string | null;
  provenance: { source_id: string; url?: string; source_url?: string }[];
}

export interface ExploreItem extends Candidate {
  review_status: string;
  on_board: boolean;
  work_summary?: string | null;
  deadline?: Deadline | null;
  plan_overlaps?: Overlap[];
  excluded_by?: { title: string } | null;
  screening?: Screening;
  screening_saved?: boolean;
  research_status?: string;
  investigation_reasons?: string[];
  review_selection?: { action: string };
}

export interface RecommendedItem extends Candidate {
  why: string;
  deadline: Deadline | null;
  urgent: boolean;
  posted_on: string | null;
  found_at: string | null;
  changed_at: string | null;
  company_id: string | null;
  contact_count: number;
  watched: boolean;
  assessment: { assessment: "promising" | "uncertain" | "weak"; reason: string } | null;
  assessment_state: string | null;
  work_summary?: string | null;
  raw_compensation_text?: string | null;
  plan_overlaps?: Overlap[];
  excluded_by?: { title: string } | null;
  screening?: Screening | null;
  on_board: boolean;
  review_status: string;
  board_state?: string | null;
  availability?: string;
  official_url?: string | null;
  verified_facts?: { checked_at?: string; availability?: string };
  eligibility?: { conclusion?: string; basis_codes?: string[] };
  review?: {
    disposition?: string;
    reviewed_at?: string;
    reason_codes?: string[];
    verification?: { source_kind?: string };
    custom?: { assistant_run?: string; assistant_reason?: string };
    official_evidence?: { notes_excerpt?: string };
  };
  next_action?: string | null;
}

export interface BoardItem {
  opportunity_id: string;
  lane: string;
  title: string | null;
  organization: string | null;
  location_text?: string | null;
  compensation_text?: string | null;
  work_summary?: string | null;
  card_location?: string | null;
  card_pay?: string | null;
  card_work?: string | null;
  canonical_url: string | null;
  official_url: string | null;
  board_state: string | null;
  updated_at: string | null;
  routing_state: string | null;
  availability: string;
  exact_deadline: string | null;
  deadline: Deadline | null;
  application_status: Status;
  application: { application_id: string; title: string; status: Status; path: string; open: boolean; archived: boolean } | null;
  earlier_applications: { application_id: string; title: string; status: Status; path: string }[];
  application_error: string | null;
  added: {
    method: string;
    at: string;
    link: string | null;
    original: string | null;
    origins?: { origin: string; link: string | null; at: string }[];
    notes?: string;
    notes_log?: { origin: string | null; text: string; at: string }[];
    deadline_conflict?: DeadlineConflict;
  } | null;
  user_status: string;
  waiting: { active?: boolean; reason?: string; until?: string | null };
  duplicate_of: string | null;
  verified_facts: { checked_at?: string };
  eligibility: { conclusion?: string; basis_codes?: string[] };
  review: {
    disposition?: string;
    reviewed_at?: string;
    reason_codes?: string[];
    verification?: { source_kind?: string };
    custom?: { assistant_run?: string; assistant_reason?: string };
    official_evidence?: { notes_excerpt?: string };
  };
  provenance: { source_id?: string; url?: string; source_url?: string }[];
  plan_overlaps?: Overlap[];
  excluded_by?: { title: string } | null;
  next_action?: string;
}

export interface BoardDetail extends BoardItem {
  requests: AgentRequest[];
  screening: Screening | null;
  snapshot: Candidate | null;
  added_text: string | null;
}

export interface CollectionProgress {
  status: "idle" | "running" | "pausing" | "paused" | "completed" | "failed";
  evaluating?: boolean;
  evaluation?: { status: string | null; failure: Failure | null } | null;
  failure?: Failure | null;
  checked?: number;
  total?: number;
  failed?: number;
  failures?: Record<string, string>;
  message?: string;
}

/** A collection is still working, including the moment between Pause and stopping. */
export const isCollecting = (progress?: CollectionProgress) =>
  progress?.status === "running" || progress?.status === "pausing";

export interface CollectionSummary {
  error: string | null;
  not_collected: boolean;
  queue_count: number | null;
  reviewed_count?: number;
  unreviewed_count?: number;
  collection_count?: number;
  opportunity_focus?: string | null;
  cap_exempt_programs?: number;
  hidden_by_cap?: number;
  personalized?: boolean;
  coverage?: {
    screened: number;
    plausible: number;
    officially_checked: number;
    awaiting_investigation: number;
    unsaved_screening: number;
    selected_for_review: number;
    selected_needing_clarification: number;
  };
}

export interface Page {
  view: string;
  total: number;
  next_offset: number | null;
  items: (BoardItem | ExploreItem | RecommendedItem)[];
  window?: HomeWindow;
  baseline?: string | null;
  as_of?: string;
  evaluation?: string | null;
  evaluation_failure?: Failure | null;
  failure?: Failure | null;
  not_collected?: boolean;
  reviewed_count?: number;
  excluded_by_rules?: number;
  availability_notes?: string[];
  personalized?: boolean;
  summary?: CollectionSummary;
}

export type Stage = "early-opportunities" | "standard-internships" | "new-grad";

export interface PostingLookup {
  source: "board" | "collection";
  location: string;
  location_label: string;
  item: BoardDetail | RecommendedItem | ExploreItem;
}

export interface Options {
  engagement_types: string[];
  artifact_types: string[];
  reason_codes: string[];
  statuses: Status[];
  screening_states: string[];
  lanes: string[];
  routes: string[];
  availability: string[];
  board_states: string[];
}

export interface HistoryEvent {
  event_id: string;
  at: string;
  action: string;
  opportunity_id?: string;
}

export interface PurgePlan {
  title: string | null;
  applications: ForgetPlan[];
  folders: string[];
  requests: string[];
}

export interface DeadlineConflict { current: string; current_source: string; proposed: string; origin: string; at: string }
export interface AddResult {
  status: "added" | "existing" | "needs-input";
  opportunity_id: string | null;
  reason: string | null;
  origins?: string[];
  note_saved?: boolean;
  deadline?: "filled" | "same" | "conflict" | null;
  deadline_conflict?: DeadlineConflict | null;
}

export type Origin = "google-jobs" | "handshake" | "wellfound" | "work-at-a-startup" | "other";

export interface Shortcut {
  origin: Origin;
  label: string;
  url: string;
  note: string;
  sends: string | null;
}

export interface Reference {
  origin: Origin;
  company: string;
  role: string;
  link?: string;
  deadline?: string;
  notes?: string;
}

export interface Draft {
  draft_id: string;
  kind: "text" | "image";
  link: string | null;
  text: string | null;
  path: string;
}

const base = "/api/tools/opportunity-discovery";
const item = (id: string, rest = "") => `${base}/items/${encodeURIComponent(id)}${rest}`;

export const discovery = {
  options: () => request<Options>("GET", `${base}/options`),
  stage: () => request<{ stage: Stage | null }>("GET", `${base}/stage`),
  setStage: (stage: Stage) => request<{ stage: Stage }>("POST", `${base}/stage`, { stage }),
  counts: (window?: string) =>
    request<Record<string, number>>(
      "GET",
      window ? `${base}/counts?${new URLSearchParams({ window })}` : `${base}/counts`,
    ),
  collect: () => request<CollectionProgress>("POST", `${base}/collection`, {}),
  collectionProgress: () => request<CollectionProgress>("GET", `${base}/collection`),
  pauseCollection: () => request<CollectionProgress>("POST", `${base}/collection/pause`, {}),
  summary: () => request<CollectionSummary>("GET", `${base}/summary`),
  items: (params: URLSearchParams, signal?: AbortSignal) =>
    request<Page>("GET", `${base}/items?${params.toString()}`, undefined, signal),
  history: () => request<HistoryEvent[]>("GET", `${base}/history`),
  item: (id: string) => request<BoardDetail>("GET", item(id)),
  posting: (id: string, window?: string, signal?: AbortSignal) =>
    request<PostingLookup>(
      "GET",
      window
        ? `${base}/posting/${encodeURIComponent(id)}?${new URLSearchParams({ window })}`
        : `${base}/posting/${encodeURIComponent(id)}`,
      undefined,
      signal,
    ),
  act: (
    id: string,
    action: string,
    body: { reason_code?: string; reason_text?: string; wait_reason?: string; wait_until?: string } = {},
  ) => request<BoardDetail>("POST", item(id, `/actions/${action}`), body),
  createRequest: (id: string, body: { artifact_type: string; request_text: string; references: string[] }) =>
    request<{ request_path: string; item: BoardDetail }>("POST", item(id, "/requests"), body),
  forgetPreview: (id: string) => request<PurgePlan>("GET", item(id, "/forget")),
  forget: (id: string, confirm: string) => request<{ action: string }>("POST", item(id, "/forget"), { confirm }),
  originalUrl: (id: string) => item(id, "/original"),

  addLink: (link: string, name?: string) => request<AddResult>("POST", `${base}/add/link`, { link, name }),
  addReference: (body: Reference) => request<AddResult>("POST", `${base}/add/reference`, body),
  resolveDeadline: (id: string, choice: "keep" | "use") =>
    request<{ status: string; deadline: { date: string; source: string } | null }>("POST", `${base}/items/${id}/deadline`, { choice }),
  shortcuts: (filters: Record<string, unknown>) => request<Shortcut[]>("POST", `${base}/elsewhere/shortcuts`, filters),
  addCollected: (opportunity_id: string) => request<AddResult>("POST", `${base}/add/collected`, { opportunity_id }),
  drafts: () => request<Draft[]>("GET", `${base}/add/drafts`),
  saveOriginal: (body: { text?: string; image_base64?: string; link?: string }) =>
    request<Draft>("POST", `${base}/add/drafts`, body),
  draftOriginalUrl: (id: string) => `${base}/add/drafts/${id}/original`,
  finishDraft: (id: string, body: Record<string, string>) => request<AddResult>("POST", `${base}/add/drafts/${id}/finish`, body),
  discardDraft: (id: string) => request<{ status: string }>("POST", `${base}/add/drafts/${id}/discard`),
};

export const isExplore = (value: BoardItem | ExploreItem | RecommendedItem): value is ExploreItem =>
  "review_status" in value && !("why" in value);

export const isRecommended = (value: BoardItem | ExploreItem | RecommendedItem): value is RecommendedItem =>
  "why" in value;
