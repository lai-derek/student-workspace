import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { discovery, type BoardDetail, type BoardItem, type Options, type Page, type RecommendedItem } from "../opportunities/client";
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
  vi.spyOn(discovery, "stage").mockResolvedValue({ stage: "early-opportunities" });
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
  expect(screen.getAllByText(/Jan 15/)[0]).toBeTruthy();
  await waitFor(() => expect(detail).toHaveBeenCalledWith("opp_1"));
  expect(await screen.findByRole("button", { name: "Start application" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Mark done" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Wait" })).toBeTruthy();
  expect(screen.getByText("Forget completely")).toBeTruthy();
  // A collected link that isn't http(s) is never made clickable.
  expect(screen.queryByRole("link", { name: "Open collected lead" })).toBeNull();
});

it("asks the server again when filters change", async () => {
  const { items } = setup();
  await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "robotics" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  await waitFor(() => expect(items.mock.calls.at(-1)?.[0].get("search")).toBe("robotics"));
  expect(items.mock.calls.at(-1)?.[0].get("view")).toBe("active");
  // A chosen filter applies at once and keeps the typed words.
  fireEvent.change(screen.getByLabelText("Application status"), { target: { value: "submitted" } });
  await waitFor(() => expect(items.mock.calls.at(-1)?.[0].get("application_status")).toBe("submitted"));
  expect(items.mock.calls.at(-1)?.[0].get("search")).toBe("robotics");
});

it("changes the stage from the slider and lists again", async () => {
  const save = vi.spyOn(discovery, "setStage").mockResolvedValue({ stage: "new-grad" });
  const { items } = setup("explore");
  const grads = await screen.findByRole("radio", { name: "Grads" });
  expect((screen.getByRole("radio", { name: "Underclassmen" }) as HTMLInputElement).checked).toBe(true);
  const before = items.mock.calls.length;
  items.mockImplementation(() => new Promise(() => undefined));
  fireEvent.click(grads);
  expect(await screen.findByText("Loading opportunities…")).toBeTruthy();
  await waitFor(() => expect(items.mock.calls.length).toBeGreaterThan(before));
  expect(save).toHaveBeenCalledWith("new-grad");
  expect(screen.getByText("Early-career and graduate roles")).toBeTruthy();
});

it("explains an empty board instead of showing nothing", async () => {
  setup("recommended");
  vi.spyOn(discovery, "items").mockResolvedValue({ view: "recommended", total: 0, next_offset: null, items: [], reviewed_count: 0 });
  cleanup();
  render(
    <MemoryRouter initialEntries={["/opportunities?view=recommended"]}>
      <Opportunities />
    </MemoryRouter>,
  );
  expect(await screen.findByText(/Nothing new that fits you in this period/)).toBeTruthy();
});


it("starts a background collection, refreshes the board, and links AI picks to their run", async () => {
  const collect = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "running", checked: 1, total: 2 });
  const { progress, items } = setup("home", { ...item, review: { custom: { assistant_run: "airun_synthetic" } } });
  const link = await screen.findByRole("link", { name: "Picked by AI" });
  expect(link.getAttribute("href")).toBe("/assistant/runs/airun_synthetic");
  progress.mockResolvedValue({
    status: "completed", checked: 2, total: 2, failed: 1, failures: { "Example Feed": "didn't answer" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Check for new roles" }));
  expect(await screen.findByText("Up to date.")).toBeTruthy();
  expect(screen.getByText("1 of 2 sites couldn't be read")).toBeTruthy();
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
  fireEvent.click(screen.getByRole("button", { name: "Search" }));

  const newerItem = { ...item, opportunity_id: "opp_2", title: "Physics Research Role" };
  items.mockResolvedValueOnce({ view: "explore", total: 1, next_offset: null, items: [newerItem] });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "physics" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));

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

const recItem: RecommendedItem = {
  opportunity_id: "opp_rec_1",
  title: "Robotics Software Intern",
  organization: "North Labs",
  canonical_url: "https://jobs.example.invalid/rec-1",
  location_text: "Boston, MA",
  engagement_type: "internship",
  routing_state: "included",
  generic_score: 7.5,
  first_seen: "2035-08-10T10:00:00Z",
  stated_deadline: "2035-09-01",
  description_excerpt: "Full source description about building perception pipelines and sensor drivers.",
  requirements_text: "Pursuing a BS in Robotics or CS.",
  graduation_window_language: null,
  major_language: null,
  compensation_text: "$40M Series B funding.\n$35/hr",
  work_summary: "Build perception pipelines and sensor drivers.",
  provenance: [{ source_id: "synthetic-demo", url: "https://jobs.example.invalid/rec-1" }],
  why: "Matches your screening preferences.",
  deadline: { date: "2035-09-01", time: null, time_zone: null, source: "stated" },
  urgent: false,
  posted_on: null,
  found_at: "2035-08-10T10:00:00Z",
  changed_at: null,
  company_id: null,
  contact_count: 0,
  watched: false,
  assessment: null,
  assessment_state: null,
  on_board: false,
  review_status: "unreviewed",
};

it("opens Recommended by default without imported reviews, shows clean card fields, and opens off-page or moved deep links", async () => {
  vi.spyOn(discovery, "collectionProgress").mockResolvedValue({ status: "idle" });
  vi.spyOn(discovery, "options").mockResolvedValue(options);
  vi.spyOn(discovery, "counts").mockResolvedValue({ recommended: 30, active: 1 });
  vi.spyOn(discovery, "items").mockResolvedValue({
    view: "recommended",
    window: "7d",
    total: 30,
    next_offset: 25,
    items: [recItem],
  });
  const posting = vi.spyOn(discovery, "posting").mockResolvedValue({
    source: "board",
    location: "dismissed",
    location_label: "Dismissed",
    item: { ...item, opportunity_id: "opp_off_page", title: "Off-Page Dismissed Role", lane: "dismissed", board_state: "dismissed", requests: [], screening: null, snapshot: null, added_text: null } as BoardDetail,
  });

  render(
    <MemoryRouter initialEntries={["/opportunities?view=recommended&window=7d&item=opp_off_page"]}>
      <Opportunities />
    </MemoryRouter>,
  );

  // Recommended card renders without imported reviews, with clean pay and work summary
  const cardBtn = await screen.findByRole("button", { name: "View Robotics Software Intern" });
  expect(screen.getByRole("tab", { name: "For you (30)" }).getAttribute("aria-selected")).toBe("true");
  // One table row: company, location, clean pay, the stated deadline and the work summary.
  const row = cardBtn.closest("tr")!;
  for (const fact of ["North Labs", "Boston, MA", "$35/hr", "Sep 1", "Build perception pipelines and sensor drivers."]) {
    expect(row.textContent).toContain(fact);
  }
  expect(row.textContent).not.toContain("$40M");

  // Off-page role opens via posting lookup and shows where it moved
  await waitFor(() => expect(posting).toHaveBeenCalledWith("opp_off_page", "7d", expect.any(AbortSignal)));
  expect(await screen.findByRole("heading", { name: "Off-Page Dismissed Role" })).toBeTruthy();
  expect(screen.getByText(/Moved to Dismissed\./)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Open in Dismissed" })).toBeTruthy();
});

it("does not request board detail before the recommended list loads for a deep-linked role not on the board", async () => {
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  let resolveItems!: (value: Page) => void;
  const pendingItems = new Promise<Page>((resolve) => {
    resolveItems = resolve;
  });

  vi.spyOn(discovery, "collectionProgress").mockResolvedValue({ status: "idle" });
  const optionsSpy = vi.spyOn(discovery, "options").mockResolvedValue(options);
  vi.spyOn(discovery, "counts").mockResolvedValue({ recommended: 1, active: 0 });
  vi.spyOn(discovery, "items").mockReturnValueOnce(pendingItems);
  const boardDetailSpy = vi.spyOn(discovery, "item").mockRejectedValue(new Error("400 Not on board"));
  const postingSpy = vi.spyOn(discovery, "posting").mockResolvedValue({
    source: "collection",
    location: "explore",
    location_label: "Explore",
    item: { ...recItem, opportunity_id: "opp_explore_only", title: "Explore-Only Role" },
  });

  render(
    <MemoryRouter initialEntries={["/opportunities?view=recommended&item=opp_explore_only"]}>
      <Opportunities />
    </MemoryRouter>,
  );

  // Even after /options resolves while /items is still pending, /items/{id} must not be called.
  await waitFor(() => expect(optionsSpy).toHaveBeenCalledTimes(1));
  await Promise.resolve();
  await Promise.resolve();
  expect(boardDetailSpy).not.toHaveBeenCalled();

  resolveItems({
    view: "recommended",
    window: "3d",
    total: 1,
    next_offset: null,
    items: [recItem],
  });

  await waitFor(() => expect(postingSpy).toHaveBeenCalledWith("opp_explore_only", "3d", expect.any(AbortSignal)));
  expect(await screen.findByRole("heading", { name: "Explore-Only Role" })).toBeTruthy();
  expect(screen.getByText(/Found earlier, so it.s in All roles\./)).toBeTruthy();
  expect(boardDetailSpy).not.toHaveBeenCalled();
  expect(consoleError).not.toHaveBeenCalled();
});

it("removes a dismissed role at once, before the list reloads", async () => {
  vi.spyOn(discovery, "collectionProgress").mockResolvedValue({ status: "idle" });
  vi.spyOn(discovery, "options").mockResolvedValue(options);
  vi.spyOn(discovery, "counts").mockResolvedValue({ recommended: 2, active: 0 });
  const other = { ...recItem, opportunity_id: "opp_other", title: "Another Role" };
  vi.spyOn(discovery, "items")
    .mockResolvedValueOnce({ view: "recommended", window: "3d", total: 2, next_offset: null, items: [recItem, other] })
    .mockReturnValue(new Promise<Page>(() => {}));
  vi.spyOn(discovery, "addCollected").mockResolvedValue({ status: "added", opportunity_id: recItem.opportunity_id, reason: null });
  const act = vi.spyOn(discovery, "act").mockResolvedValue({} as never);
  vi.spyOn(discovery, "counts").mockResolvedValueOnce({ recommended: 2, active: 0 }).mockReturnValue(new Promise(() => {}));
  render(<MemoryRouter initialEntries={["/opportunities?view=recommended"]}><Opportunities /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "Dismiss" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: `View ${recItem.title}` })).toBeNull());
  expect(screen.getByRole("button", { name: "View Another Role" })).toBeTruthy();
  expect(screen.getByText("For you (1)")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Undo" }));
  expect(await screen.findByRole("link", { name: "Saved" })).toBeTruthy();
  expect(act).toHaveBeenLastCalledWith(recItem.opportunity_id, "restore");
  expect(screen.getByText("Saved (1)")).toBeTruthy();
});

it("shows collection and evaluation failures while keeping collected results listed", async () => {
  const collect = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "completed", checked: 2, total: 2 });
  vi.spyOn(discovery, "collectionProgress").mockResolvedValue({
    status: "completed",
    checked: 2,
    total: 2,
    failed: 1,
    failure: {
      reason: "bad_source",
      message: "Synthetic collection source could not be read.",
      actions: ["retry", "open_workspace"],
      retry_after: null,
    },
    evaluation: {
      status: "failed",
      failure: {
        reason: "usage_limit",
        message: "Synthetic evaluation usage limit reached.",
        actions: ["retry", "open_workspace"],
        retry_after: null,
      },
    },
  });
  vi.spyOn(discovery, "options").mockResolvedValue(options);
  vi.spyOn(discovery, "counts").mockResolvedValue({ active: 1, home: 0 });
  vi.spyOn(discovery, "items").mockResolvedValue({ view: "active", total: 1, next_offset: null, items: [item] });
  vi.spyOn(discovery, "item").mockResolvedValue({
    ...item,
    requests: [],
    screening: null,
    snapshot: null,
    added_text: null,
  } as BoardDetail);

  render(
    <MemoryRouter initialEntries={["/opportunities?view=active"]}>
      <Opportunities />
    </MemoryRouter>,
  );

  // The collected result stays listed underneath the failure notices.
  expect(await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" })).toBeTruthy();
  expect(screen.getByText("Synthetic collection source could not be read.")).toBeTruthy();
  expect(screen.getByText("Synthetic evaluation usage limit reached.")).toBeTruthy();
  expect(screen.getAllByRole("link", { name: "Open Settings" }).length).toBeGreaterThan(0);
  expect(collect).not.toHaveBeenCalled();

  fireEvent.click(screen.getAllByRole("button", { name: "Retry" })[0]);
  await waitFor(() => expect(collect).toHaveBeenCalledTimes(1));
});

it("shows a page evaluation_failure while keeping recommended results listed", async () => {
  vi.spyOn(discovery, "collectionProgress").mockResolvedValue({ status: "idle" });
  vi.spyOn(discovery, "options").mockResolvedValue(options);
  vi.spyOn(discovery, "counts").mockResolvedValue({ recommended: 1, active: 0 });
  vi.spyOn(discovery, "items").mockResolvedValue({
    view: "recommended",
    window: "7d",
    total: 1,
    next_offset: null,
    items: [recItem],
    evaluation_failure: {
      reason: "empty_result",
      message: "Synthetic page evaluation returned no results.",
      actions: ["retry"],
      retry_after: null,
    },
  });

  render(
    <MemoryRouter initialEntries={["/opportunities?view=recommended&window=7d"]}>
      <Opportunities />
    </MemoryRouter>,
  );

  expect(await screen.findByRole("button", { name: "View Robotics Software Intern" })).toBeTruthy();
  expect(screen.getByText("Synthetic page evaluation returned no results.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
});

it("pauses a running collection, shows where it stopped and resumes it", async () => {
  const resume = vi.spyOn(discovery, "collect").mockResolvedValue({ status: "running", checked: 12, total: 30 });
  const pause = vi.spyOn(discovery, "pauseCollection").mockResolvedValue({ status: "pausing", checked: 12, total: 30 });
  const { progress, items } = setup();
  await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" });
  progress.mockResolvedValue({ status: "running", checked: 12, total: 30 });
  fireEvent.click(screen.getByRole("button", { name: "Check for new roles" }));
  const button = await screen.findByRole("button", { name: "Pause" });
  progress.mockResolvedValue({ status: "paused", checked: 12, total: 30 });
  fireEvent.click(button);

  expect(await screen.findByText(/Paused · 12 of 30 sources checked\./)).toBeTruthy();
  expect(pause).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("button", { name: /Pause|Pausing/ })).toBeNull();
  // What was collected before the pause is read again.
  await waitFor(() => expect(items).toHaveBeenCalledTimes(2));

  progress.mockResolvedValue({ status: "running", checked: 12, total: 30 });
  fireEvent.click(screen.getByRole("button", { name: "Continue checking" }));
  expect(await screen.findByRole("button", { name: "Pause" })).toBeTruthy();
  expect(resume).toHaveBeenCalledTimes(2);
});

it("saves a role from All roles without leaving the list", async () => {
  const { items } = setup("explore");
  const { why: _why, ...role } = { ...recItem, opportunity_id: "opp_stay", title: "Bench Intern" };
  items.mockResolvedValue({ view: "explore", total: 1, next_offset: null, items: [role] } as never);
  await screen.findByRole("button", { name: "View Synthetic <b>Intern</b>" });
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "bench" } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  const add = vi.spyOn(discovery, "addCollected").mockResolvedValue({ status: "added", opportunity_id: "opp_stay", reason: null });
  fireEvent.click(await screen.findByRole("button", { name: "Save" }));
  expect(await screen.findByRole("button", { name: "Open in Saved" })).toBeTruthy();
  expect(add).toHaveBeenCalledWith("opp_stay");
  expect(screen.getByRole("button", { name: "Start application" })).toBeTruthy();
  expect(screen.getByRole("tab", { name: /All roles/ }).getAttribute("aria-selected")).toBe("true");
});
