import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ProjectEvidence from "./ProjectEvidence";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const claim = {
  id: "c1", status: "proposed", text: "Voice render: 2.4 ms per block", path: "README.md",
  observation: { kind: "measured", result: "2.4 ms", section: "Benchmarks", permalink: "https://github.com/o/r/blob/abc/README.md#L7", caveats: "unknown", sample_size: "30", baseline: "vs 9.8 ms", hardware: "unknown" },
};

it("previews public docs, saves chosen files and needs approval before a claim counts", async () => {
  let state: Record<string, unknown> = { repository: null, snapshots: [], claims: {}, notes: {} };
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({ url, body });
    if (url.endsWith("/evidence/preview"))
      return Response.json({ repository: "o/r", ref: "HEAD", commit: "a".repeat(40), truncated: false, files: [{ path: "README.md", size: 900, suggested: true, too_large: false }, { path: "notes.md", size: 10, suggested: false, too_large: false }] });
    if (url.endsWith("/claims/c1")) {
      state = { ...state, claims: { c1: { ...claim, status: "approved", undo: "t1" } } };
      return Response.json(state.claims);
    }
    if (url.endsWith("/p1/evidence") && options?.method === "POST") {
      state = { repository: "o/r", snapshots: [{ path: "README.md", commit: "a".repeat(40), retrieved_at: "2026-12-20T00:00:00Z" }], claims: { c1: claim }, notes: {} };
      return Response.json(state);
    }
    if (url.endsWith("/p1/evidence")) return Response.json(state);
    return Response.json({ detail: "not stubbed" }, { status: 404 });
  }));
  render(<ProjectEvidence projectId="p1" />);
  fireEvent.change(await screen.findByLabelText(/Public repository/), { target: { value: "o/r" } });
  fireEvent.click(screen.getByText("Look at its documents"));
  expect(await screen.findByText(/Choose up to 8 files from o\/r/)).toBeTruthy();
  fireEvent.click(screen.getByText("Save these as evidence"));
  expect(await screen.findByText(/Needs your review/)).toBeTruthy();
  const saved = calls.find((call) => call.url.endsWith("/p1/evidence") && call.body);
  expect(saved?.body).toEqual({ repository: "o/r", commit: "a".repeat(40), paths: ["README.md"] });
  fireEvent.click(screen.getByText("Approve"));
  await waitFor(() => expect(screen.getByText(/Approved/)).toBeTruthy());
  expect(screen.getByText("Undo")).toBeTruthy();
});

it("offers only Reject on claims whose document changed, and reads the changed files again", async () => {
  const commit = "b".repeat(40);
  let state: Record<string, unknown> = {
    repository: "o/r",
    snapshots: [{ path: "README.md", commit: "a".repeat(40), retrieved_at: "2026-12-20T00:00:00Z" }],
    claims: {
      c1: { ...claim, status: "needs-reconcile", usable: false },
      c2: { ...claim, id: "c2", status: "needs-reconcile", obsolete: true, usable: false, text: "Old figure" },
    },
    notes: {},
    refresh: { status: "changed", at: "2026-12-20T01:00:00Z", changed: ["README.md", "gone.md"], deleted: ["gone.md"] },
  };
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    calls.push({ url, body });
    if (url.endsWith("/evidence/preview"))
      return Response.json({ repository: "o/r", ref: "HEAD", commit, truncated: false, files: [{ path: "README.md", size: 900, suggested: true, too_large: false }] });
    if (url.endsWith("/p1/evidence") && options?.method === "POST") {
      state = { ...state, claims: { c1: { ...claim, status: "needs-reconcile", usable: true } }, refresh: undefined };
      return Response.json(state);
    }
    if (url.endsWith("/p1/evidence")) return Response.json(state);
    return Response.json({ detail: "not stubbed" }, { status: 404 });
  }));
  render(<ProjectEvidence projectId="p1" />);
  expect(await screen.findByText(/No longer in the document/)).toBeTruthy();
  expect(screen.queryByText("Approve")).toBeNull();
  expect(screen.queryByText("Correct")).toBeNull();
  expect(screen.getAllByText("Reject")).toHaveLength(2);
  fireEvent.click(screen.getByText("Read the changed files again"));
  await waitFor(() => expect(screen.getByText("Correct")).toBeTruthy());
  const saved = calls.find((call) => call.url.endsWith("/p1/evidence") && call.body);
  expect(saved?.body).toEqual({ repository: "o/r", commit, paths: ["README.md"] });
});
