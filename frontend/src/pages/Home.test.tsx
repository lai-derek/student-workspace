import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api, type Application } from "../api";
import { discovery } from "../opportunities/client";
import { home, type HomeDashboard, type HomePick } from "../opportunities/homeClient";
import Home from "./Home";

const empty: HomeDashboard = {
  items: [], window: "3d", baseline: null, as_of: "2035-08-10T18:00:00Z",
  collection: {}, evaluation: null, auto_evaluate: true, errors: {}, follow_ups: [], drafts: [],
};
const pick: HomePick = {
  opportunity_id: "opp_new", title: "Synthetic internship", organization: "Example Employer",
  location_text: "Remote", compensation_text: "$30 per hour", canonical_url: "https://jobs.example.invalid/1",
  why: "Matches your screening preferences.", deadline: null, urgent: false,
  posted_on: null, found_at: "2035-08-10T10:00:00Z", changed_at: null, company_id: null, contact_count: 0,
  watched: false, assessment: null, assessment_state: null,
};
const application = (id: string, title: string, date: string): Application => ({
  application_id: id, title, path: id, status: "in-progress", open: true, archived: false,
  opportunity_id: null, opportunity: null, history: [], interview_on: null, next_action: null,
  posting: null, deadline: null, resume: null, link: null, notes: [], updated_at: date,
  effective_deadline: { date, time: null, time_zone: null, source: "stated" },
});

beforeEach(() => {
  vi.spyOn(api, "recentResumes").mockResolvedValue([]);
  vi.spyOn(api, "applications").mockResolvedValue({
    applications: [], problems: [], duplicates: [], folders: [], statuses: [],
  });
  vi.spyOn(home, "dashboard").mockResolvedValue(empty);
  vi.spyOn(discovery, "collectionProgress").mockResolvedValue({ status: "idle" });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("reports a resume load failure without showing the empty state", async () => {
  vi.mocked(api.recentResumes).mockRejectedValue(new Error("Workspace unavailable"));
  render(<MemoryRouter><Home /></MemoryRouter>);

  expect(screen.getByText("Loading resumes…")).toBeTruthy();
  expect((await screen.findByRole("alert")).textContent).toContain("Workspace unavailable");
  expect(screen.queryByText("No resumes yet")).toBeNull();
});

it("keeps Home read-only on entry and saves through the existing board flow", async () => {
  vi.mocked(home.dashboard).mockResolvedValueOnce({ ...empty, items: [pick] });
  const mark = vi.spyOn(home, "markVisit").mockResolvedValue({ saved: true });
  const collect = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "completed" });
  const save = vi.spyOn(discovery, "addCollected").mockResolvedValue({
    status: "added", opportunity_id: pick.opportunity_id, reason: null,
  });
  render(<MemoryRouter><Home /></MemoryRouter>);
  const row = (await screen.findByRole("heading", { name: pick.title })).closest("article")!;
  expect(row.textContent).toContain("First found");
  expect(row.textContent).not.toContain("Posted");
  expect(mark).not.toHaveBeenCalled();
  expect(collect).not.toHaveBeenCalled();
  expect(save).not.toHaveBeenCalled();

  fireEvent.click(within(row).getByRole("button", { name: "Save" }));
  expect((await screen.findByRole("link", { name: "Open on your board" })).getAttribute("href")).toContain(pick.opportunity_id);
  expect(save).toHaveBeenCalledWith(pick.opportunity_id);
});

it("shows urgent deadlines first, then later dated tasks in chronological order", async () => {
  vi.mocked(home.dashboard).mockResolvedValue({ ...empty, items: [pick],
    follow_ups: [{ id: "company-id", name: "Example Outreach", date: "2100-07-01" }],
    drafts: [{ id: "company-id", name: "Example Outreach" }],
  });
  vi.mocked(api.applications).mockResolvedValue({
    applications: [
      application("late", "Later application", "2100-07-12"),
      application("soon", "First application", "2100-06-22"),
      application("urgent", "Overdue application", "2000-01-01"),
    ], problems: [], duplicates: [], folders: [], statuses: [],
  });
  render(<MemoryRouter><Home /></MemoryRouter>);
  await screen.findByRole("heading", { name: "Due by tomorrow" });
  expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual([
    "Due by tomorrow", "New opportunities", "Needs attention", "Continue working",
  ]);
  const later = screen.getByRole("heading", { name: "Needs attention" }).closest("section")!;
  expect(within(later).getAllByRole("listitem").map((item) => item.querySelector("time")?.dateTime)).toEqual([
    "2100-06-22", "2100-07-01", "2100-07-12",
  ]);
  expect(later.textContent).toContain("source-stated, unverified");
});
