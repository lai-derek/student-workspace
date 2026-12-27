import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { resetNotificationsForTests } from "../notifications";
import type { Facts, Filters, Result, Review, Run, SavedSearch } from "./client";
import FindPanel from "./FindPanel";
import { resetSavedSearchesForTests } from "./SavedSearches";
import { resetSkillsForTests } from "./Skills";
import { resetFinderForTests, start } from "./store";

const filters: Filters = {
  location: "Los Angeles", term: "summer 2027", interests: ["hardware"], category: null, kinds: ["role", "company"],
  engagement: ["internship"], level: null, smaller_companies: false, hands_on: false, include_closed: false,
};
const facts = (over: Partial<Facts> = {}): Facts => ({
  role_type: "intern", fields: ["hardware"], location: "Torrance, CA", location_source: "posting", metro: "Greater Los Angeles",
  remote: false, pay: null, opening: "listed", term: "unknown", experience: [], ...over,
});
const evidence = (value: string) => ({ value, source: null });
const role = (id: string, title: string): Result => ({
  id, kind: "role", origin: "web", employer: "Synthetic Labs", company_id: "co_1", title, official_url: null, source_url: null,
  source: "web-search", observed_at: null, evidence: { location: evidence("Torrance, CA"), size: evidence("unknown"), work: evidence("") },
  opening: "listed", facts: facts(), via: "description", disagrees: [],
});
const company: Result = {
  ...role("co_1111111111111111", ""), kind: "company", title: null, employer: "Synthetic Small Labs", opening: "no-opening-found",
  facts: facts({ role_type: "company", opening: "no-opening-found" }),
};
const first = role("opp_aaaaaaaaaaaaaaaa", "Hardware Test Intern");
const second = role("opp_bbbbbbbbbbbbbbbb", "Analog Bench Intern");
const review: Review = {
  mode: "ai", status: "ok", line: null, warning: false, model: "fake-model", at: "2026-12-22T00:00:00Z", verdict: "Two fits.",
  matches: [{ result_id: first.id, why: "Bench work.", uses: [] }, { result_id: second.id, why: "Analog bench.", uses: [] }],
  also_consider: [],
  companies: [{ result_id: company.id, why: "Small analog lab nearby; no role listed yet." }],
  passes: [{ pass: "skim", ok: true, entries: 300, chosen: 30 }, { pass: "read", ok: true, roles: 30 }],
  used_choices: true,
};
const run = (over: Partial<Run> = {}): Run => ({
  id: "find_0123456789abcdef", status: "done", mode: "combined", filters, origins: {}, notes: [], request_text: "hardware near LA",
  sources: { local: { status: "ok" } }, results: [first, second, company], explanation: null,
  usage: { searches: 0, pages: 0, calls: 0 }, review, left_out: {}, ...over,
});
const search = (over: Partial<SavedSearch> = {}): SavedSearch => ({
  id: "saved_0123456789abcdef", name: "hardware near LA", text: "hardware near LA", weekly: false, max_web_calls: 30,
  created_at: "2026-12-22T00:00:00Z", last_run: null, last_run_id: null, last_status: null, new: [], next_run: null, ...over,
});

let calls: { url: string; method: string; body: unknown }[] = [];
function stub(handlers: Record<string, (body: unknown) => unknown>) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({ url, method: options?.method ?? "GET", body });
    const key = Object.keys(handlers).sort((a, b) => b.length - a.length).find((suffix) => url.endsWith(suffix) || url.split("?")[0].endsWith(suffix));
    if (!key) return Response.json({ detail: "not stubbed" }, { status: 404 });
    return Response.json(handlers[key](body));
  }));
}

const common = {
  "/finder/settings": () => ({ external_search: true, configured: true, provider: "Exa", price_note: "" }),
  "/finder/runs/find_0123456789abcdef/applications": () => ({ links: {} }),
  "/finder/runs/find_0123456789abcdef/skills": () => ({ roles: 2, usable: 0, excluded: {}, skills: [], more: 0, note: null, scope: "" }),
  "/finder/skills": () => [],
};

async function open(handlers: Record<string, (body: unknown) => unknown>) {
  stub({ ...common, "/finder/saved-searches": () => [], ...handlers });
  render(
    <MemoryRouter initialEntries={["/opportunities"]}>
      <Routes><Route path="/opportunities" element={<FindPanel />} /></Routes>
    </MemoryRouter>,
  );
  await start({ text: "hardware near LA", filters });
}

beforeEach(() => {
  resetFinderForTests(20);
  resetSkillsForTests();
  resetSavedSearchesForTests();
  resetNotificationsForTests();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("names companies worth emailing apart from openings, and adds one to Outreach only when asked", async () => {
  await open({
    "/finder/runs": () => run(),
    "/finder/saved": () => ({ status: "saved", item: { id: company.id, links: { outreach_id: "org_1" }, target: { kind: "company" } } }),
  });
  const list = await screen.findByRole("list", { name: "Companies worth emailing" });
  expect(within(list).getByText("Synthetic Small Labs")).toBeTruthy();
  expect(within(list).getByText(/No matching role listed/)).toBeTruthy();
  expect(calls.some((call) => call.url.endsWith("/finder/saved") && call.method === "POST")).toBe(false);
  fireEvent.click(within(list).getByRole("button", { name: "Add to Outreach" }));
  await within(list).findByRole("button", { name: "In Outreach" });
  expect(calls.find((call) => call.url.endsWith("/finder/saved"))?.body).toEqual({ run_id: run().id, result_id: company.id, idea: null });
  expect(screen.getByText(/skimmed 300 roles and read 30 in full, guided by your recent choices/)).toBeTruthy();
});

it("puts companies first when the search was for companies", async () => {
  await open({ "/finder/runs": () => run({ filters: { ...filters, kinds: ["company"] } }) });
  const list = await screen.findByRole("list", { name: "Companies worth emailing" });
  expect(list.closest("details")).toBeNull();
  const roles = screen.getByRole("list", { name: "Matches" });
  expect(list.compareDocumentPosition(roles) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

it("sends a follow-up, shows the reply and keeps the earlier result one click away", async () => {
  let current = run();
  await open({
    "/finder/runs": () => current,
    "/finder/runs/find_0123456789abcdef": () => current,
    "/finder/runs/find_0123456789abcdef/follow-up": (body) => {
      current = run({
        follow_ups: [{ text: (body as { text: string }).text, reply: "Choosing smaller companies.", action: "review", at: "2026-12-22T01:00:00Z", round: 1 }],
        rounds: [{ label: "hardware near LA", at: review.at!, review }],
        review: { ...review, verdict: "One small fit.", matches: [{ result_id: second.id, why: "Smaller team.", uses: [] }] },
      });
      return current;
    },
  });
  await screen.findByRole("list", { name: "Matches" });
  fireEvent.change(screen.getByRole("textbox", { name: "Ask about these results" }), { target: { value: "smaller companies" } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText("Choosing smaller companies.")).toBeTruthy();
  expect(await screen.findByText("One small fit.")).toBeTruthy();
  const earlier = screen.getByRole("group", { name: "Earlier results" });
  fireEvent.click(within(earlier).getByRole("button", { name: "Your request" }));
  expect(await screen.findByText("Two fits.")).toBeTruthy();
  expect(screen.getByText("An earlier result of this search.")).toBeTruthy();
  fireEvent.click(within(earlier).getByRole("button", { name: "Back to the latest" }));
  expect(await screen.findByText("One small fit.")).toBeTruthy();
});

it("saves a search, turns on its weekly run with its own limit, and shows only new roles", async () => {
  let saved: SavedSearch[] = [];
  const weekly = run({
    id: "find_fedcba9876543210", saved_search: "saved_0123456789abcdef", saved_search_name: "hardware near LA",
    only_new: [second.id], created_at: "2026-12-29T09:00:00Z",
  });
  await open({
    "/finder/runs": () => run(),
    "/finder/saved-searches": (body) => {
      if (body) saved = [search()];
      return body ? saved[0] : saved;
    },
    "/finder/saved-searches/saved_0123456789abcdef": (body) => {
      saved = [search({ ...(body as object), last_run: "2026-12-29T09:00:00Z", last_run_id: weekly.id, new: [second.id] })];
      return saved[0];
    },
    "/finder/runs/find_fedcba9876543210": () => weekly,
  });
  await screen.findByRole("list", { name: "Matches" });
  fireEvent.click(screen.getByRole("button", { name: "Save this search" }));
  const weeklyBox = await screen.findByRole("checkbox", { name: "Run weekly" });
  expect((weeklyBox as HTMLInputElement).checked).toBe(false); // off until turned on
  fireEvent.click(weeklyBox);
  await waitFor(() => expect((screen.getByRole("checkbox", { name: "Run weekly" }) as HTMLInputElement).checked).toBe(true));
  expect(calls.find((call) => call.url.endsWith("/saved-searches/saved_0123456789abcdef"))?.body).toEqual({ weekly: true });
  fireEvent.click(screen.getByRole("button", { name: "1 new role" }));
  expect(await screen.findByText(/Weekly run of “hardware near LA” on Dec 29, 2026: 1 new role/)).toBeTruthy();
  const matches = screen.getByRole("list", { name: "Matches" });
  expect(within(matches).queryByText("Hardware Test Intern")).toBeNull();
  expect(within(matches).getByText("Analog Bench Intern")).toBeTruthy();
});

it("offers only Remove for a saved search that can't be read, and says when a weekly run failed", async () => {
  await open({
    "/finder/runs": () => run(),
    "/finder/saved-searches": () => [
      search({ last_run: "2026-12-29T09:00:00Z", last_status: "failed", weekly: true }),
      search({ id: "saved_0000000000000000", name: "A saved search that can't be read", damaged: true }),
    ],
  });
  expect(await screen.findByText(/Last run Dec 29, 2026 \(it failed\)/)).toBeTruthy();
  const damaged = screen.getByText("A saved search that can't be read").closest("li")!;
  expect(within(damaged).queryByRole("checkbox")).toBeNull();
  expect(within(damaged).getByRole("button", { name: "Remove" })).toBeTruthy();
});

it("shows what Find learned from choices, and lets the student correct and clear it", async () => {
  let summary = { text: "Dismissed as too senior (2): Staff Engineer at Synthetic Labs.", edited: false, choices: 3, enough: true, cleared_at: null, window_days: 90, min_choices: 3 };
  await open({
    "/finder/runs": () => run(),
    "/finder/choices": (body) => {
      if (body) summary = { ...summary, text: (body as { text: string }).text, edited: true };
      return summary;
    },
    "/finder/choices/clear": () => ({ ...summary, text: null, edited: false, choices: 0, enough: false }),
  });
  await screen.findByRole("list", { name: "Matches" });
  const label = screen.getByText("What Find learned from your choices");
  fireEvent.click(label);
  const box = label.closest("details")!;
  expect(await within(box).findByText(/Dismissed as too senior \(2\)/)).toBeTruthy();
  fireEvent.click(within(box).getByRole("button", { name: "Correct it" }));
  fireEvent.change(within(box).getByRole("textbox", { name: "In your own words" }), { target: { value: "Small hardware teams only." } });
  fireEvent.click(within(box).getByRole("button", { name: "Save" }));
  expect(await within(box).findByText("Small hardware teams only.")).toBeTruthy();
  expect(within(box).getByText("In your words.")).toBeTruthy();
  fireEvent.click(within(box).getByRole("button", { name: "Clear" }));
  expect(await within(box).findByText("Nothing yet.")).toBeTruthy();
});

it("counts skills across recent searches, with the roles behind each count", async () => {
  await open({
    "/finder/runs": () => run(),
    "/finder/runs/find_0123456789abcdef/skills": () => ({ roles: 2, usable: 2, excluded: {}, skills: [], more: 0, note: "No skill appears in more than one of these roles.", scope: "These roles from this search only." }),
    "/finder/skills/recent": () => ({
      roles: 5, usable: 4, read_by_ai: 3, excluded: {}, more: 0, note: null, searches: 2,
      scope: "Roles from your searches in the last 30 days (2 searches), each role once.",
      skills: [{ skill: "Bench measurement", roles: 2, required: 2, preferred: 0, profile_evidence: null, sources: [
        { role_id: first.id, title: "Hardware Test Intern", employer: "Synthetic Labs", url: null, observed_at: null, level: "required" },
        { role_id: "opp_cccccccccccccccc", title: "Older Bench Intern", employer: "Synthetic Co", url: null, observed_at: null, level: "required" },
      ] }],
    }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Recent searches" }));
  const count = await screen.findByRole("button", { name: "Bench measurement · 2 of 4 roles" });
  fireEvent.click(count);
  expect(await screen.findByText(/Older Bench Intern/)).toBeTruthy();
  expect(screen.getByText(/which isn't the same as not having it/)).toBeTruthy();
});

it("shows a saved search by its whole request, keeps a name the student gave, and leaves weekly runs off", async () => {
  const request = "Summer 2027 hardware internships near LA, hands-on at small teams, no pure software.";
  const long = `${request} ${"Prefer analog bench work, test fixtures and board bring-up over firmware. ".repeat(2)}`.trim();
  await open({
    "/finder/runs": () => run(),
    "/finder/saved-searches": () => [
      search({ id: "saved_aaaaaaaaaaaaaaaa", name: request, text: request, named: false }),
      search({ id: "saved_bbbbbbbbbbbbbbbb", name: "LA hardware", text: request, named: true }),
      search({ id: "saved_cccccccccccccccc", name: long, text: long, named: false }),
    ],
  });
  const items = (await screen.findByText(request)).closest("ul")!.querySelectorAll(":scope > li");
  expect(items.length).toBe(3);
  // The request in full, not cut at 80 characters, and the student's own label as they gave it.
  expect(within(items[0] as HTMLElement).getByText(request)).toBeTruthy();
  expect(within(items[1] as HTMLElement).getByText("LA hardware")).toBeTruthy();
  // A very long request shows its start; the whole of it is one press away, by mouse or keyboard.
  const third = items[2] as HTMLElement;
  expect(within(third).queryByText(long)).toBeNull();
  const more = within(third).getByRole("button", { name: "Show the whole request" });
  expect(more.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(more);
  expect(within(third).getByText(long)).toBeTruthy();
  expect(within(third).getByRole("button", { name: "Show less" }).getAttribute("aria-expanded")).toBe("true");
  for (const box of screen.getAllByRole("checkbox", { name: "Run weekly" })) expect((box as HTMLInputElement).checked).toBe(false);
});

it("shows each earlier result with its own count and list, a legacy one without a total, and the latest again", async () => {
  const third = role("opp_cccccccccccccccc", "Board Bring-up Intern");
  const reviewOf = (verdict: string, ids: string[]): Review => ({
    ...review, verdict, matches: ids.map((id) => ({ result_id: id, why: "Fit.", uses: [] })), companies: [],
  });
  const current = run({
    results: [first, second, company, third],
    left_out: { "outside the area": 1 },
    review: reviewOf("Latest pick.", [third.id]),
    rounds: [
      // Kept before rounds recorded their results: only the review.
      { label: "hardware near LA", at: "2026-12-22T00:00:00Z", review: reviewOf("Legacy pick.", [first.id]) },
      {
        label: "more like the first", at: "2026-12-22T01:00:00Z", review: reviewOf("Original pick.", [first.id]),
        count: 2, result_ids: [second.id, first.id], left_out: {}, duplicates: 0,
      },
      {
        label: "smaller companies", at: "2026-12-22T02:00:00Z", review: reviewOf("Re-review pick.", [second.id]),
        count: 3, result_ids: [first.id, second.id, company.id], left_out: {}, duplicates: 0,
      },
    ],
    follow_ups: [],
  });
  const skills = (roles: number) => () => ({ roles, usable: roles, excluded: {}, skills: [], more: 0, note: null, scope: "" });
  await open({
    "/finder/runs": () => current,
    "/finder/runs/find_0123456789abcdef/skills": skills(4),
    "/finder/runs/find_0123456789abcdef/skills?round=1": skills(2),
  });
  expect(await screen.findByText("Latest pick.")).toBeTruthy();
  expect(await screen.findByText(/Counted in the 4 roles from/)).toBeTruthy();
  const allSummary = () => document.querySelector(".finder-all summary")!.textContent!;
  const listed = () => [...document.querySelectorAll(".finder-all .finder-results > li strong")].map((node) => node.textContent);
  expect(allSummary()).toBe("All 4 results");

  const earlier = screen.getByRole("group", { name: "Earlier results" });
  fireEvent.click(within(earlier).getByRole("button", { name: "“more like the first”" }));
  expect(await screen.findByText("Original pick.")).toBeTruthy();
  expect(allSummary()).toBe("All 2 results of this earlier result");
  expect(listed()).toEqual(["Analog Bench Intern", "Hardware Test Intern"]);
  // Its skills are counted in its own roles, not the latest result's.
  expect(await screen.findByText(/Counted in the 2 roles from/)).toBeTruthy();

  fireEvent.click(within(earlier).getByRole("button", { name: "“smaller companies”" }));
  expect(await screen.findByText("Re-review pick.")).toBeTruthy();
  expect(allSummary()).toBe("All 3 results of this earlier result");
  expect(listed()).toEqual(["Hardware Test Intern", "Analog Bench Intern", "Synthetic Small Labs"]);

  // A round kept before its list was: its shortlist shows, its total doesn't, and the list says what it covers.
  fireEvent.click(within(earlier).getByRole("button", { name: "Your request" }));
  expect(await screen.findByText("Legacy pick.")).toBeTruthy();
  expect(allSummary()).toBe("All 4 results found so far, including later searches");

  fireEvent.click(within(earlier).getByRole("button", { name: "Back to the latest" }));
  expect(await screen.findByText("Latest pick.")).toBeTruthy();
  expect(allSummary()).toBe("All 4 results");
});
