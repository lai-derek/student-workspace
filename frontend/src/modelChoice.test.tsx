import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ModelChooser, resetModelChoiceForTests } from "./modelChoice";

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
  expect(await screen.findByText("New runs use gpt-6.2-sol until you choose.")).toBeTruthy();
  // Astra is listed first, but nothing is chosen until the student picks it.
  const select = await screen.findByRole("combobox", { name: "Model" }) as HTMLSelectElement;
  await waitFor(() => expect(select.options.length).toBe(3));
  expect(select.value).toBe("");
  fireEvent.change(select, { target: { value: "gpt-6.2-astra" } });
  expect(await screen.findByText(/Disk is busy/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("New runs use gpt-6.2-astra.")).toBeTruthy();
  expect(posts).toEqual([
    { source: "chatgpt", model: "gpt-6.2-astra", expect_revision: 1 },
    { source: "chatgpt", model: "gpt-6.2-astra", expect_revision: 1 },
  ]);
});
