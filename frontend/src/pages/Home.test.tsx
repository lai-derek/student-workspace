import { preparationNeeds } from "../kit";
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

  expect(screen.getByText("Loading…")).toBeTruthy();
  expect((await screen.findByRole("alert")).textContent).toContain("Workspace unavailable");
  expect(screen.queryByText("No résumés yet")).toBeNull();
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
  expect(row.textContent).toContain("Found ");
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
    // Urgent work first, then current work (left column) and recommended roles (right column).
    "Due by tomorrow", "Needs you", "Continue working", "New opportunities",
  ]);
  const later = screen.getByRole("heading", { name: "Needs you" }).closest("section")!;
  expect(within(later).getAllByRole("listitem").map((item) => item.querySelector("time")?.dateTime)).toEqual([
    "2100-06-22", "2100-07-01", "2100-07-12",
  ]);
  expect(later.textContent).toContain("(from the posting)");
});

it("carries window and selected role ID in View all and View posting, and keeps cards clean for long text and missing fields", async () => {
  const dirtyPick: HomePick = {
    ...pick,
    opportunity_id: "opp_dirty",
    title: "Firmware Engineering Intern with a very long title " + "x".repeat(120),
    organization: null,
    location_text: null,
    compensation_text: "Acme raised $50M in Series B funding at a $1B valuation. Wellness stipend: $2,000/yr. Competitive salary.",
    work_summary: "Responsibilities: Design and test embedded C drivers for low-power sensors and document hardware validation results across prototypes " + "detail ".repeat(40),
    deadline: null,
  };
  const cleanPick: HomePick = {
    ...pick,
    opportunity_id: "opp_clean",
    title: "Controls Intern",
    organization: "Orbit Labs",
    location_text: "Seattle, WA",
    compensation_text: "$50M Series A funding.\n$34/hr",
    work_summary: "Build closed-loop flight control simulations.",
    deadline: { date: "2035-09-01", time: null, time_zone: null, source: "stated" },
  };
  vi.mocked(home.dashboard).mockResolvedValue({ ...empty, window: "7d", items: [dirtyPick, cleanPick] });
  render(<MemoryRouter><Home /></MemoryRouter>);

  const dirtyRow = (await screen.findByRole("heading", { name: dirtyPick.title })).closest("article")!;
  expect(dirtyRow.textContent).toContain("Employer unknown");
  expect(dirtyRow.textContent).not.toContain("Series B");
  expect(dirtyRow.textContent).not.toContain("$50M");
  expect(dirtyRow.textContent).not.toContain("Wellness");
  expect(dirtyRow.textContent).not.toContain("Competitive");
  expect(dirtyRow.textContent).not.toContain("null");
  expect(dirtyRow.textContent).toContain("Design and test embedded C drivers");
  expect(within(dirtyRow).getByRole("link", { name: "View posting" }).getAttribute("href")).toBe(
    "/opportunities?view=recommended&window=7d&item=opp_dirty",
  );

  const cleanRow = screen.getByRole("heading", { name: cleanPick.title }).closest("article")!;
  expect(cleanRow.textContent).toContain("Orbit Labs · Seattle, WA · $34/hr");
  expect(cleanRow.textContent).not.toContain("Series A");
  expect(cleanRow.textContent).toContain("Deadline Sep 1, 2035 (from the posting)");

  const viewAll = screen.getByRole("link", { name: "View all" });
  expect(viewAll.getAttribute("href")).toBe("/opportunities?view=recommended&window=7d&item=opp_dirty");
  fireEvent.focus(cleanRow);
  expect(viewAll.getAttribute("href")).toBe("/opportunities?view=recommended&window=7d&item=opp_clean");
});

it("shows an evaluation failure notice while keeping the local picks listed", async () => {
  vi.mocked(home.dashboard).mockResolvedValue({
    ...empty,
    items: [pick],
    evaluation: "partial",
    evaluation_failure: {
      reason: "provider_error",
      message: "Synthetic evaluation provider failed.",
      actions: ["retry", "open_workspace"],
      retry_after: null,
    },
  });
  const collect = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "completed" });
  render(<MemoryRouter><Home /></MemoryRouter>);

  expect(await screen.findByRole("heading", { name: pick.title })).toBeTruthy();
  expect(screen.getByText("Synthetic evaluation provider failed.")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Open Settings" }).getAttribute("href")).toBe("/settings");
  expect(collect).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(collect).toHaveBeenCalledTimes(1);
});

it("keeps reopening Home read-only with unseen roles and drafts intact", async () => {
  const unseenDashboard: HomeDashboard = {
    ...empty,
    window: "visit",
    baseline: "2035-08-10T06:00:00Z",
    items: [pick],
    drafts: [{ id: "co_1", name: "Draft Company" }],
  };
  vi.mocked(home.dashboard).mockResolvedValue(unseenDashboard);
  const mark = vi.spyOn(home, "markVisit").mockResolvedValue({ saved: true });
  const collect = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "idle" });
  const add = vi.spyOn(discovery, "addCollected").mockResolvedValue({ status: "added", opportunity_id: pick.opportunity_id, reason: null });
  const act = vi.spyOn(discovery, "act");

  const first = render(<MemoryRouter><Home /></MemoryRouter>);
  await screen.findByRole("heading", { name: pick.title });
  expect(screen.getByText("Draft Company")).toBeTruthy();
  first.unmount();

  render(<MemoryRouter><Home /></MemoryRouter>);
  await screen.findByRole("heading", { name: pick.title });
  expect(screen.getByText("Draft Company")).toBeTruthy();
  expect(mark).not.toHaveBeenCalled();
  expect(collect).not.toHaveBeenCalled();
  expect(add).not.toHaveBeenCalled();
  expect(act).not.toHaveBeenCalled();
});

it("pauses a refresh from its progress line and offers to resume it", async () => {
  vi.mocked(discovery.collectionProgress).mockResolvedValue({ status: "running", checked: 12, total: 30 });
  const pause = vi.spyOn(discovery, "pauseCollection").mockResolvedValue({ status: "pausing", checked: 12, total: 30 });
  const resume = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "running", checked: 12, total: 30 });
  render(<MemoryRouter><Home /></MemoryRouter>);

  const button = await screen.findByRole("button", { name: "Pause" });
  // The refresh reports "pausing" until the current source finishes, then "paused".
  vi.mocked(discovery.collectionProgress).mockResolvedValue({ status: "pausing", checked: 12, total: 30 });
  fireEvent.click(button);
  expect(pause).toHaveBeenCalledTimes(1);
  expect((await screen.findByRole("button", { name: "Pausing…" })).hasAttribute("disabled")).toBe(true);
  vi.mocked(discovery.collectionProgress).mockResolvedValue({ status: "paused", checked: 12, total: 30 });
  expect(await screen.findByText(/Paused · 12 of 30 sources checked/, {}, { timeout: 4000 })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Pause|Pausing/ })).toBeNull();

  vi.mocked(discovery.collectionProgress).mockResolvedValue({ status: "running", checked: 12, total: 30 });
  fireEvent.click(screen.getByRole("button", { name: "Continue checking" }));
  expect(await screen.findByRole("button", { name: "Pause" })).toBeTruthy();
  expect(resume).toHaveBeenCalledTimes(1);
});

it("shows a saved paused refresh on entry without starting it", async () => {
  vi.mocked(discovery.collectionProgress).mockResolvedValue({ status: "paused", checked: 12, total: 30 });
  const resume = vi.spyOn(discovery, "collect");
  render(<MemoryRouter><Home /></MemoryRouter>);

  expect(await screen.findByText(/Paused · 12 of 30 sources checked/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Continue checking" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
  expect(resume).not.toHaveBeenCalled();
});

it("names what a prepared application still needs", () => {
  expect(preparationNeeds({ questions: 2, files: 1 })).toBe("Answer 2 questions");
  expect(preparationNeeds({ questions: 0, files: 1 })).toBe("Attach 1 file");
  expect(preparationNeeds({ questions: 0 })).toBe("Needs your input");
});

it("leaves an application that only waits for an answer out of Continue working", async () => {
  vi.mocked(api.applications).mockResolvedValue({
    applications: [
      application("app_open", "Open role", ""), { ...application("app_sent", "Sent role", ""), status: "submitted" as const },
    ].map((item) => ({ ...item, effective_deadline: null })),
    problems: [], duplicates: [], folders: [], statuses: [],
  });
  render(<MemoryRouter><Home /></MemoryRouter>);
  expect(await screen.findByRole("link", { name: "Open role" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Sent role" })).toBeNull();
});

it("asks for a résumé when the only application is waiting on you", async () => {
  vi.mocked(api.applications).mockResolvedValue({
    applications: [{ ...application("app_sent", "Sent role", ""), status: "submitted" as const, effective_deadline: null }],
    problems: [], duplicates: [], folders: [], statuses: [],
  });
  vi.mocked(api.recentResumes).mockResolvedValue([]);
  render(<MemoryRouter><Home /></MemoryRouter>);
  expect(await screen.findByRole("link", { name: "Add your résumé" })).toBeTruthy();
  expect(screen.queryByText(/Nothing started yet/)).toBeNull();
});
