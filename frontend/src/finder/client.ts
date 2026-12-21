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
}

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
  via?: "description" | "explore-field" | "explore-area";
  facts?: Facts;
  disagrees?: string[];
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
  matches: Match[];
  also_consider: AlsoConsider[];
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

export interface Run {
  id: string;
  status: "running" | "done" | "partial" | "cancelled";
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
}

export interface Settings {
  external_search: boolean;
  configured: boolean;
  key_source?: "environment" | "settings" | null;
  provider: string;
  price_note: string;
  explanation?: string;
}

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
  run_id: string;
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
  start: (body: { text: string; filters: Filters; mode?: Mode; client_key: string }) =>
    request<Run>("POST", `${base}/runs`, body),
  run: (id: string, signal?: AbortSignal) => request<Run>("GET", `${base}/runs/${id}`, undefined, signal),
  cancel: (id: string) => request<Run>("POST", `${base}/runs/${id}/cancel`),
  dismiss: (id: string, dismissed = true) => request<{ id: string }>("POST", `${base}/dismiss`, { id, dismissed }),
  companyUrl: (url: string, filters: Filters) => request<Run>("POST", `${base}/company-url`, { url, filters }),
  runSkills: (id: string, signal?: AbortSignal) => request<SkillsSummary>("GET", `${base}/runs/${id}/skills`, undefined, signal),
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
