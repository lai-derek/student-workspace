import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { resetNotificationsForTests } from "../notifications";
import type { Facts, Filters, Result, Review, Run } from "./client";
import FindPanel from "./FindPanel";
import { resetSkillsForTests } from "./Skills";
import { resetFinderForTests, start } from "./store";

const filters: Filters = {
  location: "Los Angeles", term: "summer 2027", interests: ["hardware"], category: null, kinds: ["role"],
  engagement: ["internship"], level: "beginner", smaller_companies: false, hands_on: false, include_closed: false,
};
const facts = (over: Partial<Facts> = {}): Facts => ({
  role_type: "intern", fields: ["hardware"], location: "El Segundo, CA", location_source: "posting", metro: "Greater Los Angeles",
  remote: false, pay: "$34 per hour", opening: "verified-opening", term: "unknown", experience: ["Bench Synth"], ...over,
});
const evidence = (value: string) => ({ value, source: null });
const result = (id: string, title: string, over: Partial<Result> = {}): Result => ({
  id, kind: "role", origin: "web", employer: "Synthetic Circuits", company_id: "co_1", title,
  official_url: `https://synthetic.invalid/jobs/${id}`, source_url: null, source: "web-search", observed_at: "2026-12-20T00:00:00Z",
  evidence: { location: evidence("El Segundo, CA"), size: evidence("unknown"), work: evidence("Analog hardware") },
  opening: "verified-opening", facts: facts(), via: "description", disagrees: [], ...over,
});
const intern = result("opp_aaaaaaaaaaaaaaaa", "Hardware Engineering Intern");
const gtm = result("opp_bbbbbbbbbbbbbbbb", "GTM Engineer, New Grad", {
  facts: facts({ role_type: "new-grad", location: "San Francisco, CA", metro: "Bay Area", pay: null }), disagrees: ["another role type"],
});
const sd = result("opp_cccccccccccccccc", "Analog Hardware Intern", { via: "explore-area", facts: facts({ location: "San Diego, CA", metro: "San Diego" }) });
const aiReview: Review = {
  mode: "ai", status: "ok", line: null, warning: false, model: "fake-model", at: "2026-12-21T00:00:00Z",
  matches: [{ result_id: intern.id, why: "Hands-on analog circuits work in El Segundo.", uses: ["Bench Synth"] }],
  also_consider: [{ result_id: sd.id, label: "Outside LA, but strong hardware fit", why: "Analog hardware in San Diego.", trade_off: "It's in San Diego." }],
};
const done = (review: Review, results = [intern, gtm, sd]): Run => ({
  id: "find_0123456789abcdef", status: "done", mode: "combined", filters, origins: {}, notes: [],
  sources: { local: { status: "ok" } }, results, explanation: null, usage: { searches: 0, pages: 0, calls: 0 },
  review, left_out: { "another role type": 1 },
});
const settings = { external_search: true, configured: true, provider: "Exa", price_note: "" };
const savedItem = (id: string) => ({
  status: "saved",
  item: {
    id, label: "", revision: 1, saved_at: "", updated_at: "", links: { board_id: "opp_board" + id.slice(-8), outreach_id: null },
    target: { kind: "role", employer: "Synthetic Circuits", title: "Hardware Engineering Intern", official_url: null, source_url: null, source: "", observed_at: null, opening: "listed", fit_summary: null },
    idea: { project_id: "", project_title: "", skill: "", experiment: "", deliverable: "", validation: "", notes: "", origin: "none" },
  },
});

let calls: { url: string; method: string; body: unknown }[] = [];
function stub(handlers: Record<string, (body: unknown) => unknown>) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({ url, method: options?.method ?? "GET", body });
    const key = Object.keys(handlers).find((suffix) => url.split("?")[0].endsWith(suffix));
    if (!key) return Response.json({ detail: "not stubbed" }, { status: 404 });
    const answer = handlers[key](body);
    if (answer instanceof Response) return answer;
    return Response.json(answer);
  }));
}

beforeEach(() => {
  resetFinderForTests(20);
  resetSkillsForTests();
  resetNotificationsForTests();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function showRun(review: Review, extra: Record<string, (body: unknown) => unknown> = {}, links = {}) {
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => done(review),
    "/finder/runs/find_0123456789abcdef/applications": () => ({ links }),
    "/finder/runs/find_0123456789abcdef/skills": () => ({ run_id: "x", roles: 3, usable: 0, excluded: {}, skills: [], more: 0, note: null, scope: "" }),
    "/finder/skills": () => [],
    ...extra,
  });
  render(
    <MemoryRouter initialEntries={["/opportunities"]}>
      <Routes>
        <Route path="/opportunities" element={<FindPanel />} />
        <Route path="/applications/:id" element={<p>Application page</p>} />
      </Routes>
    </MemoryRouter>,
  );
  await start({ text: "beginner internship I fit the profile for", filters });
  return await screen.findByRole("list", { name: "Matches" });
}

it("shows matches with why and experience, then also worth a look, with everything else collapsed", async () => {
  const matches = await showRun(aiReview);
  expect(within(matches).getByText("Hardware Engineering Intern")).toBeTruthy();
  expect(within(matches).getByText("Hands-on analog circuits work in El Segundo.")).toBeTruthy();
  expect(within(matches).queryByText("Worth mentioning: Bench Synth")).toBeNull();
  fireEvent.click(within(matches).getByRole("button", { name: "Details for Hardware Engineering Intern" }));
  expect(within(matches).getByText("Worth mentioning: Bench Synth")).toBeTruthy();
  expect(within(matches).queryByText("GTM Engineer, New Grad")).toBeNull();
  const also = screen.getByRole("list", { name: "Also worth a look" });
  expect(within(also).getByText("Outside LA, but strong hardware fit")).toBeTruthy();
  expect(within(also).getByText("Trade-off: It's in San Diego.")).toBeTruthy();
  const all = screen.getByText("All 3 results").closest("details")!;
  expect(all.open).toBe(false);
  // Every row says how it differs; the ones that agree come first.
  expect(within(all).getAllByText(/^Differs:/).length).toBeGreaterThan(0);
  expect(all.querySelector(".finder-results > li")!.textContent).not.toMatch(/Differs/);
  expect(screen.getByText(/Reviewed by fake-model/)).toBeTruthy();
});

it("says plainly when there's no AI, and warns when AI isn't available", async () => {
  const noAi: Review = { mode: "no-ai", status: "disconnected", line: "Connect AI for recommendations, including options outside your description.", warning: false, matches: [{ result_id: intern.id, why: null, uses: ["Bench Synth"] }], also_consider: [] };
  await showRun(noAi);
  expect(screen.getByText(/Connect AI for recommendations/)).toBeTruthy();
  expect(screen.queryByRole("list", { name: "Also worth a look" })).toBeNull();
  cleanup();
  resetFinderForTests(20);
  const limit: Review = { ...noAi, status: "limit", warning: true, line: "Today's AI limit is used up, so the AI hasn't reviewed these results." };
  await showRun(limit);
  expect((await screen.findByRole("alert")).textContent).toMatch(/hasn't reviewed these results/);
});

it("starts an application from a new role: saves it once, starts it and opens it", async () => {
  let starts = 0;
  await showRun(aiReview, {
    "/finder/saved": () => savedItem(intern.id),
    "/api/applications": () => (++starts, { application_id: "app_1", title: "Hardware Engineering Intern" }),
  });
  const button = screen.getAllByRole("button", { name: "Start application" })[0];
  fireEvent.click(button);
  fireEvent.click(button); // a double click starts one application
  expect(await screen.findByText("Application page")).toBeTruthy();
  expect(calls.filter((call) => call.url.endsWith("/finder/saved"))).toHaveLength(1);
  const posted = calls.filter((call) => call.url.endsWith("/api/applications") && call.method === "POST");
  expect(posted).toHaveLength(1);
  expect((posted[0].body as { opportunity_id: string }).opportunity_id).toBe("opp_boardaaaaaaaa");
});

it("doesn't save an already saved role again, and opens an existing application", async () => {
  await showRun(aiReview, { "/api/applications": () => ({ application_id: "app_2", title: "" }) }, {
    [intern.id]: { saved: true, board_id: "opp_board1", application_id: null },
    [sd.id]: { saved: true, board_id: "opp_board2", application_id: "app_existing" },
  });
  const also = screen.getByRole("list", { name: "Also worth a look" });
  const open = await within(also).findByRole("button", { name: "Open application" });
  fireEvent.click(open);
  expect(await screen.findByText("Application page")).toBeTruthy();
  expect(calls.some((call) => call.url.endsWith("/finder/saved"))).toBe(false);
  expect(calls.some((call) => call.url.endsWith("/api/applications") && call.method === "POST")).toBe(false);
});

it("keeps the role saved when the start fails, and offers Retry", async () => {
  let attempt = 0;
  await showRun(aiReview, {
    "/finder/saved": () => savedItem(intern.id),
    "/api/applications": () => (++attempt === 1 ? Response.json({ detail: "The workspace is busy." }, { status: 409 }) : { application_id: "app_3", title: "" }),
  });
  const matches = screen.getByRole("list", { name: "Matches" });
  fireEvent.click(within(matches).getByRole("button", { name: "Start application" }));
  const alert = await within(matches).findByRole("alert");
  expect(alert.textContent).toMatch(/The workspace is busy\. The role is saved\./);
  expect(within(matches).getByRole("button", { name: "Saved" })).toBeTruthy();
  fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Application page")).toBeTruthy();
  // The retry didn't save the role a second time.
  await waitFor(() => expect(calls.filter((call) => call.url.endsWith("/finder/saved"))).toHaveLength(1));
});

it("shows the verdict above Matches, and each card's own facts and posting age beside the AI's sentence", async () => {
  const fresh = { ...intern, facts: facts({ age_days: 3, posted: "2026-12-19" }) };
  const old = result("opp_dddddddddddddddd", "Board Test Intern", { facts: facts({ age_days: 40, posted: "2026-11-12" }) });
  const unknown = result("opp_eeeeeeeeeeeeeeee", "Lab Intern", { facts: facts({ age_days: null, first_seen: "2026-12-10" }) });
  const review: Review = {
    ...aiReview,
    verdict: "Three strong fits, one posted this week. Most small LA companies here don't list summer roles yet.",
    matches: [
      { result_id: fresh.id, why: "Hands-on analog work.", uses: [] },
      { result_id: old.id, why: "Board test work.", uses: [] },
      { result_id: unknown.id, why: "Lab work.", uses: [] },
    ],
    also_consider: [],
  };
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => done(review, [fresh, old, unknown]),
    "/finder/runs/find_0123456789abcdef/applications": () => ({ links: {} }),
    "/finder/runs/find_0123456789abcdef/skills": () => ({ run_id: "x", roles: 3, usable: 0, excluded: {}, skills: [], more: 0, note: null, scope: "" }),
    "/finder/skills": () => [],
  });
  render(<MemoryRouter><FindPanel /></MemoryRouter>);
  await start({ text: "hardware internships", filters });
  const matches = await screen.findByRole("list", { name: "Matches" });
  expect(screen.getByText(/Three strong fits, one posted this week/)).toBeTruthy();
  expect(within(matches).getByText("Posted 3 days ago")).toBeTruthy();
  expect(within(matches).getByText("Posted 40 days ago")).toBeTruthy();
  // An unknown date is never shown as old, and first seen is never shown as the posting date.
  expect(within(matches).getByText("Posting date unknown · first seen Dec 10")).toBeTruthy();
  // The app's own type, place, status and pay stay on the card next to the AI's words.
  expect(within(matches).getAllByText(/Internship · \$34\/hr/).length).toBe(3);
});

it("shows the agreeing results under a line when the AI recommends nothing", async () => {
  const review: Review = {
    ...aiReview,
    verdict: "Nothing here fits well yet.",
    matches: [],
    also_consider: [],
    fallback: { line: "The AI didn't recommend any of these results. These agree with every part of your request:", matches: [{ result_id: intern.id, why: null, uses: [] }] },
  };
  const list = await showRun(review).catch(() => null);
  expect(list).toBeNull(); // no AI matches list
  expect(await screen.findByText(/The AI didn't recommend any of these results/)).toBeTruthy();
  const agree = screen.getByRole("list", { name: "Agree with your request" });
  expect(within(agree).getByText("Hardware Engineering Intern")).toBeTruthy();
});

it("dismisses with or without a reason, and a reason can be taken back", async () => {
  const dismissed: unknown[] = [];
  const matches = await showRun(aiReview, {
    "/finder/dismiss": (body) => {
      dismissed.push(body);
      const { reason } = body as { reason?: string | null };
      return { id: intern.id, dismissed: true, reason: reason ?? null };
    },
  });
  const card = within(matches).getByText("Hardware Engineering Intern").closest("li")!;
  fireEvent.click(within(card).getByRole("button", { name: "Dismiss" }));
  expect(await within(card).findByText("Hidden from later searches.")).toBeTruthy();
  expect(dismissed[0]).toEqual({ id: intern.id, dismissed: true }); // no reason needed
  const reasons = within(card).getByRole("group", { name: "Why dismiss (optional)" });
  fireEvent.click(within(reasons).getByRole("button", { name: "Too senior" }));
  await waitFor(() => expect(within(reasons).getByRole("button", { name: "Too senior" }).getAttribute("aria-pressed")).toBe("true"));
  expect(dismissed[1]).toEqual({ id: intern.id, dismissed: true, reason: "too-senior" });
  fireEvent.click(within(reasons).getByRole("button", { name: "Clear reason" }));
  await waitFor(() => expect(within(reasons).getByRole("button", { name: "Too senior" }).getAttribute("aria-pressed")).toBe("false"));
  expect(dismissed[2]).toEqual({ id: intern.id, dismissed: true, reason: null });
});
