import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { useAskHere } from "./askHere";
import { resetConversationForTests } from "./conversation";

afterEach(() => { cleanup(); resetConversationForTests(); vi.unstubAllGlobals(); });

function Page() {
  const askHere = useAskHere();
  const { pathname, search } = useLocation();
  return <><button onClick={() => askHere("Help me prepare", { application: "app_1" })}>Ask</button><output>{pathname + search}</output></>;
}

function setup(connected: boolean) {
  const fetcher = vi.fn(async (url: string, _options?: RequestInit) => (
    url.endsWith("/settings") ? Response.json({ chatgpt: connected, api_key: false }) : Response.json({ detail: "stop here" }, { status: 400 })
  ));
  vi.stubGlobal("fetch", fetcher);
  render(<MemoryRouter initialEntries={["/applications/app_1"]}><Page /></MemoryRouter>);
  return fetcher;
}

it("asks in the floating Assistant and stays on the page", async () => {
  const opened = vi.fn();
  window.addEventListener("open-assistant", opened);
  const fetcher = setup(true);
  fireEvent.click(screen.getByRole("button", { name: "Ask" })); // even before the settings have loaded
  expect(opened).toHaveBeenCalled();
  window.removeEventListener("open-assistant", opened);
  expect(screen.getByRole("status").textContent).toBe("/applications/app_1");
  await waitFor(() => expect(fetcher.mock.calls.some(([, options]) => (
    String(options?.body).includes("Help me prepare") && String(options?.body).includes("app_1")
  ))).toBe(true));
});

it("opens the Assistant page when AI isn't connected", async () => {
  setup(false);
  await waitFor(() => {
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(screen.getByRole("status").textContent).toBe("/assistant?ask=Help+me+prepare");
  });
});
