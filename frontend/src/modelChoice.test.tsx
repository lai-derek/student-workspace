import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ModelChooser, refreshModelChoice, resetModelChoiceForTests } from "./modelChoice";

const view = (model: string | null, revision = 1) => ({
  connection: "chatgpt", models: model ? { chatgpt: model } : {}, revision, updated_at: null,
  effective: { source: "chatgpt", model: model ?? "gpt-6.2-sol", origin: model ? "saved" : "suggested" },
  problem: null,
});

beforeEach(() => resetModelChoiceForTests());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("shows the saved model, saves a new default and retries a failed save", async () => {
  let fail = true;
  const posts: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith("/models/chatgpt")) return Response.json({ models: ["gpt-6.2-astra", "gpt-6.2-sol"] });
    if (options?.method === "POST") {
      posts.push(JSON.parse(String(options.body)));
      if (fail) { fail = false; return Response.json({ detail: "Disk is busy." }, { status: 400 }); }
      return Response.json(view("gpt-6.2-astra", 2));
    }
    return Response.json(view(null, 1));
  }));
  render(<ModelChooser connected={{ chatgpt: true, api_key: false }} />);
  expect(await screen.findByRole("option", { name: "Recommended (gpt-6.2-sol)" })).toBeTruthy();
  // Astra is listed first, but nothing is chosen until the student picks it.
  const select = await screen.findByRole("combobox", { name: "Model" }) as HTMLSelectElement;
  await waitFor(() => expect(select.options.length).toBe(3));
  expect(select.value).toBe("");
  fireEvent.change(select, { target: { value: "gpt-6.2-astra" } });
  expect(await screen.findByText(/Disk is busy/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(select.value).toBe("gpt-6.2-astra"));
  expect(posts).toEqual([
    { source: "chatgpt", model: "gpt-6.2-astra", expect_revision: 1 },
    { source: "chatgpt", model: "gpt-6.2-astra", expect_revision: 1 },
  ]);
});

it("switches the connection as soon as it is chosen, with that connection's own model", async () => {
  const posts: unknown[] = [];
  let current = { ...view("gpt-6.2-sol"), models: { chatgpt: "gpt-6.2-sol", claude: "claude-opus-5-6" } };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("/models/")) return Response.json({ models: url.endsWith("claude") ? ["claude-opus-5-6"] : ["gemini-3.8-flash"] });
    if (options?.method === "POST") {
      const body = JSON.parse(String(options.body));
      posts.push(body);
      const model = body.model ?? "gemini-3.8-flash";
      current = { ...current, connection: body.source, effective: { source: body.source, model, origin: body.model ? "saved" : "suggested" } };
    }
    return Response.json(current);
  }));
  render(<ModelChooser connected={{ chatgpt: true, claude: true, gemini: true }} />);
  const select = await screen.findByRole("combobox", { name: "Connection" }) as HTMLSelectElement;
  expect([...select.options].map((option) => option.text)).toEqual(["ChatGPT", "Claude API key", "Gemini API key"]);
  await waitFor(() => expect(select.value).toBe("chatgpt"));
  fireEvent.change(select, { target: { value: "claude" } });
  await waitFor(() => expect((screen.getByRole("combobox", { name: "Model" }) as HTMLSelectElement).value).toBe("claude-opus-5-6"));
  fireEvent.change(select, { target: { value: "gemini" } });
  expect(await screen.findByRole("option", { name: "Recommended (gemini-3.8-flash)" })).toBeTruthy();
  expect(posts).toMatchObject([{ source: "claude", model: "claude-opus-5-6" }, { source: "gemini", model: null }]);
});

it("offers the connected service's models when the saved connection is gone", async () => {
  const problem = { problem: "choose_connection", message: "Your saved AI connection isn't connected.", source: "chatgpt", alternatives: [] };
  const posts: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith("/models/claude")) return Response.json({ models: ["claude-sonnet-5-6"] });
    const models = { claude: "claude-sonnet-5-6" };
    if (options?.method === "POST") {
      posts.push(JSON.parse(String(options.body)));
      return Response.json({ ...view(null, 2), connection: "claude", models,
        effective: { source: "claude", model: models.claude, origin: "saved" } });
    }
    return Response.json({ ...view(null), models, effective: null, problem });
  }));
  render(<ModelChooser connected={{ claude: true }} />);
  expect(await screen.findByRole("option", { name: "claude-sonnet-5-6" })).toBeTruthy();
  expect(screen.getByText(/saved AI connection isn't connected/)).toBeTruthy();
  const select = screen.getByRole<HTMLSelectElement>("combobox", { name: "Connection" });
  expect(select.value).toBe("");
  expect(posts).toEqual([]);
  fireEvent.change(select, { target: { value: "claude" } });
  await waitFor(() => expect(screen.queryByText(problem.message)).toBeNull());
  expect(posts).toEqual([{ source: "claude", model: "claude-sonnet-5-6", expect_revision: 1 }]);
});

it("waits for an explicit choice when several services are connected", async () => {
  const problem = { problem: "choose_connection", message: "Choose a connection first." };
  const posts: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("/models/")) return Response.json({ models: ["gpt-6.2-sol"] });
    if (options?.method === "POST") {
      posts.push(JSON.parse(String(options.body)));
      return Response.json(view(null));
    }
    return Response.json({ connection: null, effective: null, revision: 0, problem });
  }));
  render(<ModelChooser connected={{ chatgpt: true, claude: true }} />);
  await screen.findByText(problem.message);
  const select = screen.getByRole<HTMLSelectElement>("combobox", { name: "Connection" });
  expect(select.value).toBe("");
  expect(screen.getByRole<HTMLSelectElement>("combobox", { name: "Model" }).disabled).toBe(true);
  fireEvent.change(select, { target: { value: "chatgpt" } });
  await waitFor(() => expect(select.value).toBe("chatgpt"));
  expect(posts).toEqual([{ source: "chatgpt", model: null, expect_revision: 0 }]);
});

it("shows the actual connection after a failed switch and lets the student retry", async () => {
  let fail = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("/models/")) return Response.json({ models: [] });
    if (options?.method === "POST") {
      if (fail) { fail = false; return Response.json({ detail: "Save failed." }, { status: 400 }); }
      return Response.json({ ...view(null, 2), connection: "claude",
        effective: { source: "claude", model: "claude-sonnet-5-6", origin: "suggested" } });
    }
    return Response.json(view(null));
  }));
  render(<ModelChooser connected={{ chatgpt: true, claude: true }} />);
  const select = screen.getByRole<HTMLSelectElement>("combobox", { name: "Connection" });
  await waitFor(() => expect(select.value).toBe("chatgpt"));
  fireEvent.change(select, { target: { value: "claude" } });
  await screen.findByText(/Save failed/);
  expect(select.value).toBe("chatgpt");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(select.value).toBe("claude"));
});

it("ignores a connection read that finishes after a successful switch", async () => {
  let finish!: (value: Response) => void;
  const late = new Promise<Response>((resolve) => { finish = resolve; });
  let first = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("/models/")) return Response.json({ models: [] });
    if (options?.method === "POST") {
      return Response.json({ ...view(null, 2), connection: "claude",
        effective: { source: "claude", model: "claude-sonnet-5-6", origin: "suggested" } });
    }
    if (first) { first = false; return Response.json(view(null)); }
    return late;
  }));
  render(<ModelChooser connected={{ chatgpt: true, claude: true }} />);
  const select = screen.getByRole<HTMLSelectElement>("combobox", { name: "Connection" });
  await waitFor(() => expect(select.value).toBe("chatgpt"));
  const read = refreshModelChoice();
  fireEvent.change(select, { target: { value: "claude" } });
  await waitFor(() => expect(select.value).toBe("claude"));
  await act(async () => { finish(Response.json(view(null))); await read; });
  expect(select.value).toBe("claude");
});
