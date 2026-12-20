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

it("keeps the form when a saved role has a different deadline until the student chooses", async () => {
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({ url, body });
    if (url.endsWith("/elsewhere/shortcuts")) return Response.json([]);
    if (url.endsWith("/add/reference"))
      return Response.json({
        status: "existing", opportunity_id: "opp_1", reason: null, origins: ["google-jobs", "wellfound"], note_saved: true,
        deadline: "conflict",
        deadline_conflict: { current: "2027-03-01", current_source: "stated", proposed: "2027-04-12", origin: "wellfound", at: "2026-12-20T00:00:00Z" },
      });
    if (url.endsWith("/items/opp_1/deadline")) return Response.json({ status: "resolved", deadline: { date: "2027-04-12", source: "stated" } });
    return Response.json({ detail: "not stubbed" }, { status: 404 });
  }));
  const added = vi.fn();
  render(<FoundElsewhere onAdded={added} onError={() => {}} />);
  fireEvent.change(screen.getByLabelText("Where you found it"), { target: { value: "wellfound" } });
  fireEvent.change(screen.getByLabelText("Company"), { target: { value: "Quiet Oscillator Co" } });
  fireEvent.change(screen.getByLabelText("Role"), { target: { value: "Analog Test Intern" } });
  fireEvent.change(screen.getByLabelText("Deadline (optional)"), { target: { value: "2027-04-12" } });
  fireEvent.change(screen.getByLabelText("Notes (private)"), { target: { value: "Referral bonus" } });
  fireEvent.click(screen.getByText("Save to your board"));
  expect(await screen.findByText(/already on your board with the deadline 2027-03-01/)).toBeTruthy();
  // Nothing is cleared while the choice is open.
  expect((screen.getByLabelText("Notes (private)") as HTMLTextAreaElement).value).toBe("Referral bonus");
  expect((screen.getByLabelText("Deadline (optional)") as HTMLInputElement).value).toBe("2027-04-12");
  expect(added).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Use 2027-04-12"));
  await waitFor(() => expect(added).toHaveBeenCalled());
  expect(calls.find((call) => call.url.endsWith("/items/opp_1/deadline"))?.body).toEqual({ choice: "use" });
  expect((screen.getByLabelText("Notes (private)") as HTMLTextAreaElement).value).toBe("");
});

it("keeps everything typed when saving fails", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/elsewhere/shortcuts")) return Response.json([]);
    return Response.json({ detail: "the deadline must be a date like 2027-01-15" }, { status: 400 });
  }));
  const failed = vi.fn();
  render(<FoundElsewhere onAdded={() => {}} onError={failed} />);
  fireEvent.change(screen.getByLabelText("Company"), { target: { value: "Quiet Oscillator Co" } });
  fireEvent.change(screen.getByLabelText("Role"), { target: { value: "Analog Test Intern" } });
  fireEvent.change(screen.getByLabelText("Notes (private)"), { target: { value: "Keep me" } });
  fireEvent.click(screen.getByText("Save to your board"));
  await waitFor(() => expect(failed).toHaveBeenCalled());
  expect((screen.getByLabelText("Notes (private)") as HTMLTextAreaElement).value).toBe("Keep me");
});
