import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { api, type DocumentReview as Doc, type WordingReview as Wording } from "../api";
import DocumentReview from "./DocumentReview";
import WordingReview from "./WordingReview";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const wording: Wording = {
  request_path: "requests/req_20261201T000000Z_0123456789ab",
  version_id: "ver_1",
  version: "resume-2026-12-01",
  resume_name: "Hardware",
  section: "Projects",
  pages_now: 1,
  rows: [
    {
      index: 0,
      key: "bul_1:abc",
      bullet_id: "bul_1",
      entry: "Sensor Rig",
      based_on: "Built a rig.",
      current: "Built a bigger rig.",
      in_version: true,
      conflict: true,
      proposed: "Built a rig that logs 40 readings a second.",
      diff: [
        { change: "same", text: "Built a " },
        { change: "removed", text: "bigger " },
        { change: "same", text: "rig" },
        { change: "added", text: " that logs 40 readings a second" },
        { change: "same", text: "." },
      ],
      evidence: [{ id: "ev_1", title: "Rig notes", body: "" }],
      unknown_evidence: ["ev_9"],
      no_evidence: false,
      pages_if_used: 2,
      decision: null,
    },
  ],
};

it("shows the changed words, evidence, conflict and page count, and saves a choice", async () => {
  vi.spyOn(api, "wordingReview").mockResolvedValue(wording);
  const choose = vi.spyOn(api, "chooseWording").mockResolvedValue({
    ...wording,
    rows: [{ ...wording.rows[0], decision: { choice: "keep" } }],
  });
  render(
    <MemoryRouter initialEntries={["/review/wording?request=requests/req_20261201T000000Z_0123456789ab&version=ver_1"]}>
      <Routes>
        <Route path="/review/wording" element={<WordingReview />} />
      </Routes>
    </MemoryRouter>,
  );
  // The proposed wording reads first and plain; the word changes and the original follow.
  const proposed = await screen.findByText("Built a rig that logs 40 readings a second.");
  expect(proposed.closest(".change-proposed")).toBeTruthy();
  expect(screen.getByText(/that logs 40 readings/, { selector: "ins" })).toBeTruthy();
  expect(screen.getByText("bigger").tagName).toBe("DEL");
  const original = screen.getByText("Built a bigger rig.");
  expect(original.closest("details")?.open).toBe(false);
  expect(proposed.compareDocumentPosition(original) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText(/changed after the request/)).toBeTruthy();
  expect(screen.getByText("cited")).toBeTruthy();
  expect(screen.getByText("not given to the agent")).toBeTruthy();
  expect(screen.getByText(/makes the résumé 2 pages/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Save for later" }));
  await waitFor(() => expect(choose).toHaveBeenCalled());
  expect(choose.mock.calls[0][0]).toMatchObject({ key: "bul_1:abc", choice: "keep", version_id: "ver_1" });
  expect(await screen.findByText(/1 of 1 reviewed/)).toBeTruthy();
});

const doc: Doc = {
  document: { ref: "applications/lab/essay.md", kind: "markdown", name: "essay.md", readable: true },
  text: "I built a rig.",
  compare_options: [],
  changes: null,
  checks: [{ level: "error", code: "placeholder", message: 'Line 1: placeholder "TODO".' }],
  requests: [],
  request_path: "requests/req_20261201T000000Z_0123456789ab",
  comments: [
    {
      index: 0,
      key: "comment:0:abc",
      quote: "I built a rig.",
      kind: "weak-evidence",
      comment: "What did it do?",
      suggestion: "I built a rig that logs data.",
      state: "current",
      decision: null,
      accept: "revision",
    },
    {
      index: 1,
      key: "comment:1:def",
      quote: "An old sentence.",
      kind: "generic",
      comment: "Generic.",
      suggestion: null,
      state: "outdated",
      decision: null,
      accept: null,
    },
  ],
  comment_problems: [],
};

it("shows checks and comments, and accepts a suggestion as a new revision", async () => {
  vi.spyOn(api, "documentReview").mockResolvedValue(doc);
  const choose = vi
    .spyOn(api, "chooseComment")
    .mockResolvedValue({ ...doc, revision: "requests/req_20261201T000000Z_0123456789ab/revisions/essay-rev1.md" });
  render(
    <MemoryRouter initialEntries={["/applications/app_1/review?document=applications/lab/essay.md"]}>
      <Routes>
        <Route path="/applications/:applicationId/review" element={<DocumentReview />} />
      </Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText(/placeholder "TODO"/)).toBeTruthy();
  expect(screen.getByText(/outdated/)).toBeTruthy();
  const suggestion = screen.getByText("I built a rig that logs data.");
  const quote = screen.getByText("I built a rig.", { selector: "blockquote" });
  expect(suggestion.compareDocumentPosition(quote) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(quote.closest("details")?.open).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Accept as a new revision" }));
  await waitFor(() => expect(choose).toHaveBeenCalled());
  expect(choose.mock.calls[0][1]).toMatchObject({ key: "comment:0:abc", choice: "accept" });
  expect(await screen.findByText(/The original is unchanged/)).toBeTruthy();
});

it("gets AI comments on the page itself", async () => {
  const load = vi.spyOn(api, "documentReview").mockResolvedValueOnce({ ...doc, comments: [] }).mockResolvedValue(doc);
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/ai/settings") return Response.json({ chatgpt: true, api_key: false });
    if (path === "/api/ai/runs" && init?.method === "POST") return Response.json({ id: "airun_1", status: "completed", proposals: [{}] });
    return Response.json({});
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/app_1/review?document=applications/lab/essay.md"]}>
      <Routes>
        <Route path="/applications/:applicationId/review" element={<DocumentReview />} />
      </Routes>
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Ask AI for comments" }));
  expect(await screen.findByText("What did it do?")).toBeTruthy();
  const sent = fetch.mock.calls.find(([path]) => path === "/api/ai/runs")!;
  expect(JSON.parse(String(sent[1]!.body))).toMatchObject({
    kind: "comments", focus: { application: "app_1", document: "applications/lab/essay.md" }, prompt: expect.stringContaining("Unclear claims"),
  });
  expect(load).toHaveBeenCalledTimes(2);
  vi.unstubAllGlobals();
});
