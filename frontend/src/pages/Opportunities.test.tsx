import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { discovery, type BoardDetail, type BoardItem, type Options } from "../opportunities/client";
import Opportunities from "./Opportunities";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const options: Options = {
  engagement_types: ["internship"],
  artifact_types: ["essay"],
  reason_codes: ["timing"],
  statuses: ["not-started", "in-progress", "submitted"],
  screening_states: ["worth-investigating"],
  lanes: ["research"],
  routes: ["included"],
  availability: ["open"],
  board_states: ["active"],
};

const item = {
  opportunity_id: "opp_1",
  lane: "active",
  title: "Synthetic <b>Intern</b>",
  organization: "Example Corp",
  canonical_url: "javascript:alert(1)",
  official_url: null,
  board_state: "active",
  updated_at: null,
  routing_state: "included",
  availability: "open",
  exact_deadline: null,
  deadline: { date: "2027-01-15", time: null, time_zone: null, source: "stated" as const },
  application_status: "not-started" as const,
  application: null,
  earlier_applications: [],
  application_error: null,
  added: null,
  user_status: "unreviewed",
  waiting: {},
  duplicate_of: null,
  verified_facts: {},
  eligibility: {},
  review: {},
  provenance: [],
  plan_overlaps: [{ title: "Semester abroad", status: "tentative", plan_dates: "Fall 2032", certain: false }],
  excluded_by: null,
};

function setup(view = "active", board: BoardItem = item) {
  const progress = vi.spyOn(discovery, "collectionProgress").mockResolvedValue({ status: "idle" });
  vi.spyOn(discovery, "options").mockResolvedValue(options);
  vi.spyOn(discovery, "counts").mockResolvedValue({ active: 1, home: 0 });
  vi.spyOn(discovery, "summary").mockResolvedValue({ error: null, not_collected: false, queue_count: 3 });
  vi.spyOn(discovery, "history").mockResolvedValue([]);
  vi.spyOn(discovery, "drafts").mockResolvedValue([]);
  const items = vi.spyOn(discovery, "items").mockResolvedValue({ view, total: 1, next_offset: null, items: [board] });
  const detail = vi
    .spyOn(discovery, "item")
    .mockResolvedValue({ ...board, requests: [], screening: null, snapshot: null, added_text: null } as BoardDetail);
  render(
    <MemoryRouter initialEntries={[`/opportunities?view=${view}`]}>
      <Opportunities />
    </MemoryRouter>,
  );
  return { items, detail, progress };
}

it("lists the saved board with deadlines, overlaps and the student's actions, as text", async () => {
  const { detail } = setup();
  expect(await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "Saved (1)" }).getAttribute("aria-selected")).toBe("true");
  expect(screen.getAllByText(/Overlaps your tentative plan: Semester abroad/).length).toBeGreaterThan(0);
  expect(screen.getByText(/due 2027-01-15 \(unverified\)/)).toBeTruthy();
  await waitFor(() => expect(detail).toHaveBeenCalledWith("opp_1"));
  expect(await screen.findByRole("button", { name: "Start application" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Done" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Set waiting" })).toBeTruthy();
  expect(screen.getByText("Forget Completely")).toBeTruthy();
  // A collected link that isn't http(s) is never made clickable.
  expect(screen.queryByRole("link", { name: "Open collected lead" })).toBeNull();
});

it("asks the server again when filters change", async () => {
  const { items } = setup();
  await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "robotics" } });
  fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
  await waitFor(() => expect(items.mock.calls.at(-1)?.[0].get("search")).toBe("robotics"));
  expect(items.mock.calls.at(-1)?.[0].get("view")).toBe("active");
});

it("explains an empty board instead of showing nothing", async () => {
  setup("home");
  vi.spyOn(discovery, "items").mockResolvedValue({ view: "home", total: 0, next_offset: null, items: [], reviewed_count: 0 });
  cleanup();
  render(
    <MemoryRouter initialEntries={["/opportunities?view=home"]}>
      <Opportunities />
    </MemoryRouter>,
  );
  expect(await screen.findByText(/No AI review has been imported yet/)).toBeTruthy();
});


it("starts a background collection, refreshes the board, and links AI picks to their run", async () => {
  const collect = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "running", checked: 1, total: 2 });
  const { progress, items } = setup("home", { ...item, review: { custom: { assistant_run: "airun_synthetic" } } });
  const link = await screen.findByRole("link", { name: "AI pick · View run" });
  expect(link.getAttribute("href")).toBe("/assistant/runs/airun_synthetic");
  progress.mockResolvedValue({
    status: "completed", checked: 2, total: 2, failed: 1, failures: { "example-feed": "check-failed" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Collect now" }));
  expect(await screen.findByText(/Collection complete.*2 of 2 sources checked.*1 failed/)).toBeTruthy();
  expect(screen.getByText("Source failures")).toBeTruthy();
  expect(collect).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(items).toHaveBeenCalledTimes(2));
});

it("avoids duplicate counts/progress requests across mount and tab switches", async () => {
  const { progress } = setup("explore");
  const counts = vi.spyOn(discovery, "counts");
  const summary = vi.spyOn(discovery, "summary");
  await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" });
  expect(progress).toHaveBeenCalledTimes(1);
  expect(counts).toHaveBeenCalledTimes(1);
  expect(summary).toHaveBeenCalledTimes(0);

  fireEvent.click(screen.getByRole("tab", { name: "Saved (1)" }));
  await waitFor(() => expect(screen.getByRole("tab", { name: "Saved (1)" }).getAttribute("aria-selected")).toBe("true"));
  expect(counts).toHaveBeenCalledTimes(1);
  expect(progress).toHaveBeenCalledTimes(1);
});

it("does not let obsolete filter reads overwrite newer filter results", async () => {
  let resolveSlow!: (value: { view: string; total: number; next_offset: null; items: BoardItem[] }) => void;
  const slowPromise = new Promise<{ view: string; total: number; next_offset: null; items: BoardItem[] }>((resolve) => {
    resolveSlow = resolve;
  });

  const { items } = setup("explore");
  await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" });

  items.mockImplementationOnce(() => slowPromise);
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "robotics" } });
  fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));

  const newerItem = { ...item, opportunity_id: "opp_2", title: "Physics Research Role" };
  items.mockResolvedValueOnce({ view: "explore", total: 1, next_offset: null, items: [newerItem] });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "physics" } });
  fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));

  expect(await screen.findByRole("button", { name: "View Physics Research Role" })).toBeTruthy();

  resolveSlow({
    view: "explore",
    total: 1,
    next_offset: null,
    items: [{ ...item, opportunity_id: "opp_old", title: "Stale Robotics Role" }],
  });
  await Promise.resolve();
  await Promise.resolve();
  expect(screen.queryByRole("button", { name: "View Stale Robotics Role" })).toBeNull();
  expect(screen.getByRole("button", { name: "View Physics Research Role" })).toBeTruthy();
});
