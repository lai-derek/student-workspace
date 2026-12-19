import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import { resetModelChoiceForTests } from "./modelChoice";
import Assistant, { AssistantLink, RunReview } from "./Assistant";
import { resetAssistantStore } from "./assistantStore";

vi.mock("./pages/Studio", () => ({ default: () => null }));

afterEach(() => {
  cleanup();
  resetAssistantStore();
  vi.unstubAllGlobals();
});

beforeEach(() => resetModelChoiceForTests());

it("shows every proposal and the complete URL before the student confirms a fetch", async () => {
  const run = {
    id: "airun_synthetic",
    kind: "chat",
    status: "completed",
    proposals: Array.from({ length: 10 }, (_, index) => ({
      id: "draft-" + index,
      kind: "file",
      label: "Example draft " + index,
      status: "applied",
    })).concat([{
      id: "link",
      kind: "link",
      label: "Posting link",
      status: "proposed",
    }]),
  };
  const url = "https://jobs.example/posting?source=synthetic%20link&code=example";
  const fetcher = vi.fn().mockResolvedValue({
    ok: true,
    json: () => Promise.resolve({
      ...run,
      proposals: run.proposals.map((item) => item.id === "link" ? { ...item, url } : item),
    }),
  });
  vi.stubGlobal("fetch", fetcher);
  render(
    <MemoryRouter initialEntries={["/assistant/runs/" + run.id]}>
      <Routes>
        <Route path="/assistant/runs/:runId" element={<RunReview />} />
      </Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText("Proposals (11)")).toBeTruthy();
  for (const proposal of run.proposals) {
    expect(screen.getByRole("heading", { name: proposal.label })).toBeTruthy();
  }
  expect(screen.getByText(url)).toBeTruthy();
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Fetch this URL" }));
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith(
    "/api/ai/runs/airun_synthetic/proposals/link",
    expect.objectContaining({
      method: "POST", body: JSON.stringify({ choice: "confirm" }),
      headers: expect.objectContaining({ "X-Student-Workspace": "1" }),
    }),
  ));
});


it("starts the opportunity profile task with an optional follow-up", async () => {
  const fetcher = vi.fn(async (url: string, _options?: RequestInit) => ({
    ok: true,
    json: async () => {
      if (url.endsWith("/settings")) return { chatgpt: true, api_key: false, autosave: false };
      if (url.endsWith("/tools")) return { tasks: [
        { kind: "opportunity_profile", title: "Set up my opportunity profile" },
        { kind: "opportunity_refresh", title: "Refresh recommendations" },
      ] };
      if (url.endsWith("/models/chatgpt")) return { models: ["synthetic-model"] };
      if (url.endsWith("/model-choice")) return { connection: "chatgpt", models: {}, revision: 0, updated_at: null, effective: { source: "chatgpt", model: "synthetic-sol", origin: "suggested" }, problem: null };
      if (url.endsWith("/runs")) return _options?.method === "POST" ? { id: "airun_new" } : [];
      return {};
    },
  }));
  vi.stubGlobal("fetch", fetcher);
  render(
    <MemoryRouter initialEntries={["/assistant?task=opportunity_profile&previous=airun_old"]}>
      <Routes>
        <Route path="/assistant" element={<Assistant />} />
        <Route path="/assistant/runs/:runId" element={<p>Run started</p>} />
      </Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByRole("heading", { name: "Set up my opportunity profile" })).toBeTruthy();
  await waitFor(() => expect((screen.getByRole("button", { name: "Start run" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.change(screen.getByRole("textbox", { name: "Your answers" }), { target: { value: "June 2030" } });
  fireEvent.click(screen.getByRole("button", { name: "Start run" }));
  expect(await screen.findByText("Run started")).toBeTruthy();
  expect(fetcher).toHaveBeenCalledWith("/api/ai/runs", expect.objectContaining({
    method: "POST", body: expect.stringContaining('"previous_run_id":"airun_old"'),
  }));
});

it("does not hijack navigation when moving to another screen while Assistant is running, and surfaces a quiet accessible Ready link", async () => {
  let resolveRun!: (value: Response) => void;
  const fetcher = vi.fn((url: string, options?: RequestInit) => {
    if (url === "/api/sections") {
      return Promise.resolve(Response.json([{ id: "applications", label: "Applications", path: "/applications", error: null }]));
    }
    if (url === "/api/applications") {
      return Promise.resolve(Response.json({ applications: [], problems: [], duplicates: [], folders: [], statuses: [] }));
    }
    if (url.endsWith("/settings")) return Promise.resolve(Response.json({ chatgpt: true, api_key: false, autosave: false }));
    if (url.endsWith("/tools")) return Promise.resolve(Response.json({ tasks: [] }));
    if (url.endsWith("/models/chatgpt")) return Promise.resolve(Response.json({ models: ["synthetic-model"] }));
    if (url.endsWith("/model-choice")) return Promise.resolve(Response.json({ connection: "chatgpt", models: {}, revision: 0, updated_at: null, effective: { source: "chatgpt", model: "synthetic-sol", origin: "suggested" }, problem: null }));
    if (url.endsWith("/runs") && options?.method === "POST") {
      return new Promise<Response>((resolve) => {
        resolveRun = resolve;
      });
    }
    if (url === "/api/ai/runs/airun_bg_1") {
      return Promise.resolve(Response.json({ id: "airun_bg_1", kind: "posting", status: "completed", created_at: "2026-12-15", proposals: [] }));
    }
    if (url.endsWith("/runs")) return Promise.resolve(Response.json([]));
    return Promise.resolve(Response.json({}));
  });
  vi.stubGlobal("fetch", fetcher);

  render(
    <MemoryRouter initialEntries={["/assistant?task=posting"]}>
      <App />
    </MemoryRouter>,
  );

  await screen.findByRole("heading", { name: "Assistant" });
  const startButton = await screen.findByRole("button", { name: "Start run" });
  await waitFor(() => expect((startButton as HTMLButtonElement).disabled).toBe(false));
  fireEvent.change(screen.getByRole("textbox", { name: "Posting text" }), { target: { value: "Synthetic posting" } });
  fireEvent.click(startButton);

  // Move to Applications before the Assistant run finishes.
  fireEvent.click(await screen.findByRole("link", { name: "Applications" }));
  await screen.findByRole("heading", { name: "Applications" });

  await act(async () => {
    resolveRun(Response.json({ id: "airun_bg_1", kind: "posting", status: "completed", created_at: "2026-12-15", proposals: [] }));
  });

  // Must stay on Applications and show a quiet accessible Ready link in app-level UI.
  expect(screen.getByRole("heading", { name: "Applications" })).toBeTruthy();
  const statusRegion = await screen.findByRole("status");
  const readyLink = within(statusRegion).getByRole("link", { name: /Ready: Read a posting/i });
  expect(readyLink.getAttribute("href")).toBe("/assistant/runs/airun_bg_1");

  // Following the Ready link opens Run review and clears the notification.
  fireEvent.click(readyLink);
  expect(await screen.findByRole("heading", { name: "Run review" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Ready: Read a posting/i })).toBeNull();
});

it("does not hijack navigation when switching to another Assistant task while a run is in flight", async () => {
  let resolveRun!: (value: Response) => void;
  const fetcher = vi.fn((url: string, options?: RequestInit) => {
    if (url === "/api/sections") {
      return Promise.resolve(Response.json([{ id: "applications", label: "Applications", path: "/applications", error: null }]));
    }
    if (url.endsWith("/settings")) return Promise.resolve(Response.json({ chatgpt: true, api_key: false, autosave: false }));
    if (url.endsWith("/tools")) return Promise.resolve(Response.json({ tasks: [] }));
    if (url.endsWith("/models/chatgpt")) return Promise.resolve(Response.json({ models: ["synthetic-model"] }));
    if (url.endsWith("/model-choice")) return Promise.resolve(Response.json({ connection: "chatgpt", models: {}, revision: 0, updated_at: null, effective: { source: "chatgpt", model: "synthetic-sol", origin: "suggested" }, problem: null }));
    if (url.endsWith("/runs") && options?.method === "POST") {
      return new Promise<Response>((resolve) => {
        resolveRun = resolve;
      });
    }
    if (url.endsWith("/runs")) return Promise.resolve(Response.json([]));
    return Promise.resolve(Response.json({}));
  });
  vi.stubGlobal("fetch", fetcher);

  render(
    <MemoryRouter initialEntries={["/assistant?task=posting"]}>
      <App />
    </MemoryRouter>,
  );

  await screen.findByRole("heading", { name: "Assistant" });
  const startButton = await screen.findByRole("button", { name: "Start run" });
  await waitFor(() => expect((startButton as HTMLButtonElement).disabled).toBe(false));
  fireEvent.change(screen.getByRole("textbox", { name: "Posting text" }), { target: { value: "Synthetic posting" } });
  fireEvent.click(startButton);

  // Switch to the main Assistant chat task before the posting run finishes.
  fireEvent.click(screen.getByRole("link", { name: "Assistant" }));
  await screen.findByText("Ask the assistant");

  await act(async () => {
    resolveRun(Response.json({ id: "airun_bg_2", kind: "posting", status: "completed", created_at: "2026-12-15", proposals: [] }));
  });

  expect(screen.getByText("Ask the assistant")).toBeTruthy();
  const readyLink = await screen.findByRole("link", { name: /Ready: Read a posting/i });
  expect(readyLink.getAttribute("href")).toBe("/assistant/runs/airun_bg_2");
});

it("keeps a restored task's own focus and points plain chat at the current page", () => {
  render(
    <MemoryRouter initialEntries={["/applications/app_b"]}>
      <AssistantLink previous="?task=wording&focus=%2Fapplications%2Fapp_a" />
      <AssistantLink previous="?focus=%2Fhome" />
    </MemoryRouter>,
  );
  const [task, chat] = screen.getAllByRole("link", { name: "Assistant" });
  expect(new URLSearchParams(task.getAttribute("href")!.split("?")[1]).get("focus")).toBe("/applications/app_a");
  expect(new URLSearchParams(chat.getAttribute("href")!.split("?")[1]).get("focus")).toBe("/applications/app_b");
});
