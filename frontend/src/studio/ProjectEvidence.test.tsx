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
  expect(await screen.findByText(/Needs your review/, { selector: "span" })).toBeTruthy();
  const saved = calls.find((call) => call.url.endsWith("/p1/evidence") && call.body);
  expect(saved?.body).toEqual({ repository: "o/r", commit: "a".repeat(40), paths: ["README.md"] });
  fireEvent.click(screen.getByText("Approve"));
  await waitFor(() => expect(screen.getByText(/Approved/, { selector: "span" })).toBeTruthy());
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

// ---------- second review: drafts, removed files, failed corrections ----------

const connected = (extra: Record<string, unknown> = {}) => ({
  repository: "o/r",
  snapshots: [{ path: "README.md", commit: "a".repeat(40), retrieved_at: "2026-12-20T00:00:00Z" }],
  claims: { c1: { ...claim, usable: true } },
  notes: {},
  refresh: null,
  ...extra,
});

function server(routes: (url: string, method: string, body: unknown) => Response | Promise<Response> | undefined) {
  const calls: { url: string; method: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const body = options?.body ? JSON.parse(String(options.body)) : undefined;
    const method = options?.method ?? "GET";
    calls.push({ url, method, body });
    return (await routes(url, method, body)) ?? Response.json({ detail: "not stubbed" }, { status: 404 });
  }));
  return calls;
}

it("keeps an unsaved ownership note through approve, undo and a check for changes", async () => {
  let state = connected();
  const calls = server((url, method) => {
    if (url.endsWith("/claims/c1")) {
      state = connected({ claims: { c1: { ...claim, usable: true, status: "approved", undo: "t1" } } });
      return Response.json({});
    }
    if (url.endsWith("/evidence/undo")) { state = connected(); return Response.json({}); }
    if (url.endsWith("/evidence/refresh")) return Response.json({ status: "unchanged" });
    if (url.endsWith("/evidence/notes")) {
      state = connected({ notes: { decisions: "Picked the scheduler design." } });
      return Response.json(state.notes);
    }
    if (url.endsWith("/p1/evidence") && method === "GET") return Response.json(state);
  });
  render(<ProjectEvidence projectId="p1" />);
  const box = (await screen.findByLabelText("Decisions you made")) as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: "Picked the scheduler design." } });
  fireEvent.click(screen.getByText("Approve"));
  await screen.findByText("Undo");
  expect((screen.getByLabelText("Decisions you made") as HTMLTextAreaElement).value).toBe("Picked the scheduler design.");
  fireEvent.click(screen.getByText("Undo"));
  await screen.findByText("Approve");
  fireEvent.click(screen.getByText("Check for changes"));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/evidence/refresh"))).toBe(true));
  await waitFor(() => expect(screen.getByText("Check for changes").hasAttribute("disabled")).toBe(false));
  expect((screen.getByLabelText("Decisions you made") as HTMLTextAreaElement).value).toBe("Picked the scheduler design.");
  expect(screen.getByText(/not saved yet/)).toBeTruthy();
  fireEvent.click(screen.getByText("Save notes"));
  await waitFor(() => expect(screen.queryByText(/not saved yet/)).toBeNull());
  expect(calls.find((call) => call.url.endsWith("/evidence/notes"))?.body).toEqual({ notes: { decisions: "Picked the scheduler design." } });
});

it("keeps each project's draft under its own project and asks before discarding", async () => {
  server((url, method) => {
    if (url.endsWith("/p2/evidence") && method === "GET") return Response.json(connected({ notes: { decisions: "Saved for p2." } }));
    if (url.endsWith("/p3/evidence") && method === "GET") return Response.json(connected());
  });
  const view = render(<ProjectEvidence projectId="p3" />);
  fireEvent.change(await screen.findByLabelText("Decisions you made"), { target: { value: "Draft for p3" } });
  view.rerender(<ProjectEvidence projectId="p2" />);
  await waitFor(() => expect((screen.getByLabelText("Decisions you made") as HTMLTextAreaElement).value).toBe("Saved for p2."));
  expect(screen.queryByText(/not saved yet/)).toBeNull();
  view.rerender(<ProjectEvidence projectId="p3" />);
  await waitFor(() => expect((screen.getByLabelText("Decisions you made") as HTMLTextAreaElement).value).toBe("Draft for p3"));
  const confirm = vi.fn(() => false);
  vi.stubGlobal("confirm", confirm);
  fireEvent.click(screen.getByText("Discard changes"));
  expect(confirm).toHaveBeenCalled();
  expect((screen.getByLabelText("Decisions you made") as HTMLTextAreaElement).value).toBe("Draft for p3");
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByText("Discard changes"));
  expect((screen.getByLabelText("Decisions you made") as HTMLTextAreaElement).value).toBe("");
});

it("keeps edits typed while a save is on its way", async () => {
  let release: () => void = () => {};
  server((url, method) => {
    if (url.endsWith("/evidence/notes"))
      return new Promise<Response>((resolve) => { release = () => resolve(Response.json({ decisions: "First" })); });
    if (url.endsWith("/p4/evidence") && method === "GET") return Response.json(connected({ notes: { decisions: "" } }));
  });
  render(<ProjectEvidence projectId="p4" />);
  const box = await screen.findByLabelText("Decisions you made");
  fireEvent.change(box, { target: { value: "First" } });
  fireEvent.click(screen.getByText("Save notes"));
  fireEvent.change(box, { target: { value: "First, then more" } });
  release();
  await waitFor(() => expect(screen.getByText("Check for changes").hasAttribute("disabled")).toBe(false));
  expect((screen.getByLabelText("Decisions you made") as HTMLTextAreaElement).value).toBe("First, then more");
  expect(screen.getByText(/not saved yet/)).toBeTruthy();
});

it("keeps a correction open with its draft when saving fails, and closes it once saved", async () => {
  let attempt = 0;
  const calls = server((url, method) => {
    if (url.endsWith("/claims/c1")) {
      attempt += 1;
      if (attempt === 1) return Response.json({ detail: "Write the corrected claim in at most 400 characters." }, { status: 400 });
      if (attempt === 2) throw new TypeError("Failed to fetch");
      return Response.json({});
    }
    if (url.endsWith("/p5/evidence") && method === "GET")
      return Response.json(attempt >= 3 ? connected({ claims: { c1: { ...claim, usable: true, status: "corrected", text: "2.4 ms per voice block", observation: { ...claim.observation, text: "- Voice render: 2.4 ms per block" } } } }) : connected());
  });
  render(<ProjectEvidence projectId="p5" />);
  fireEvent.click(await screen.findByText("Correct"));
  fireEvent.change(screen.getByLabelText("Corrected claim"), { target: { value: "2.4 ms per voice block" } });
  fireEvent.click(screen.getByText("Save"));
  expect(await screen.findByText(/at most 400 characters/)).toBeTruthy();
  expect((screen.getByLabelText("Corrected claim") as HTMLInputElement).value).toBe("2.4 ms per voice block");
  fireEvent.click(screen.getByText("Save"));
  expect(await screen.findByText(/isn't responding/)).toBeTruthy();
  expect((screen.getByLabelText("Corrected claim") as HTMLInputElement).value).toBe("2.4 ms per voice block");
  fireEvent.click(screen.getByText("Save"));
  await waitFor(() => expect(screen.queryByLabelText("Corrected claim")).toBeNull());
  expect(screen.getByText(/The document says: - Voice render/)).toBeTruthy();  // original beside the correction
  expect(calls.filter((call) => call.url.endsWith("/claims/c1"))).toHaveLength(3);  // one write per press
});

it("says when a correction saved but the panel couldn't reload", async () => {
  let saved = false;
  server((url, method) => {
    if (url.endsWith("/claims/c1")) { saved = true; return Response.json({}); }
    if (url.endsWith("/p6/evidence") && method === "GET")
      return saved ? Response.json({ detail: "busy" }, { status: 503 }) : Response.json(connected());
  });
  render(<ProjectEvidence projectId="p6" />);
  fireEvent.click(await screen.findByText("Correct"));
  fireEvent.change(screen.getByLabelText("Corrected claim"), { target: { value: "New wording" } });
  fireEvent.click(screen.getByText("Save"));
  expect(await screen.findByText(/Saved, but the panel couldn't show the latest/)).toBeTruthy();
  expect(screen.queryByLabelText("Corrected claim")).toBeNull();
});

it("lists a removed file apart, keeps its copy and offers a replacement or acceptance", async () => {
  let state: Record<string, unknown> = connected({
    claims: { c1: { ...claim, usable: false, status: "needs-reconcile" } },
    refresh: { status: "changed", changed: [], deleted: ["README.md"], at: "2026-12-20T01:00:00Z" },
  });
  const calls = server((url, method) => {
    if (url.endsWith("/evidence/preview"))
      return Response.json({ repository: "o/r", ref: "HEAD", commit: "c".repeat(40), truncated: false, files: [{ path: "NOTES.md", size: 10, suggested: true, too_large: false }] });
    if (url.endsWith("/evidence/removed")) {
      state = connected({ snapshots: [], retired: [{ path: "README.md", commit: "a".repeat(40), retrieved_at: "2026-12-20T00:00:00Z", acknowledged_at: "x" }], claims: { c1: { ...claim, usable: false, obsolete: true, status: "needs-reconcile" } } });
      return Response.json(state);
    }
    if (url.endsWith("/p7/evidence") && method === "GET") return Response.json(state);
  });
  render(<ProjectEvidence projectId="p7" />);
  expect(await screen.findByText(/README.md was removed from the repository/)).toBeTruthy();
  expect(screen.queryByText("Read the changed files again")).toBeNull();  // nothing there to read
  expect(screen.getByText(`view it at ${"a".repeat(7)}`).getAttribute("href")).toBe(`https://github.com/o/r/blob/${"a".repeat(40)}/README.md`);
  fireEvent.click(screen.getByText("Choose a replacement"));
  expect(await screen.findByText(/Choose up to 7 files from o\/r/)).toBeTruthy();
  fireEvent.click(screen.getByText("Cancel"));
  fireEvent.click(screen.getByText("Accept that it's gone"));
  expect(await screen.findByText(/Removed earlier, kept for the record/)).toBeTruthy();
  expect(calls.find((call) => call.url.endsWith("/evidence/removed"))?.body).toEqual({ path: "README.md" });
  expect(screen.getByText(/No longer in the document/)).toBeTruthy();
});

it("reads only the changed files still there and says which one can't be read", async () => {
  let state: Record<string, unknown> = connected({
    snapshots: [
      { path: "README.md", commit: "a".repeat(40), retrieved_at: "2026-12-20T00:00:00Z" },
      { path: "docs/A.md", commit: "a".repeat(40), retrieved_at: "2026-12-20T00:00:00Z" },
    ],
    refresh: { status: "changed", changed: ["README.md", "docs/A.md"], deleted: [], at: "x" },
  });
  const calls = server((url, method) => {
    if (url.endsWith("/evidence/preview"))
      return Response.json({ repository: "o/r", ref: "HEAD", commit: "d".repeat(40), truncated: false, files: [{ path: "README.md", size: 10, suggested: true, too_large: false }] });
    if (url.endsWith("/p8/evidence") && method === "POST") {
      state = { ...state, refresh: { status: "changed", changed: ["docs/A.md"], deleted: [], at: "x" } };
      return Response.json(state);
    }
    if (url.endsWith("/p8/evidence") && method === "GET") return Response.json(state);
  });
  render(<ProjectEvidence projectId="p8" />);
  fireEvent.click(await screen.findByText("Read the changed files again"));
  expect(await screen.findByText(/docs\/A.md can't be read now/)).toBeTruthy();
  expect(calls.find((call) => call.method === "POST" && call.url.endsWith("/p8/evidence"))?.body).toEqual({ repository: "o/r", commit: "d".repeat(40), paths: ["README.md"] });
  expect(screen.getByText(/Changed on GitHub: docs\/A.md\./)).toBeTruthy();  // still unresolved, still shown
});

it("adds documents to a connected repository and filters claims by file, experiment and status", async () => {
  const second = { ...claim, id: "c2", path: "docs/SEARCH.md", text: "Index refresh: 140 ms", status: "approved", usable: true, observation: { ...claim.observation, section: "unknown", result: "140 ms" } };
  const changedClaim = { ...claim, usable: true, changed_from: { result: ["2.4 ms", "2.1 ms"], baseline: ["vs 9.8 ms", "vs 8.0 ms"] }, observation: { ...claim.observation, context: ["## Benchmarks", "- Voice render: 2.1 ms"] } };
  const calls = server((url, method) => {
    if (url.endsWith("/evidence/preview"))
      return Response.json({ repository: "o/r", ref: "HEAD", commit: "e".repeat(40), truncated: false, files: [{ path: "README.md", size: 10, suggested: true, too_large: false }, { path: "docs/SEARCH.md", size: 10, suggested: true, too_large: false }] });
    if (url.endsWith("/p9/evidence") && method === "POST") return Response.json({});
    if (url.endsWith("/p9/evidence") && method === "GET") return Response.json(connected({ claims: { c1: changedClaim, c2: second } }));
  });
  render(<ProjectEvidence projectId="p9" />);
  expect(await screen.findByText(/result 2.4 ms → 2.1 ms; baseline vs 9.8 ms → vs 8.0 ms/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Experiment"), { target: { value: "Unspecified" } });
  expect(screen.queryByText(/Voice render: 2.4 ms per block/)).toBeNull();
  expect(screen.getByText(/Index refresh: 140 ms/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Experiment"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Review status"), { target: { value: "proposed" } });
  expect(screen.queryByText(/Index refresh: 140 ms/)).toBeNull();
  fireEvent.click(screen.getByText("Add documents"));
  expect(await screen.findByText(/Choose up to 7 files/)).toBeTruthy();
  expect(screen.queryByLabelText("README.md")).toBeNull();  // already kept, not offered again
  fireEvent.click(screen.getByLabelText("docs/SEARCH.md"));
  fireEvent.click(screen.getByText("Save these as evidence"));
  await waitFor(() => expect(calls.some((call) => call.method === "POST" && call.url.endsWith("/p9/evidence"))).toBe(true));
  expect(calls.find((call) => call.method === "POST" && call.url.endsWith("/p9/evidence"))?.body).toEqual({ repository: "o/r", commit: "e".repeat(40), paths: ["docs/SEARCH.md"] });
});
