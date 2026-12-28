import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Application } from "../api";
import { resetPreferencesForTests, seedPreferencesForTests } from "../shell/prefs";
import TrackerBoard, { ordered } from "./TrackerBoard";

beforeEach(() => resetPreferencesForTests());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const app = (id: string, status: Application["status"], extra: Partial<Application> = {}) => ({
  application_id: id, title: `Role ${id}`, path: `applications/${id}`, status, archived: false, open: true,
  opportunity: null, preparation: undefined, history: [], ...extra,
}) as unknown as Application;

it("orders pinned, then manual order, then last opened; background updates never reshuffle", () => {
  const items = [app("a", "in-progress"), app("b", "in-progress"), app("c", "in-progress"), app("d", "in-progress")];
  const prefs = { tracker_pins: ["d"], tracker_order: { active: ["c"] }, tracker_opened: { a: "2026-12-18T10:00:00Z", b: "2026-12-19T10:00:00Z" } };
  expect(ordered(items, "active", prefs).map((a) => a.application_id)).toEqual(["d", "c", "b", "a"]);
  // A late preparation result changes the record, not its place.
  const updated = items.map((a) => (a.application_id === "a" ? { ...a, preparation: { status: "ready_for_review" } } as Application : a));
  expect(ordered(updated, "active", prefs).map((a) => a.application_id)).toEqual(["d", "c", "b", "a"]);
});

it("pins, reorders and moves a card through the ordinary status change only", async () => {
  seedPreferencesForTests({});
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : null;
    calls.push({ url, body });
    if (url === "/api/ui-preferences") return Response.json({ ...body.changes, revision: 1 });
    return Response.json({});
  }));
  const changed = vi.fn();
  render(<MemoryRouter><TrackerBoard items={[app("a", "in-progress"), app("b", "in-progress")]} onChanged={changed} /></MemoryRouter>);
  const column = screen.getByRole("listitem", { name: "In progress (2)" });
  fireEvent.click(within(within(column).getByRole("group", { name: "Actions for Role b" })).getByRole("button", { name: "Pin to the top" }));
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ changes: { tracker_pins: ["b"] } }));
  fireEvent.click(within(within(column).getByRole("group", { name: "Actions for Role a" })).getByRole("button", { name: "Move to Submitted" }));
  await waitFor(() => expect(changed).toHaveBeenCalled());
  const status = calls.find((call) => call.url.endsWith("/status"))!;
  expect(status.url).toBe("/api/applications/a/status");
  expect(status.body).toMatchObject({ status: "submitted" });
  // Moving to Submitted only records the status: nothing is sent, filled or submitted.
  expect(calls.some((call) => /submit|browser|drafting/.test(call.url))).toBe(false);
});

it("puts a card back when the move fails, and asks for the interview date inline", async () => {
  seedPreferencesForTests({});
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (
    url.endsWith("/status") ? Response.json({ detail: "Disk is busy." }, { status: 400 }) : Response.json({})
  )));
  render(<MemoryRouter><TrackerBoard items={[app("a", "submitted")]} onChanged={() => undefined} /></MemoryRouter>);
  fireEvent.click(within(screen.getByRole("group", { name: "Actions for Role a" })).getByRole("button", { name: /^Move to Interview/ }));
  fireEvent.change(screen.getByLabelText("Interview date"), { target: { value: "2027-01-12" } });
  fireEvent.click(screen.getByRole("button", { name: "Move" }));
  expect(await screen.findByText(/Role a stayed in its column: Disk is busy\./)).toBeTruthy();
  expect(screen.getByRole("listitem", { name: "Submitted (1)" })).toBeTruthy();
});

it("says when a closed card is archived", () => {
  seedPreferencesForTests({});
  render(<MemoryRouter><TrackerBoard items={[app("a", "interview", { archived: true }), app("b", "rejected")]} onChanged={() => undefined} /></MemoryRouter>);
  expect(within(screen.getByRole("listitem", { name: "Closed (2)" })).getAllByText("Archived")).toHaveLength(1);
});

it("shows the date a card has to be ready by", () => {
  render(<MemoryRouter><TrackerBoard items={[app("a", "interview"), app("b", "in-progress")]} onChanged={() => undefined}
    when={(a) => (a.application_id === "a" ? "Interview Jan 12, 2027" : null)} /></MemoryRouter>);
  expect(screen.getByRole("listitem", { name: "Interview (1)" }).textContent).toContain("Interview Jan 12, 2027");
});
