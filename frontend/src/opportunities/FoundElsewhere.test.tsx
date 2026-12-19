import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import FoundElsewhere from "./FoundElsewhere";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("opens the four sites only as links and saves a private reference with its origin", async () => {
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({ url, body });
    if (url.endsWith("/elsewhere/shortcuts"))
      return Response.json([
        { origin: "google-jobs", label: "Google job search", url: "https://www.google.com/search?q=x", note: "", sends: "engineering internship jobs" },
        { origin: "handshake", label: "Handshake", url: "https://app.joinhandshake.com/", note: "", sends: null },
      ]);
    if (url.endsWith("/add/reference")) return Response.json({ status: "added", opportunity_id: "opp_1", reason: null, origins: ["handshake"] });
    return Response.json({ detail: "not stubbed" }, { status: 404 });
  }));
  const added = vi.fn();
  render(<FoundElsewhere onAdded={added} onError={() => {}} />);
  const handshake = await screen.findByText("Open Handshake");
  expect(handshake.getAttribute("href")).toBe("https://app.joinhandshake.com/");
  expect(screen.getByText(/searches for “engineering internship jobs”/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Company"), { target: { value: "Quiet Oscillator Co" } });
  fireEvent.change(screen.getByLabelText("Role"), { target: { value: "Analog Test Intern" } });
  fireEvent.change(screen.getByLabelText("Notes (private)"), { target: { value: "Campus-only" } });
  fireEvent.click(screen.getByText("Save to your board"));
  await waitFor(() => expect(added).toHaveBeenCalled());
  const saved = calls.find((call) => call.url.endsWith("/add/reference"));
  expect(saved?.body).toEqual({ origin: "handshake", company: "Quiet Oscillator Co", role: "Analog Test Intern", notes: "Campus-only" });
  // Nothing but the app's own routes was requested: the sites themselves are never fetched.
  expect(calls.every((call) => call.url.startsWith("/api/"))).toBe(true);
});
