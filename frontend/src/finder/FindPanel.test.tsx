import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { resetNotificationsForTests } from "../notifications";
import type { Filters, Result, Run } from "./client";
import CurrentSearch from "./CurrentSearch";
import FindPanel from "./FindPanel";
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
const estimate = { queries: ["analog engineering company Los Angeles"], searches: 1, results_per_search: 10, companies_read: 10, pages_per_company: 6, most_calls: 71, sent: "Only the queries above.", price: null, price_note: "No price shown." };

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
  resetNotificationsForTests();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function view(node: React.ReactNode) {
  return render(<MemoryRouter>{node}</MemoryRouter>);
}

it("keeps one run across Outreach, the Assistant and Opportunities, with no repeated start", async () => {
  let polls = 0;
  stub({
    "/finder/settings": () => settings,
    "/finder/interpret": () => ({ filters, origins: { location: "request", interests: "profile" }, notes: ['"this summer" read as Summer 2027.'], question: null, estimate, settings }),
    "/finder/estimate": () => estimate,
    "/finder/runs": () => run("running", []),
    "/finder/runs/find_0123456789abcdef": () => (++polls < 3 ? run("running", []) : run("done", [role, company])),
    "/finder/projects": () => [],
  });
  const first = view(<FindPanel companiesOnly />);
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "analog companies near Los Angeles" } });
  fireEvent.click(screen.getByRole("button", { name: "Read my request" }));
  expect(await screen.findByText('"this summer" read as Summer 2027.')).toBeTruthy();
  expect((screen.getByLabelText(/^Location/) as HTMLInputElement).value).toBe("Los Angeles");
  expect(screen.getByText("From your request")).toBeTruthy();
  fireEvent.click(screen.getByLabelText(/Also search the web/));
  expect(await screen.findByLabelText("What web search sends")).toBeTruthy();
  expect(screen.getByText(/“analog engineering company Los Angeles”/)).toBeTruthy();
  const search = screen.getByRole("button", { name: "Search" });
  fireEvent.click(search);
  fireEvent.click(search); // a double click starts one search
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/finder/runs"))).toBe(true));
  const starts = calls.filter((call) => call.url.endsWith("/finder/runs"));
  expect(starts).toHaveLength(1);
  expect((starts[0].body as { filters: Filters }).filters.kinds).toEqual(["company"]);
  first.unmount(); // the student moves to another tab while it runs
  view(<CurrentSearch />);
  expect(await screen.findByText(/Finished · 2 found/)).toBeTruthy();
  cleanup();
  view(<FindPanel />);
  const list = await screen.findByRole("list", { name: "Shortlist" });
  expect(within(list).getByText("Analog Hardware Intern")).toBeTruthy();
  expect(calls.filter((call) => call.url.endsWith("/finder/runs"))).toHaveLength(1);
});

it("saves a role with its idea and a company on its own, and shows where each went", async () => {
  stub({
    "/finder/settings": () => settings,
    "/finder/runs": () => run("done", [role, company]),
    "/finder/projects": () => [{ id: "ent_osc", title: "Synthetic oscillator board" }],
    "/finder/saved": (body) => {
      const { result_id, idea } = body as { result_id: string; idea: unknown };
      const isRole = result_id === role.id;
      return {
        status: "saved",
        item: {
          id: result_id, label: "Plan, not experience", revision: 1, saved_at: "", updated_at: "",
          target: { kind: isRole ? "role" : "company", employer: isRole ? role.employer : company.employer, title: isRole ? role.title : null, official_url: null, source_url: role.source_url, source: "synthetic-board", observed_at: "2026-12-15", opening: "listed", fit_summary: null },
          links: isRole ? { board_id: role.id, outreach_id: null } : { outreach_id: "uuid-1" },
          idea: idea ?? { project_id: "", project_title: "", skill: "", experiment: "", deliverable: "", validation: "", notes: "", origin: "none" },
        },
      };
    },
  });
  view(<FindPanel />);
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  const open = await screen.findByRole("button", { name: /Analog Hardware Intern/ });
  expect(open.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(open);
  expect(screen.getAllByText("No evidence yet", { exact: false }).length).toBeGreaterThan(0);
  expect((screen.getByLabelText("Skill") as HTMLInputElement).value).toBe("Preferred: power supply design");
  const save = screen.getByRole("button", { name: "Save opportunity and idea" }) as HTMLButtonElement;
  expect(save.disabled).toBe(true); // an idea needs an experiment
  await waitFor(() => expect(screen.getByRole("option", { name: "Synthetic oscillator board" })).toBeTruthy());
  fireEvent.change(screen.getByLabelText("Project"), { target: { value: "ent_osc" } });
  fireEvent.change(screen.getByLabelText("Experiment"), { target: { value: "Add a regulated supply and compare drift." } });
  fireEvent.click(save);
  expect(await screen.findByRole("link", { name: "Open in Opportunities" })).toBeTruthy();
  expect(screen.getByText("Add a regulated supply and compare drift.")).toBeTruthy();
  const posted = calls.find((call) => call.url.endsWith("/finder/saved"))!.body as { idea: { project_id: string } };
  expect(posted.idea.project_id).toBe("ent_osc");
  fireEvent.click(screen.getByRole("button", { name: /Quiet Oscillator Works/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Save company only" }));
  const link = await screen.findByRole("link", { name: "Open in Outreach" });
  expect(link.getAttribute("href")).toBe("/opportunities?view=outreach&company=uuid-1");
});

it("explains a connection failure and keeps the filters", async () => {
  stub({
    "/finder/settings": () => ({ ...settings, configured: false }),
    "/finder/interpret": () => Response.json({ detail: "The app couldn't be reached." }, { status: 503 }),
  });
  view(<FindPanel />);
  expect(await screen.findByText(/needs an Exa key/)).toBeTruthy();
  expect((screen.getByLabelText(/Also search the web/) as HTMLInputElement).disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("What are you looking for?"), { target: { value: "analog work" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Read my request" })); });
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect((screen.getByLabelText("What are you looking for?") as HTMLTextAreaElement).value).toBe("analog work");
});
