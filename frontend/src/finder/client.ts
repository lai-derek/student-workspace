// Types and routes for finding roles and companies, shared by Opportunities, Outreach and the Assistant.
import { request } from "../api";

const base = "/api/tools/opportunity-discovery/finder";

export type Kind = "role" | "company";
export type Mode = "local" | "combined";
export type Opening = "verified-opening" | "listed" | "no-opening-found" | "closed" | "unknown";
export type FitStatus = "supported" | "missing-evidence" | "mismatch" | "unknown";

export interface Filters {
  location: string | null;
  term: string | null;
  interests: string[];
  category: string | null;
  kinds: Kind[];
  engagement: string[];
  level?: "beginner" | null;
  smaller_companies: boolean;
  hands_on: boolean;
  include_closed: boolean;
  /** Anything else the request asks for, in plain phrases ("small teams"); read by the AI. */
  other_wants?: string[];
}

/** The fields the AI reads from a request; one the student sets by hand wins over its reading. */
export type FieldName = "location" | "term" | "interests" | "engagement" | "level" | "other_wants";

export interface Evidence {
  value: string;
  source: string | null;
}

export interface FitItem {
  requirement: string;
  kind: "constraint" | "interest" | "requirement" | "preferred" | "relevance";
  mandatory: boolean;
  posting_evidence: string;
  profile_evidence: { kind: string; id: string; title: string; terms: string[] } | null;
  status: FitStatus;
}

export interface Fit {
  items: FitItem[];
  supported: string[];
  missing: string[];
  hard_conflicts: string[];
  unknown: string[];
  gap: string | null;
  summary: string;
  answers?: Answers;
}

export interface Answers {
  why: { reason: string; evidence: string | null }[];
  matches: { requirement: string; mandatory: boolean; from: { title: string } | null }[];
  disqualifiers: {
    confirmed: { requirement: string; evidence: string }[];
    uncertain: { requirement: string; why: string }[];
  };
  verified: {
    opening: string;
    reference_only: boolean;
    last_success: string | null;
    source: string;
    source_url: string | null;
    failed_since: string | null;
    statement: string;
  };
  unknown: string[];
}

export interface Result {
  id: string;
  kind: Kind;
  origin: string;
  employer: string;
  company_id: string;
  title: string | null;
  official_url: string | null;
  source_url: string | null;
  source: string;
  observed_at: string | null;
  evidence: { location: Evidence; size: Evidence; work: Evidence };
  opening: Opening;
  term?: string;
  pay?: { text: string; unit: string | null } | null;
  deadline?: string;
  contact?: { email: string; source: string } | null;
  pages?: { url: string; kind: string; status: string; read_at: string; reason: string }[];
  opening_reason?: string | null;
  stale_since?: string | null;
  last_success?: string | null;
  closed_roles?: { title: string; url: string }[];
  outreach_id?: string | null;
  fit?: Fit;
  new?: boolean;
  /** Why the run gathered it: the student's description, or an exploration search. */
  via?: "description" | "explore" | "explore-field" | "explore-area";
  /** When the role was posted, only from a source that states it. */
  posted_date?: string | null;
  /** When the app first saw it; never shown as the posting date. */
  first_seen?: string | null;
  facts?: Facts;
  disagrees?: string[];
  /** The hiring board the posting is on, when it's on one. A source, never the employer. */
  board?: string | null;
}

export type RoleType = "intern" | "co-op" | "new-grad" | "entry-level" | "experienced" | "unknown" | "company";

/** What the app computed for a candidate: inputs to the review, never filters. */
export interface Facts {
  role_type: RoleType;
  fields: string[];
  location: string;
  location_source: "posting" | "company" | "listing";
  metro: string | null;
  remote: boolean;
  pay: string | null;
  opening: Opening;
  term: string;
  experience: string[];
  nearby?: boolean;
  posted?: string | null;
  age_days?: number | null;
  first_seen?: string | null;
}

export interface Match {
  result_id: string;
  why: string | null;
  uses: string[];
}

export interface AlsoConsider {
  result_id: string;
  label: string;
  why: string;
  trade_off: string;
}

/** The result of a Find: the AI review's picks, or the matches without AI and why. */
export interface Review {
  mode: "ai" | "no-ai";
  status: string;
  line: string | null;
  warning: boolean;
  /** One or two plain sentences on what was found. */
  verdict?: string | null;
  matches: Match[];
  also_consider: AlsoConsider[];
  /** When the AI recommended nothing: the results that agree with the request, under a line. */
  fallback?: { line: string; matches: Match[] } | null;
  /** Companies that list no matching role, named by the AI as worth a short email. Never openings. */
  companies?: { result_id: string; why: string }[];
  /** The review's passes: a skim of short entries, then a full read. */
  passes?: { pass: "skim" | "read"; ok: boolean; entries?: number; chosen?: number; roles?: number }[];
  /** A summary of the student's recent choices guided this review. */
  used_choices?: boolean;
  model?: string | null;
  at?: string;
  calls?: number;
}

export interface RoleLinks {
  saved: boolean;
  board_id: string | null;
  application_id: string | null;
}

export interface SourceStatus {
  status: string;
  detail?: string;
  checked_at?: string;
  queries?: string[];
  roles?: number;
  companies?: number;
}

/** An earlier result of a run, kept when a follow-up chose again or searched more. */
export interface Round {
  label: string;
  at: string | null;
  review: Review;
  /** How many results the run had then. Rounds kept before 1.0.0's follow-up fix have none. */
  count?: number;
  /** The results it was over, in order. */
  result_ids?: string[];
  left_out?: Record<string, number>;
  duplicates?: number;
}

export interface Run {
  id: string;
  status: "running" | "done" | "partial" | "cancelled" | "question";
  /** One question asked instead of a search; asked once. */
  question?: string | null;
  /** How the request was read: by the AI, or by the app's patterns, with a line saying why. */
  reading?: { mode: "ai" | "patterns"; line: string | null; queries: string[] };
  ai?: { calls: number; tokens: { input: number; output: number } };
  mode: Mode;
  filters: Filters;
  origins: Record<string, string>;
  notes: string[];
  sources: Record<string, SourceStatus>;
  results: Result[];
  explanation: string | null;
  excluded?: Record<string, number>;
  duplicates?: number;
  usage: { searches: number; pages: number; calls: number };
  cancel_requested?: boolean;
  progress?: { at: string; text: string }[];
  trail?: { at: string; action: string; target: string; status: string }[];
  review?: Review;
  left_out?: Record<string, number>;
  /** Follow-ups typed after the result, each with the AI's reply. */
  follow_ups?: FollowUp[];
  /** Earlier results of this run, kept when a follow-up chose again. */
  rounds?: Round[];
  follow_up_pending?: { text: string; at: string } | null;
  /** A weekly run of a saved search: the roles it found that the search hadn't shown before. */
  only_new?: string[];
  saved_search?: string;
  saved_search_name?: string;
  created_at?: string;
  request_text?: string;
}

export interface FollowUp {
  text: string;
  reply: string;
  action: "answer" | "review" | "search" | "none" | "failed";
  at: string | null;
  round?: number;
  searches?: { sent: number; found: number; left_out?: number; note?: string };
}

export interface SavedSearch {
  id: string;
  /** The student's own name for it, or else its whole request. */
  name: string;
  /** Whether the student named it; otherwise it's shown by its request. */
  named?: boolean;
  text: string;
  weekly: boolean;
  max_web_calls: number;
  created_at: string;
  last_run: string | null;
  last_run_id: string | null;
  last_status: string | null;
  /** Its stored record can't be read: it can only be removed. */
  damaged?: boolean;
  new: string[];
  next_run: string | null;
}

export interface ChoicesSummary {
  text: string | null;
  edited: boolean;
  choices: number;
  enough: boolean;
  cleared_at: string | null;
  window_days: number;
  min_choices: number;
}

export interface Settings {
  external_search: boolean;
  configured: boolean;
  key_source?: "environment" | "settings" | null;
  provider: string;
  price_note: string;
  explanation?: string;
  /** What Find sends to AI, shown before the first Find that sends the request. */
  ai_notice?: string;
  ai_notice_seen?: boolean;
}

export type DismissReason = "too-senior" | "wrong-field" | "too-far" | "not-interested-in-company" | "too-old" | "other";
export const dismissReasons: { value: DismissReason; label: string }[] = [
  { value: "too-senior", label: "Too senior" },
  { value: "wrong-field", label: "Wrong field" },
  { value: "too-far", label: "Too far" },
  { value: "not-interested-in-company", label: "Not interested in the company" },
  { value: "too-old", label: "Too old" },
  { value: "other", label: "Other" },
];

export interface Interpretation {
  filters: Filters;
  origins: Record<string, string>;
  notes: string[];
  question: string | null;
  settings: Settings;
}

export interface Idea {
  project_id: string;
  project_title: string;
  skill: string;
  experiment: string;
  deliverable: string;
  validation: string;
  notes: string;
  origin: "ai" | "manual" | "none";
}

export interface SavedItem {
  id: string;
  target: {
    kind: Kind;
    employer: string;
    title: string | null;
    official_url: string | null;
    source_url: string | null;
    source: string;
    observed_at: string | null;
    opening: Opening;
    fit_summary: string | null;
  };
  links: { board_id?: string; outreach_id?: string | null };
  idea: Idea;
  label: string;
  revision: number;
  saved_at: string;
  updated_at: string;
  outreach_missing?: boolean;
}

export const emptyIdea: Idea = {
  project_id: "",
  project_title: "",
  skill: "",
  experiment: "",
  deliverable: "",
  validation: "",
  notes: "",
  origin: "manual",
};

export interface SkillSource {
  role_id: string;
  title: string | null;
  employer: string | null;
  url: string | null;
  observed_at: string | null;
  level: "required" | "preferred" | "mentioned";
  excerpt?: string;
}

export interface SkillCount {
  skill: string;
  roles: number;
  required: number;
  preferred: number;
  mentioned?: number;
  sources: SkillSource[];
  profile_evidence: { kind: string; id: string; title: string; terms: string[] } | null;
  evidence_status?: "demonstrated" | "not-enough-evidence";
  if_developed?: {
    role_id: string;
    title: string | null;
    level: string;
    blockers: string[];
    other_missing: string[];
    other_missing_count: number;
    unknown: string[];
    checked: boolean;
  }[];
}

export interface SkillsSummary {
  run_id?: string;
  /** Roles whose skills the AI read from the posting; the rest use a fixed list. */
  read_by_ai?: number;
  searches?: number;
  roles: number;
  usable: number;
  excluded: Record<string, number>;
  skills: SkillCount[];
  more: number;
  note: string | null;
  scope: string;
  hypothetical_note?: string;
}

export interface TrackedSkill {
  skill: string;
  added_at: string;
  sources: SkillSource[];
}

export const roleTypeLabels: Record<RoleType, string> = {
  intern: "Internship",
  "co-op": "Co-op",
  "new-grad": "New-grad role",
  "entry-level": "Entry-level role",
  experienced: "Experienced role",
  unknown: "Role type not stated",
  company: "Company",
};

export const openingLabels: Record<Opening, string> = {
  "verified-opening": "Opening on the employer's site",
  listed: "Listed on a board",
  "no-opening-found": "No opening found in checked sources",
  closed: "Closed",
  unknown: "Opening unknown",
};

export const finder = {
  settings: (signal?: AbortSignal) => request<Settings>("GET", `${base}/settings`, undefined, signal),
  setExternal: (external_search: boolean) => request<Settings>("POST", `${base}/settings`, { external_search }),
  interpret: (text: string) => request<Interpretation>("POST", `${base}/interpret`, { text }),
  saveKey: (key: string) => request<Settings>("POST", `${base}/settings/key`, { key }),
  removeKey: () => request<Settings>("POST", `${base}/settings/key/remove`),
  testKey: () => request<{ ok: boolean; message: string }>("POST", `${base}/settings/key/test`),
  applications: (id: string, signal?: AbortSignal) =>
    request<{ links: Record<string, RoleLinks> }>("GET", `${base}/runs/${id}/applications`, undefined, signal),
  start: (body: { text: string; filters: Filters; mode?: Mode; client_key: string; edited?: FieldName[]; notice_seen?: boolean }) =>
    request<Run>("POST", `${base}/runs`, body),
  run: (id: string, signal?: AbortSignal) => request<Run>("GET", `${base}/runs/${id}`, undefined, signal),
  latest: () => request<{ run: Run | null }>("GET", `${base}/latest`),
  cancel: (id: string) => request<Run>("POST", `${base}/runs/${id}/cancel`),
  dismiss: (id: string, dismissed = true, reason?: DismissReason | null) =>
    request<{ id: string; dismissed: boolean; reason: DismissReason | null }>(
      "POST",
      `${base}/dismiss`,
      reason === undefined ? { id, dismissed } : { id, dismissed, reason },
    ),
  companyUrl: (url: string, filters: Filters) => request<Run>("POST", `${base}/company-url`, { url, filters }),
  runSkills: (id: string, round: number | null, signal?: AbortSignal) =>
    request<SkillsSummary>("GET", `${base}/runs/${id}/skills${round === null ? "" : `?round=${round}`}`, undefined, signal),
  recentSkills: (signal?: AbortSignal) => request<SkillsSummary>("GET", `${base}/skills/recent`, undefined, signal),
  followUp: (id: string, text: string) => request<Run>("POST", `${base}/runs/${id}/follow-up`, { text }),
  savedSearches: (signal?: AbortSignal) => request<SavedSearch[]>("GET", `${base}/saved-searches`, undefined, signal),
  saveSearch: (run_id: string, name = "") => request<SavedSearch>("POST", `${base}/saved-searches`, { run_id, name }),
  updateSearch: (id: string, body: { weekly?: boolean; max_web_calls?: number; name?: string }) =>
    request<SavedSearch>("POST", `${base}/saved-searches/${id}`, body),
  removeSearch: (id: string) => request<SavedSearch[]>("POST", `${base}/saved-searches/${id}/remove`),
  choices: (signal?: AbortSignal) => request<ChoicesSummary>("GET", `${base}/choices`, undefined, signal),
  correctChoices: (text: string) => request<ChoicesSummary>("POST", `${base}/choices`, { text }),
  clearChoices: () => request<ChoicesSummary>("POST", `${base}/choices/clear`),
  trackedSkills: (signal?: AbortSignal) => request<TrackedSkill[]>("GET", `${base}/skills`, undefined, signal),
  trackSkill: (skill: string, sources: SkillSource[]) => request<TrackedSkill>("POST", `${base}/skills`, { skill, sources }),
  untrackSkill: (skill: string) => request<TrackedSkill[]>("POST", `${base}/skills/remove`, { skill }),
  projects: () => request<{ id: string; title: string }[]>("GET", `${base}/projects`),
  saved: (signal?: AbortSignal) => request<SavedItem[]>("GET", `${base}/saved`, undefined, signal),
  savedItem: (id: string) => request<SavedItem>("GET", `${base}/saved/${id}`),
  save: (run_id: string, result_id: string, idea: Idea | null) =>
    request<{ status: string; item: SavedItem }>("POST", `${base}/saved`, { run_id, result_id, idea }),
  editIdea: (id: string, idea: Idea, expect_revision: number) =>
    request<SavedItem>("POST", `${base}/saved/${id}/idea`, { idea, expect_revision }),
  undo: (id: string, revision: number) =>
    request<{ status: string; kept: string[] }>("POST", `${base}/saved/${id}/undo`, { revision }),
  propose: (body: { run_id: string; result_id: string; requirement: string; project_id: string }) =>
    request<{ status: "proposed" | "manual"; idea?: Idea; message?: string }>("POST", `${base}/propose`, body),
};

/**
 * When a role was posted, from the app's own facts. A posting more than a month old says so; an
 * unknown date says it's unknown and, when known, when the app first saw the role (never shown as
 * the posting date).
 */
export function postedLabel(result: Result): { text: string; old: boolean } | null {
  if (result.kind !== "role") return null;
  const age = result.facts?.age_days;
  if (age === null || age === undefined) {
    const seen = result.facts?.first_seen ?? result.first_seen;
    return { text: `Posting date unknown${seen ? ` · first seen ${new Date(seen.length === 10 ? `${seen}T12:00:00` : seen).toLocaleDateString("en-US", { month: "short", day: "numeric" })}` : ""}`, old: false };
  }
  const when = age === 0 ? "today" : age === 1 ? "1 day ago" : `${age} days ago`;
  return age > 30 ? { text: `Posted ${when}`, old: true } : { text: `Posted ${when}`, old: false };
}
