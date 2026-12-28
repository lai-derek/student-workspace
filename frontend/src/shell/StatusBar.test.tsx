import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "../App";
import { refreshModelChoice, resetModelChoiceForTests } from "../modelChoice";
import { notify } from "../notifications";
import { resetPreferencesForTests } from "./prefs";

vi.mock("../pages/Studio", () => ({ default: () => null }));

const connected = {
  connection: "api_key", models: { api_key: "gpt-5-mini" }, revision: 1, updated_at: null,
  effective: { source: "api_key", model: "gpt-5-mini", origin: "saved" }, problem: null,
};
const needsModel = {
  connection: "api_key", models: {}, revision: 1, updated_at: null, effective: null,
  problem: { problem: "choose_model", message: "Choose a model.", source: "api_key", alternatives: [] },
};
const disconnected = {
  connection: null, models: {}, revision: 0, updated_at: null, effective: null,
  problem: { problem: "no_connection", message: "Connect AI.", source: null, alternatives: [] },
};

let choice: () => Response | Promise<Response>;
let asked = 0;
beforeEach(() => {
  resetPreferencesForTests();
  resetModelChoiceForTests();
  asked = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/ai/model-choice") {
      asked += 1;
      return choice();
    }
    if (url === "/api/sections") return Response.json([]);
    if (url === "/api/ui-preferences") return Response.json({ theme: "system", sidebar: "expanded", revision: 0 });
    return Response.json({});
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** A cold launch straight onto Opportunities: nothing has opened Settings or the Assistant. */
function launch() {
  render(<MemoryRouter initialEntries={["/opportunities"]}><App /></MemoryRouter>);
  return screen.getByRole("contentinfo", { name: "Status" });
}

it("shows the connected model on a cold launch into Opportunities", async () => {
  choice = () => Response.json(connected);
  const footer = launch();
  expect(await screen.findByText("AI: gpt-5-mini", undefined, { container: footer } as never)).toBeTruthy();
  expect(footer.textContent).not.toMatch(/not connected/);
});

it("says checking while the status loads, never not connected", async () => {
  let answer!: (value: Response) => void;
  choice = () => new Promise<Response>((resolve) => { answer = resolve; });
  const footer = launch();
  expect(footer.textContent).toMatch(/AI: checking…/);
  await act(async () => answer(Response.json(connected)));
  expect(footer.textContent).toMatch(/AI: gpt-5-mini/);
});

it("tells a provider that needs a model from a real disconnection, and an unreadable status from both", async () => {
  choice = () => Response.json(needsModel);
  let footer = launch();
  await vi.waitFor(() => expect(footer.textContent).toMatch(/AI: choose a model/));
  cleanup();
  resetModelChoiceForTests();
  choice = () => Response.json(disconnected);
  footer = launch();
  await vi.waitFor(() => expect(footer.textContent).toMatch(/AI not connected/));
  cleanup();
  resetModelChoiceForTests();
  choice = () => Response.json({ detail: "The status couldn't be read." }, { status: 500 });
  footer = launch();
  await vi.waitFor(() => expect(footer.textContent).toMatch(/AI status unavailable/));
});

it("follows a connection change and reads the status again when the window regains focus", async () => {
  choice = () => Response.json(disconnected);
  const footer = launch();
  await vi.waitFor(() => expect(footer.textContent).toMatch(/AI not connected/));
  // Connecting in the Assistant refreshes the shared state the footer reads.
  choice = () => Response.json(connected);
  await act(async () => refreshModelChoice());
  expect(footer.textContent).toMatch(/AI: gpt-5-mini/);
  // A change made elsewhere shows when the window comes back into focus.
  choice = () => Response.json(disconnected);
  const before = asked;
  await act(async () => { window.dispatchEvent(new Event("focus")); });
  await vi.waitFor(() => expect(footer.textContent).toMatch(/AI not connected/));
  expect(asked).toBe(before + 1);
});

it("removes a notification once its action is used", async () => {
  choice = () => Response.json(connected);
  launch();
  const run = vi.fn();
  act(() => notify("Archived Lab.", { action: { label: "Undo", run } }));
  fireEvent.click(screen.getByRole("button", { name: "Undo" }));
  expect(run).toHaveBeenCalledOnce();
  expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
});
