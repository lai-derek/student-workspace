import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import { resetModelChoiceForTests } from "./modelChoice";
import Assistant, { AssistantLink, RunReview } from "./Assistant";
import { resetAssistantStore } from "./assistantStore";
import { resetConversationForTests, type Chat } from "./conversation";

vi.mock("./pages/Studio", () => ({ default: () => null }));

afterEach(() => {
  cleanup();
  resetAssistantStore();
  vi.unstubAllGlobals();
});

beforeEach(() => { resetModelChoiceForTests(); resetConversationForTests(); });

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
  expect(await screen.findByText("Suggestions (11)")).toBeTruthy();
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

  // Following the Ready link opens the run and clears the notification.
  fireEvent.click(readyLink);
  expect(await screen.findByRole("heading", { name: "What the AI did" })).toBeTruthy();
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
  await screen.findByText("What can I help with?");
  // The page is the Assistant, so the footer doesn't offer a second one.
  expect(screen.queryByRole("button", { name: "Assistant" })).toBeNull();

  await act(async () => {
    resolveRun(Response.json({ id: "airun_bg_2", kind: "posting", status: "completed", created_at: "2026-12-15", proposals: [] }));
  });

  expect(screen.getByText("What can I help with?")).toBeTruthy();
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

const reply: Chat = {
  id: "conv_1", title: "Robotics roles", updated_at: "2026-12-24", live: null,
  messages: [
    { role: "user", text: "Tidy up", files: ["notes.pdf"] },
    {
      role: "assistant", run_id: "airun_1", error: null, stopped: null,
      text: "Done: **two** things. See [Applications](/applications), [the posting](https://jobs.example.test/1), " +
        "[this](javascript:alert(1)) ![pixel](https://tracker.example.test/x.png)\n\n| Role | Due |\n|---|---|\n| Intern | May |",
      steps: [{ label: "Read your applications", ok: true }, { label: "Search the web", ok: false }],
      changes: [
        { id: "p1", kind: "action", label: "Delete the old application", status: "proposed" },
        { id: "p2", kind: "record", label: "Goal updated", status: "applied" },
      ],
    },
  ],
};

function chatServer({ connected = true, handle }: { connected?: boolean; handle?: (url: string, body: unknown) => unknown } = {}) {
  const posts: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, options?: RequestInit) => {
    if (options?.method === "POST") {
      const body: unknown = JSON.parse(String(options.body));
      posts.push({ url, body });
      return Promise.resolve(Response.json(handle?.(url, body) ?? reply));
    }
    if (url.endsWith("/settings")) return Promise.resolve(Response.json({ chatgpt: connected, api_key: false, autosave: false, notice: "A run may send your request." }));
    if (url.endsWith("/model-choice")) return Promise.resolve(Response.json({ connection: "chatgpt", models: {}, revision: 0, effective: connected ? { source: "chatgpt", model: "synthetic-sol", origin: "suggested" } : null }));
    if (url.endsWith("/models/chatgpt")) return Promise.resolve(Response.json({ models: ["synthetic-sol"] }));
    if (url.endsWith("/conversations")) return Promise.resolve(Response.json([{ id: "conv_1", title: "Robotics roles", updated_at: "" }]));
    if (url.endsWith("/conversations/conv_1")) return Promise.resolve(Response.json(reply));
    return Promise.resolve(Response.json([]));
  }));
  return posts;
}
const page = (at = "/assistant") => render(<MemoryRouter initialEntries={[at]}><Assistant /></MemoryRouter>);

it("opens on a new chat, sends with Enter from the page the student came from, and shows the answer", async () => {
  const posts = chatServer();
  page("/assistant?focus=%2Fapplications%2Fapp_1");
  expect(await screen.findByText("What can I help with?")).toBeTruthy();
  const box = screen.getByRole("textbox", { name: "Message" });
  await waitFor(() => { fireEvent.change(box, { target: { value: "Tidy up" } }); expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(false); });
  fireEvent.keyDown(box, { key: "Enter", shiftKey: true }); // a new line
  expect(posts).toHaveLength(0);
  fireEvent.keyDown(box, { key: "Enter" });
  expect(await screen.findByText("two")).toBeTruthy();
  expect(posts).toEqual([{ url: "/api/ai/conversations", body: {
    focus: { page: "/applications/app_1", application: "app_1" }, text: "Tidy up", files: [], conversation: null,
  } }]);
  // Markdown, with the app's pages opened here, other links in the browser and nothing else loaded or run.
  expect(screen.getByText("two").tagName).toBe("STRONG");
  expect(screen.getByRole("link", { name: "Applications" }).getAttribute("target")).toBeNull();
  expect(screen.getByRole("link", { name: "the posting" }).getAttribute("target")).toBe("_blank");
  expect(screen.queryByRole("link", { name: "this" })).toBeNull();
  expect(document.querySelector("img")).toBeNull();
  expect(screen.getByRole("cell", { name: "May" })).toBeTruthy();
  expect(screen.getByText("2 steps")).toBeTruthy();
});

it("confirms, dismisses and undoes from the conversation", async () => {
  const posts = chatServer();
  page("/assistant?chat=conv_1");
  const ask = await screen.findByRole("group", { name: "Delete the old application" });
  fireEvent.click(within(ask).getByRole("button", { name: "Confirm" }));
  await waitFor(() => expect(posts).toEqual([{ url: "/api/ai/runs/airun_1/proposals/p1", body: { choice: "confirm" } }]));
  const undo = screen.getByRole("button", { name: "Undo these changes" });
  await waitFor(() => expect((undo as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(undo);
  await waitFor(() => expect(posts.at(-1)?.url).toBe("/api/ai/runs/airun_1/undo"));
});

it("shows how to connect, with what a request sends, until AI is connected", async () => {
  chatServer({ connected: false });
  page();
  expect(await screen.findByRole("button", { name: "Sign in with ChatGPT" })).toBeTruthy();
  expect(screen.getByText("A run may send your request.")).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
});

it("brings a request from another screen without sending it, and attaches files", async () => {
  const posts = chatServer();
  page("/assistant?ask=Suggest+project+ideas");
  const box = await screen.findByRole("textbox", { name: "Message" });
  await waitFor(() => expect((box as HTMLTextAreaElement).value).toBe("Suggest project ideas"));
  expect(posts).toHaveLength(0);
  const big = new File(["x"], "big.pdf");
  Object.defineProperty(big, "size", { value: 10_000_001 });
  const picker = document.querySelector('input[type="file"]')!;
  fireEvent.change(picker, { target: { files: [new File(["May 1"], "due.txt"), big] } });
  expect(screen.getByText("due.txt")).toBeTruthy();
  expect(screen.getByRole("alert").textContent).toContain("big.pdf is over 10 MB");
  await waitFor(() => expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(posts[0]?.body).toMatchObject({ files: [{ name: "due.txt", data: btoa("May 1") }] }));
});

it("opens sign-in in the default browser where the app refuses a blank tab, and can open it again", async () => {
  let pending = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/ai/sign-in") { pending = true; return Response.json({ url: "https://example.org/authorize" }); }
    if (url === "/api/ai/settings") {
      return Response.json({ chatgpt: false, chatgpt_signed_in: false, api_key: false, pending, autosave: false, notice: "" });
    }
    return Response.json({});
  }));
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  page();
  fireEvent.click(await screen.findByRole("button", { name: "Sign in with ChatGPT" }));
  await waitFor(() => expect(open).toHaveBeenLastCalledWith("https://example.org/authorize", "_blank", "noopener"));
  open.mockClear();
  fireEvent.click(await screen.findByRole("button", { name: "Open it again" }));
  await waitFor(() => expect(open).toHaveBeenLastCalledWith("https://example.org/authorize", "_blank", "noopener"));
  open.mockRestore();
});
