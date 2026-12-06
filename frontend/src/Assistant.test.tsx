import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { RunReview } from "./Assistant";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows every proposal and the complete URL before the student confirms a fetch", async () => {
  const run = {
    id: "airun_synthetic",
    kind: "chat",
    status: "completed",
    proposals: Array.from({ length: 10 }, (_, index) => ({
      id: "draft-" + index,
      kind: "file",
      label: "Example draft " + index,
      status: "applied",
    })).concat([{
      id: "link",
      kind: "link",
      label: "Posting link",
      status: "proposed",
    }]),
  };
  const url = "https://jobs.example/posting?source=synthetic%20link&code=example";
  const fetcher = vi.fn().mockResolvedValue({
    ok: true,
    json: () => Promise.resolve({
      ...run,
      proposals: run.proposals.map((item) => item.id === "link" ? { ...item, url } : item),
    }),
  });
  vi.stubGlobal("fetch", fetcher);
  render(
    <MemoryRouter initialEntries={["/assistant/runs/" + run.id]}>
      <Routes>
        <Route path="/assistant/runs/:runId" element={<RunReview />} />
      </Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText("Proposals (11)")).toBeTruthy();
  for (const proposal of run.proposals) {
    expect(screen.getByRole("heading", { name: proposal.label })).toBeTruthy();
  }
  expect(screen.getByText(url)).toBeTruthy();
  expect(fetcher).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Fetch this URL" }));
  await waitFor(() => expect(fetcher).toHaveBeenCalledWith(
    "/api/ai/runs/airun_synthetic/proposals/link",
    expect.objectContaining({
      method: "POST", body: JSON.stringify({ choice: "confirm" }),
      headers: expect.objectContaining({ "X-Student-Workspace": "1" }),
    }),
  ));
});
