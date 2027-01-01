import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { ConnectCard, type AiSettings } from "./AiConnection";
import { resetModelChoiceForTests } from "./modelChoice";
import SearchSuggestions from "./SearchSuggestions";

const none: AiSettings = {
  chatgpt: false, chatgpt_signed_in: false, api_key: false, claude: false, gemini: false,
  pending: false, autosave: false, notice: "",
};
let sent: { url: string; body: Record<string, string> }[] = [];
let now: AiSettings;

beforeEach(() => {
  sent = [];
  now = { ...none };
  resetModelChoiceForTests();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body ?? "{}"));
      sent.push({ url, body });
      if (url.endsWith("/connect-key")) now = { ...now, [body.source]: true };
      if (url.includes("/disconnect/")) {
        now = { ...now, [url.split("/").pop()!]: false };
        return Response.json({ message: "Removed." });
      }
    }
    if (url.includes("/models/")) return Response.json({ models: ["synthetic-model"] });
    if (url.endsWith("/model-choice")) return Response.json({ connection: null, models: {}, revision: 0, effective: null });
    return Response.json(now);
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function Card({ start = none }: { start?: AiSettings }) {
  const [settings, setSettings] = useState<AiSettings | undefined>(start);
  return <MemoryRouter><ConnectCard settings={settings} setSettings={setSettings} /></MemoryRouter>;
}

test.each([
  ["OpenAI", "api_key", "OpenAI API key", "Connected with an OpenAI API key."],
  ["Claude", "claude", "Claude API key", "Connected with a Claude API key."],
  ["Gemini", "gemini", "Gemini API key", "Connected with a Gemini API key."],
])("a %s key is connected and removed", async (service, source, label, connected) => {
  render(<Card />);
  fireEvent.change(screen.getByLabelText("Service"), { target: { value: source } });
  fireEvent.change(screen.getByLabelText(label), { target: { value: "synthetic-key" } });
  fireEvent.click(screen.getByRole("button", { name: "Connect key" }));
  expect(await screen.findByText(connected)).toBeTruthy();
  expect(sent).toEqual([{ url: "/api/ai/connect-key", body: { key: "synthetic-key", source } }]);
  // It's no longer offered, and what was typed is gone.
  expect(screen.queryByLabelText(label)).toBeNull();
  expect([...document.querySelectorAll("input")].every((input) => input.value !== "synthetic-key")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: `Remove ${service} key` }));
  await waitFor(() => expect(screen.queryByText(connected)).toBeNull());
  expect(sent[1].url).toBe("/api/ai/disconnect/" + source);
});

test("a key typed for one service isn't sent to another", () => {
  render(<Card />);
  fireEvent.change(screen.getByLabelText("OpenAI API key"), { target: { value: "synthetic-key" } });
  fireEvent.change(screen.getByLabelText("Service"), { target: { value: "gemini" } });
  expect((screen.getByLabelText("Gemini API key") as HTMLInputElement).value).toBe("");
  expect(screen.getByText(/With a free key, Google may use what the app sends/)).toBeTruthy();
});

test("Google's search suggestions are shown where nothing in them can run", () => {
  render(<SearchSuggestions items={["<a href='https://google.com/search?q=acme'>acme</a>"]} />);
  const frame = screen.getByTitle("Google Search suggestions");
  expect(frame.getAttribute("sandbox")).toBe("allow-popups allow-popups-to-escape-sandbox");
  expect(frame.getAttribute("srcdoc")).toContain("q=acme");
});
