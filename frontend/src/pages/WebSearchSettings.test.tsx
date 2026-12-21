import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import WebSearchSettings from "./WebSearchSettings";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("saves, tests and removes the Exa key, and explains once what web search sends", async () => {
  let state = { external_search: true, configured: false, key_source: null as string | null, provider: "Exa", price_note: "", explanation: "When you press Find, web search sends Exa only short generic searches." };
  const posted: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    if (options?.method === "POST") posted.push({ url, body });
    if (url.endsWith("/settings/key")) state = { ...state, configured: true, key_source: "settings" };
    if (url.endsWith("/settings/key/remove")) state = { ...state, configured: false, key_source: null };
    if (url.endsWith("/settings/key/test")) return Response.json({ ok: true, message: "The key works." });
    return Response.json(state);
  }));
  render(<WebSearchSettings />);
  expect(await screen.findByText(/sends Exa only short generic searches/)).toBeTruthy();
  expect(screen.getByText(/No Exa key yet/)).toBeTruthy();
  const input = screen.getByLabelText("Exa API key") as HTMLInputElement;
  expect(input.type).toBe("password");
  fireEvent.change(input, { target: { value: "exa-test-key" } });
  fireEvent.click(screen.getByRole("button", { name: "Save key" }));
  expect(await screen.findByText(/Key saved on this device/)).toBeTruthy();
  expect(posted[0]).toEqual({ url: "/api/tools/opportunity-discovery/finder/settings/key", body: { key: "exa-test-key" } });
  expect(input.value).toBe("");
  fireEvent.click(screen.getByRole("button", { name: "Test" }));
  expect(await screen.findByText("The key works.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  expect(await screen.findByText("Key removed from this device.")).toBeTruthy();
  expect(screen.getByText(/No Exa key yet/)).toBeTruthy();
});
