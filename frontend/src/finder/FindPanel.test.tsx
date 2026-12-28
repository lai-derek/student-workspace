import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { resetNotificationsForTests } from "../notifications";
import type { Filters, Result, Run } from "./client";
import FindPanel from "./FindPanel";
import { resetSkillsForTests } from "./Skills";
import { resetFinderForTests } from "./store";

const filters: Filters = {
  location: "Los Angeles", term: "summer 2027", interests: ["analog"], category: "engineering",
  kinds: ["role", "company"], engagement: [], smaller_companies: true, hands_on: true, include_closed: false,
};
const evidence = (value: string) => ({ value, source: null });
const role: Result = {
  id: "opp_0a1b2c3d4e5f60718293a4b5c6d7e8f9", kind: "role", origin: "collected", employer: "Example Circuits",
  company_id: "co_1", title: "Analog Hardware Intern", official_url: "https://careers.example-circuits.invalid/jobs/101",
  source_url: "https://board.example.invalid/jobs/101", source: "synthetic-board", observed_at: "2026-12-15T10:00:00Z",
  evidence: { location: evidence("Pasadena, CA"), size: evidence("unknown"), work: evidence("Analog prototypes") },
  opening: "listed", term: "summer-2027", pay: { text: "$32 per hour", unit: "hour" }, deadline: "2027-02-15",
  fit: {
    items: [
      { requirement: "Near Los Angeles", kind: "constraint", mandatory: true, posting_evidence: "Pasadena", profile_evidence: null, status: "supported" },
      { requirement: "Preferred: power supply design", kind: "preferred", mandatory: false, posting_evidence: "", profile_evidence: null, status: "missing-evidence" },
    ],
    supported: ["Near Los Angeles"], missing: ["Preferred: power supply design"], hard_conflicts: [], unknown: [],
    gap: "Preferred: power supply design", summary: "Supported: Near Los Angeles.",
  },
};
const company: Result = {
  ...role, id: "co_0123456789abcdef", kind: "company", origin: "web", employer: "Quiet Oscillator Works", title: null,
  official_url: "https://quiet-oscillator.invalid/", opening: "no-opening-found", fit: { ...role.fit!, summary: "Relevance only." },
};
const run = (status: Run["status"], results: Result[]): Run => ({
  id: "find_0123456789abcdef", status, mode: "combined", filters, origins: {}, notes: [],
  sources: { local: { status: "ok" }, web: { status: status === "running" ? "running" : "ok" } },
  results, explanation: null, usage: { searches: 0, pages: 0, calls: 0 },
});
const settings = { external_search: true, configured: true, provider: "Exa", price_note: "No price shown." };

let calls: { url: string; body: unknown }[] = [];
function stub(handlers: Record<string, (body: unknown) => unknown>) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({ url, body });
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

function view(node: React.ReactNode) {
  return render(<MemoryRouter>{node}</MemoryRouter>);
}

it("shows the last finished Find again when the app is reopened", async () => {
  stub({
    "/finder/settings": () => settings,
    "/finder/latest": () => ({ run: { ...run("done", [role]), request_text: "analog internships" } }),
  });
  view(<FindPanel />);
  expect(await screen.findByDisplayValue("analog internships")).toBeTruthy();
  expect(screen.getByText(/Finished\. 1 found/)).toBeTruthy();
});

it("keeps one run across Outreach and Opportunities, with no repeated start and no preflight", async () => {
  let polls = 0;
  const running = (): Run => ({ ...run("running", []), progress: [{ at: "", text: "Searching the web for “analog company Los Angeles”" }], trail: [{ at: "t1", action: "search", target: "analog company Los Angeles", status: "ok" }] });
  const read = { ...filters, kinds: ["company"], other_wants: ["small teams"] };
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => running(),
    "/finder/runs/find_0123456789abcdef": () =>
      ++polls < 3
        ? running()
        : { ...run("done", [role, company]), filters: read, origins: { location: "ai", interests: "ai", other_wants: "ai" }, notes: ['"this summer" read as Summer 2027.'] },
    "/finder/projects": () => [],
  });
  const first = view(<FindPanel companiesOnly />);
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "analog companies near Los Angeles, small teams" } });
  const find = screen.getByRole("button", { name: "Find" });
  fireEvent.click(find);
  fireEvent.click(find); // a double click starts one search
  // Nothing to approve: each query shows as it's sent, with no preflight.
  expect(await screen.findByText("Sent “analog company Los Angeles”")).toBeTruthy();
  expect(screen.queryByLabelText("What web search sends")).toBeNull();
  // The AI read the request in the run: its reading becomes the chips, labeled so.
  expect(await screen.findByText('"this summer" read as Summer 2027.')).toBeTruthy();
  expect((screen.getByLabelText(/^Location/) as HTMLInputElement).value).toBe("Los Angeles");
  expect(screen.getAllByText("read by AI").length).toBeGreaterThan(0);
  expect(within(screen.getByRole("group", { name: "Also wants" })).getByText("small teams")).toBeTruthy();
  const starts = calls.filter((call) => call.url.endsWith("/finder/runs"));
  expect(starts).toHaveLength(1);
  expect((starts[0].body as { filters: Filters }).filters.kinds).toEqual(["company"]);
  expect(calls.some((call) => call.url.endsWith("/estimate") || call.url.endsWith("/interpret"))).toBe(false);
  first.unmount(); // the student moves to another tab while it runs
  view(<FindPanel />);
  const list = await screen.findByRole("list", { name: "Shortlist" });
  expect(within(list).getByText("Analog Hardware Intern")).toBeTruthy();
  expect(calls.filter((call) => call.url.endsWith("/finder/runs"))).toHaveLength(1);
  // The next search here is for roles again, though the last one was for companies.
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  await waitFor(() => expect(calls.filter((call) => call.url.endsWith("/finder/runs"))).toHaveLength(2));
  const last = calls.filter((call) => call.url.endsWith("/finder/runs"))[1];
  expect((last.body as { filters: Filters }).filters.kinds).toEqual(["role", "company"]);
});

it("asks one question, and a Location typed by hand wins and survives a new request", async () => {
  let answer: Run = { ...run("question", []), question: "Which part of California, or anywhere?", reading: { mode: "ai", line: null, queries: [] } };
  stub({
    "/finder/settings": () => ({ ...settings, configured: false }),
    "/finder/runs": () => ({ ...run("running", []) }),
    "/finder/runs/find_0123456789abcdef": () => answer,
  });
  view(<FindPanel />);
  expect(await screen.findByText(/add an Exa key in/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "analog internships in California" } });
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  expect(await screen.findByText(/Which part of California, or anywhere\?/)).toBeTruthy();
  expect(screen.queryByText(/Finished|searching/)).toBeNull(); // nothing was searched yet
  // The student types a Location; it's theirs now, and a changed request doesn't erase it.
  fireEvent.change(screen.getByLabelText(/^Location/), { target: { value: "Pasadena" } });
  expect(screen.getByText(/set by you/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "analog internships, small teams" } });
  answer = { ...run("done", []), filters: { ...filters, location: "Pasadena" }, origins: { location: "you" } };
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  await waitFor(() => expect(calls.filter((call) => call.url.endsWith("/finder/runs"))).toHaveLength(2));
  const body = calls.filter((call) => call.url.endsWith("/finder/runs"))[1].body as { filters: Filters; edited: string[]; text: string };
  expect(body.filters.location).toBe("Pasadena");
  expect(body.edited).toEqual(["location"]);
  expect(body.text).toBe("analog internships, small teams");
  await waitFor(() => expect((screen.getByLabelText(/^Location/) as HTMLInputElement).value).toBe("Pasadena"));
  // Reset hands the field back to the AI's reading at the next Find.
  fireEvent.click(screen.getByRole("button", { name: "Let the AI read location again" }));
  expect(screen.queryByText(/set by you/)).toBeNull();
});

it("shows what Find sends to AI before the first Find, and says it was seen", async () => {
  stub({
    "/finder/settings": () => ({ ...settings, ai_notice: "Find also sends your request as you typed it.", ai_notice_seen: false }),
    "/finder/runs": () => run("done", []),
  });
  view(<FindPanel />);
  expect(await screen.findByLabelText("What Find sends to AI")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "hardware internships" } });
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/finder/runs"))).toBe(true));
  expect((calls.find((call) => call.url.endsWith("/finder/runs"))!.body as { notice_seen: boolean }).notice_seen).toBe(true);
  await waitFor(() => expect(screen.queryByLabelText("What Find sends to AI")).toBeNull());
});

it("saves a role and a company with no project prompt, and shows where each went", async () => {
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => run("done", [role, company]),
    "/finder/skills": () => [],
    "/finder/saved": (body) => {
      const { result_id } = body as { result_id: string };
      const isRole = result_id === role.id;
      return {
        status: "saved",
        item: {
          id: result_id, label: "Plan, not experience", revision: 1, saved_at: "", updated_at: "",
          target: { kind: isRole ? "role" : "company", employer: isRole ? role.employer : company.employer, title: isRole ? role.title : null, official_url: null, source_url: role.source_url, source: "synthetic-board", observed_at: "2026-12-15", opening: "listed", fit_summary: null },
          links: isRole ? { board_id: role.id, outreach_id: null } : { outreach_id: "uuid-1" },
          idea: { project_id: "", project_title: "", skill: "", experiment: "", deliverable: "", validation: "", notes: "", origin: "none" },
        },
      };
    },
  });
  view(<FindPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  const open = await screen.findByRole("button", { name: /Analog Hardware Intern/ });
  fireEvent.click(open);
  expect(screen.getByText("Preferred: power supply design")).toBeTruthy(); // what the posting asks for
  expect(screen.queryByLabelText("Experiment")).toBeNull(); // no project prompt in results
  fireEvent.click(screen.getByRole("button", { name: "Save opportunity" }));
  expect(await screen.findByRole("link", { name: "Open in Opportunities" })).toBeTruthy();
  const posted = calls.find((call) => call.url.endsWith("/finder/saved"))!.body as { idea: unknown };
  expect(posted.idea).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Quiet Oscillator Works/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Save company" }));
  const link = await screen.findByRole("link", { name: "Open in Outreach" });
  expect(link.getAttribute("href")).toBe("/opportunities?view=outreach&company=uuid-1");
  expect(calls.some((call) => call.url.endsWith("/propose") || call.url.endsWith("/projects"))).toBe(false);
});

it("shows recurring skills with their denominator, filters to their roles and tracks one", async () => {
  const second = { ...role, id: "opp_second", title: "Board Bring-up Intern" };
  const python = {
    skill: "Python", roles: 2, required: 1, preferred: 1, profile_evidence: null,
    sources: [
      { role_id: role.id, title: role.title, employer: role.employer, url: role.official_url, observed_at: "2026-12-15", level: "required", excerpt: "Python scripting" },
      { role_id: second.id, title: second.title, employer: role.employer, url: null, observed_at: "2026-12-15", level: "preferred", excerpt: "Python a plus" },
    ],
  };
  let tracked: unknown[] = [];
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => run("done", [role, second, company]),
    [`/runs/${run("done", []).id}/skills`]: () => ({
      run_id: "x", roles: 3, usable: 3, excluded: { prospect: 1, closed: 0, stale: 0, duplicate: 0, "no-requirements": 0 },
      skills: [python], more: 0, note: null, scope: "These roles from this search only.",
    }),
    "/finder/skills/remove": () => (tracked = []),
    "/finder/skills": (body) => (body ? (tracked = [{ skill: "Python", added_at: "", sources: python.sources }])[0] : tracked),
  });
  view(<FindPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  fireEvent.click(await screen.findByRole("button", { name: "Python · 2 of 3 roles" }));
  expect(screen.getByText(/Counted in the 3 roles from this search/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "View related opportunities" }));
  expect(screen.queryByRole("button", { name: /Quiet Oscillator Works/ })).toBeNull();
  expect(screen.getByText("Showing 2 related roles.", { exact: false })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Track skill" }));
  expect(await screen.findByText("Skills to explore")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Tracked" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(screen.queryByText("Skills to explore")).toBeNull());
  expect(calls.some((call) => call.url.endsWith("/propose"))).toBe(false);
});

it("explains a connection failure and keeps the request", async () => {
  stub({
    "/finder/settings": () => ({ ...settings, configured: false }),
    "/finder/runs": () => Response.json({ detail: "The app couldn't be reached." }, { status: 503 }),
  });
  view(<FindPanel />);
  expect(await screen.findByText(/add an Exa key in/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "analog work" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Find" })); });
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect((screen.getByLabelText("What are you looking for?") as HTMLTextAreaElement).value).toBe("analog work");
});

it("keeps general mentions apart, says when evidence is missing and labels the what-if comparison", async () => {
  const second = { ...role, id: "opp_second", title: "Board Bring-up Intern" };
  const third = { ...role, id: "opp_third", title: "Test Intern" };
  const verilog = {
    skill: "Verilog", roles: 2, required: 2, preferred: 0, mentioned: 1, profile_evidence: null, evidence_status: "not-enough-evidence",
    sources: [
      { role_id: role.id, title: role.title, employer: role.employer, url: null, observed_at: "2026-12-15", level: "required", excerpt: "Verilog" },
      { role_id: second.id, title: second.title, employer: role.employer, url: null, observed_at: "2026-12-15", level: "required", excerpt: "Verilog or VHDL" },
      { role_id: third.id, title: third.title, employer: role.employer, url: null, observed_at: "2026-12-15", level: "mentioned", excerpt: "Our team uses Verilog." },
    ],
    if_developed: [
      { role_id: role.id, title: role.title, level: "required", blockers: ["Graduate degree required"], other_missing: ["US work authorization"], other_missing_count: 1, unknown: [], checked: true },
      { role_id: second.id, title: second.title, level: "required", blockers: [], other_missing: [], other_missing_count: 0, unknown: ["Term"], checked: true },
    ],
  };
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => run("done", [role, second, third]),
    [`/runs/${run("done", []).id}/skills`]: () => ({
      run_id: "x", roles: 3, usable: 3, excluded: { prospect: 0, closed: 0, stale: 0, duplicate: 0, "no-requirements": 0 },
      skills: [verilog], more: 0, note: null, scope: "These roles from this search only.",
      hypothetical_note: "If you developed a skill, these roles would still have the other blockers shown. Tracking a skill never changes your profile, ranking or résumé.",
    }),
    "/finder/skills": () => [],
  });
  view(<FindPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  fireEvent.click(await screen.findByRole("button", { name: "Verilog · 2 of 3 roles" }));
  expect(screen.getByText(/Required in 2, preferred in 0 of these 3 roles, and only mentioned in the description of 1 more/)).toBeTruthy();
  expect(screen.getByText(/Not enough evidence yet/)).toBeTruthy();
  fireEvent.click(screen.getByText(/What if you developed it\?/));
  expect(screen.getByText(/never changes your profile, ranking or résumé/)).toBeTruthy();
  expect(screen.getByText(/still blocked by Graduate degree required; 1 other required item has no evidence yet \(US work authorization\)/)).toBeTruthy();
  expect(screen.getByText(/nothing else without evidence/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "View related opportunities" }));
  expect(screen.getByText("Showing 2 related roles.", { exact: false })).toBeTruthy();  // mentions aren't asks
});

it("lists nothing while the search runs, and keeps the fields and searches folded", async () => {
  let answer: Run = run("running", [role, company]);
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => run("running", []),
    "/finder/runs/find_0123456789abcdef": () => answer,
    "/finder/skills": () => [],
  });
  view(<FindPanel />);
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "analog internships" } });
  fireEvent.click(screen.getByRole("button", { name: "Find" }));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/finder/runs/find_0123456789abcdef"))).toBe(true));
  expect(await screen.findByText(/2 found/)).toBeTruthy();
  expect(screen.queryByText("Analog Hardware Intern")).toBeNull();
  answer = run("done", [role, company]);
  expect(await screen.findByText("Analog Hardware Intern")).toBeTruthy();
  const details = screen.getByText(/^Search details/).closest("details")!;
  expect(details.open).toBe(false);
  expect(details.textContent).toContain("Los Angeles · summer 2027");
  expect(details.contains(screen.getByLabelText(/^Location/))).toBe(true);
});
