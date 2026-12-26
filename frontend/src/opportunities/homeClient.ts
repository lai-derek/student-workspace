import type { Deadline, Failure } from "../api";
import { request } from "../api";

export const homeWindows = {
  visit: "Since last visit",
  "24h": "24 hours",
  "3d": "3 days",
  "7d": "7 days",
  "30d": "30 days",
} as const;
export type HomeWindow = keyof typeof homeWindows;

export interface HomeSettings {
  auto_evaluate: boolean;
  daily_cap: number;
  shortlist_count: number;
  freshness: HomeWindow;
}

export interface HomePick {
  opportunity_id: string;
  title: string;
  organization: string | null;
  location_text: string | null;
  compensation_text: string | null;
  work_summary?: string | null;
  description_excerpt?: string | null;
  requirements_text?: string | null;
  canonical_url: string | null;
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
}

export interface HomeDashboard {
  items: HomePick[];
  window: HomeWindow;
  baseline: string | null;
  as_of: string;
  collection: { last_success?: string | null; failed?: boolean; sources_failed?: number; stale?: boolean };
  evaluation: string | null;
  evaluation_failure?: Failure | null;
  auto_evaluate: boolean;
  errors: Record<string, string>;
  follow_ups: { id: string; name: string; date: string }[];
  drafts: { id: string; name: string }[];
}

const base = "/api/tools/opportunity-discovery/home";

export const home = {
  dashboard: (window: HomeWindow | undefined, signal?: AbortSignal) =>
    request<HomeDashboard>("GET", window ? base + "?" + new URLSearchParams({ window }) : base, undefined, signal),
  markVisit: (as_of: string) => request<{ saved: boolean }>("POST", base + "/visit", { as_of }),
  settings: () => request<HomeSettings>("GET", base + "/settings"),
  saveSettings: (value: HomeSettings) => request<HomeSettings>("POST", base + "/settings", value),
};
