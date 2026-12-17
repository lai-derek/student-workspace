import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App";

vi.mock("./pages/Studio", () => ({ default: () => null }));

const tools = "/api/tools/opportunity-discovery";
const home = {
  items: [{
    opportunity_id: "opp_1", title: "Sensor Intern", organization: "Example Labs", location_text: "Remote",
    compensation_text: null, canonical_url: "https://jobs.example.invalid/1", why: "Good fit.", deadline: null,
    urgent: false, posted_on: null, found_at: null, changed_at: null, company_id: null, contact_count: 0,
    watched: false, assessment: null, assessment_state: null,
  }],
  window: "3d", baseline: null, as_of: "2035-08-10T18:00:00Z", collection: {}, evaluation: null,
  auto_evaluate: true, errors: {}, follow_ups: [], drafts: [],
};

type Answer = (url: string) => unknown;

/** A synthetic server. `answer` overrides a reply; returning undefined keeps the default. */
function serve(answer: Answer = () => undefined) {
  const calls: string[] = [];
  const fetcher = vi.fn(async (url: string) => {
    calls.push(url);
    const given = await answer(url);
    if (given !== undefined) return Response.json(given);
    if (url === "/api/sections") {
      return Response.json(["home", "applications", "resumes", "opportunities"].map((id) => ({
        id, label: id[0].toUpperCase() + id.slice(1), path: "/" + id, error: null,
      })));
    }
    if (url.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (url.endsWith("/document")) return Response.json({ files: [], document: null });
    if (url === "/api/applications" || url.startsWith("/api/applications?")) {
      return Response.json({ applications: [], problems: [], duplicates: [], folders: [], statuses: [] });
    }
    if (url.startsWith("/api/studio/resumes")) return Response.json([]);
    if (url === `${tools}/collection`) return Response.json({ status: "idle" });
    if (url.startsWith(`${tools}/home`)) return Response.json(home);
    if (url === `${tools}/options`) {
      return Response.json({
        availability: [], statuses: [], board_states: [], routes: [], engagement_types: [],
        screening_states: [], lanes: [],
      });
    }
    if (url.startsWith(`${tools}/items`)) {
      const view = new URLSearchParams(url.split("?")[1]).get("view");
      return Response.json({ view, items: [], total: 0, next_offset: null, availability_notes: [] });
    }
    return Response.json({});
  });
  vi.stubGlobal("fetch", fetcher);
  return calls;
}

const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
const nav = () => within(screen.getByRole("navigation", { name: "Sections" }));
const go = (label: string) => fireEvent.click(nav().getByRole("link", { name: label }));
const application = {
  application_id: "app_1", title: "Controls Intern", path: "applications/controls", status: "in-progress",
  open: true, archived: false, opportunity_id: null, opportunity: null, history: [], interview_on: null,
  next_action: null, posting: null, deadline: null, effective_deadline: null, resume: null, link: null,
  notes: [], updated_at: "2035-01-01", files: [], submissions: [], documents: [], requests: [], request_problems: [], preparation: null,
};
const onScreen = (element: Element) => element.closest("[hidden]") === null;
const count = (calls: string[], start: string) => calls.filter((url) => url.startsWith(start)).length;

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("shows Home's previous content at once on return, then refreshes it quietly", async () => {
  let release!: () => void;
  let held = false;
  const calls = serve((url) => {
    if (!held || !url.startsWith(`${tools}/home`)) return undefined;
    return new Promise((resolve) => {
      release = () => resolve({ ...home, items: [{ ...home.items[0], title: "Newer Intern" }] });
    });
  });
  open("/home");
  const heading = await screen.findByRole("heading", { name: "Sensor Intern" });
  await nav().findByRole("link", { name: "Applications" });
  go("Applications");
  await screen.findByText("No open applications");
  expect(onScreen(heading)).toBe(false);

  held = true;
  const before = count(calls, `${tools}/home`);
  go("Home");
  expect(screen.getByRole("heading", { name: "Sensor Intern" })).toBe(heading);
  expect(onScreen(heading)).toBe(true);
  expect(screen.queryAllByText(/^Loading/).filter(onScreen)).toEqual([]);
  expect(count(calls, `${tools}/home`)).toBe(before + 1);

  await act(async () => release());
  expect(await screen.findByRole("heading", { name: "Newer Intern" })).toBeTruthy();
});

it("stops a section's polling while it is hidden and resumes it on return", async () => {
  vi.useFakeTimers();
  const calls = serve((url) => (url === `${tools}/collection` ? { status: "running" } : undefined));
  const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
  const polls = () => count(calls, `${tools}/collection`);
  open("/home");
  await pass(4100);
  expect(polls()).toBeGreaterThan(1);

  go("Applications");
  await pass(0);
  const whenHidden = polls();
  await pass(20_000);
  expect(polls()).toBe(whenHidden);

  go("Home");
  await pass(0);
  const onReturn = polls();
  expect(onReturn).toBeGreaterThan(whenHidden);
  await pass(2100);
  expect(polls()).toBeGreaterThan(onReturn);
});

it("keeps a section's filters, form input and URL parameters across a sidebar return", async () => {
  const calls = serve();
  open("/opportunities?view=explore");
  const search = await screen.findByRole<HTMLInputElement>("searchbox", { name: "Search opportunities" });
  fireEvent.change(search, { target: { value: "not applied yet" } });
  await nav().findByRole("link", { name: "Applications" });
  go("Applications");
  fireEvent.change(await screen.findByRole("searchbox", { name: "Search applications" }), {
    target: { value: "firmware" },
  });

  go("Opportunities");
  expect(screen.getByRole("tab", { name: "Explore" }).getAttribute("aria-selected")).toBe("true");
  expect(search.value).toBe("not applied yet");
  expect(onScreen(search)).toBe(true);
  // The hidden board never saw the Applications URL, so it did not reset to its default view.
  expect(calls.some((url) => url.startsWith(`${tools}/items?view=recommended`))).toBe(false);

  go("Applications");
  expect(screen.getByRole<HTMLInputElement>("searchbox", { name: "Search applications" }).value).toBe("firmware");
});

it("restores a section's scroll position on return", async () => {
  serve();
  let scrollY = 0;
  vi.spyOn(window, "scrollY", "get").mockImplementation(() => scrollY);
  const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(((_x: number, y: number) => {
    scrollY = y;
  }) as typeof window.scrollTo);
  open("/home");
  await screen.findByRole("heading", { name: "Sensor Intern" });
  scrollY = 640;
  fireEvent.scroll(window);

  await nav().findByRole("link", { name: "Applications" });
  go("Applications");
  expect(scrollY).toBe(0);
  go("Home");
  expect(scrollTo).toHaveBeenLastCalledWith(0, 640);
});

it("opens the resume form when an application asks for one after Resumes was visited", async () => {
  serve((url) => {
    if (url === "/api/applications/app_1") return application;
    if (url.startsWith("/api/applications?")) {
      return { applications: [application], problems: [], duplicates: [], folders: [], statuses: [] };
    }
    return undefined;
  });
  open("/resumes");
  await screen.findByText("No resumes yet");
  expect(screen.queryByLabelText(/^Resume name/)).toBeNull();
  await nav().findByRole("link", { name: "Home" });
  go("Home");
  fireEvent.click(await screen.findByRole("link", { name: "Controls Intern" }));
  // Follow the application's link for a new resume.
  fireEvent.click(await screen.findByRole("link", { name: "New" }));
  const name = await screen.findByLabelText<HTMLInputElement>(/^Resume name/);
  expect(name.value).toBe("Controls Intern");

  // A sidebar return leaves the form as the student left it.
  fireEvent.change(name, { target: { value: "Controls resume" } });
  go("Home");
  go("Resumes");
  expect(screen.getByLabelText<HTMLInputElement>(/^Resume name/).value).toBe("Controls resume");
});

it("keeps a deep-linked posting and its input when the refresh on return fails", async () => {
  let fail = false;
  const item = {
    ...home.items[0], opportunity_id: "opp_9", title: "Linked Intern", on_board: false,
    review_status: "unreviewed", provenance: [],
  };
  const calls = serve((url) => {
    if (!url.startsWith(`${tools}/posting/opp_9`)) return undefined;
    if (fail) throw new Error("Posting refresh failed");
    return { source: "collected", item, location: "recommended", location_label: "Recommended" };
  });
  open("/opportunities?view=recommended&item=opp_9");
  const heading = await screen.findByRole("heading", { name: "Linked Intern" });
  await nav().findByRole("link", { name: "Applications" });
  go("Applications");

  fail = true;
  go("Opportunities");
  expect(await screen.findByText("Posting refresh failed")).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Linked Intern" })).toBe(heading);
  expect(count(calls, `${tools}/posting/opp_9`)).toBe(2);
});

it.each([
  ["/applications/app_1", "Controls Intern"],
  ["/assistant/runs/airun_1", "Run review"],
])("renders the deep link %s", async (path, text) => {
  serve((url) => {
    if (url === "/api/applications/app_1") return application;
    if (url === "/api/ai/runs/airun_1") return { id: "airun_1", kind: "chat", status: "completed", proposals: [] };
    return undefined;
  });
  open(path);
  expect((await screen.findAllByText(text)).length).toBeGreaterThan(0);
  expect(screen.queryByRole("heading", { name: "Page not found" })).toBeNull();
});

function Where() {
  const { pathname, search, hash } = useLocation();
  return <output aria-label="Location">{pathname + search + hash}</output>;
}

it.each([
  ["/applications/app_1/drafting", "/applications/app_1#prepare"],
  ["/applications/app_1/drafting#answers", "/applications/app_1#answers"],
  ["/applications/app_1/drafting?wording=x", "/applications/app_1?wording=x#prepare"],
])("sends the old drafting link %s to the application page, at its section", async (path, landing) => {
  serve((url) => (url === "/api/applications/app_1" ? application : undefined));
  render(<MemoryRouter initialEntries={[path]}><App /><Where /></MemoryRouter>);
  expect((await screen.findAllByText("Controls Intern")).length).toBeGreaterThan(0);
  expect(screen.getByRole("status", { name: "Location" }).textContent).toBe(landing);
  expect(screen.getByRole("heading", { name: "Review and confirm" })).toBeTruthy();
});

it.each(["/nowhere", "/home/nowhere", "/workspace/nowhere"])("says the unknown path %s was not found", async (path) => {
  serve();
  open(path);
  expect(await screen.findByRole("heading", { name: "Page not found" })).toBeTruthy();
});
