import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { WhyThisResult } from "./ResultDetail";
import type { Answers } from "./client";

afterEach(() => cleanup());

const answers: Answers = {
  why: [{ reason: "Matches your search: Near Los Angeles", evidence: "Los Angeles, CA" }, { reason: "Found through synthetic-board", evidence: null }],
  matches: [{ requirement: "Required: coursework in circuits", mandatory: true, from: { title: "Synthetic oscillator board" } }],
  disqualifiers: {
    confirmed: [{ requirement: "Must be pursuing a PhD", evidence: "Must be pursuing a PhD." }],
    uncertain: [{ requirement: "US work authorization", why: "the source doesn't say" }],
  },
  verified: {
    opening: "listed", reference_only: false, last_success: "2026-12-10T00:00:00Z", source: "synthetic-board",
    source_url: "https://synthetic.invalid/jobs/1", failed_since: "2026-12-19T00:00:00Z",
    statement: "Listed by synthetic-board on 2026-12-10; not yet seen on the employer's own site. A later check failed on 2026-12-19, so this is from the last successful read.",
  },
  unknown: ["Pay", "Deadline"],
};

it("answers why, what matches, what could rule the student out, when it was verified and what's unknown", () => {
  render(<WhyThisResult answers={answers} />);
  expect(screen.getByText(/Matches your search: Near Los Angeles\. Found through synthetic-board/)).toBeTruthy();
  expect(screen.getByText(/coursework in circuits \(from Synthetic oscillator board\)/)).toBeTruthy();
  expect(screen.getByText("Confirmed: Must be pursuing a PhD.")).toBeTruthy();
  expect(screen.getByText(/Not confirmed: US work authorization \(the source doesn't say\)/)).toBeTruthy();
  expect(screen.getByText("Last verified")).toBeTruthy();
  expect(screen.getByText(/A later check failed on 2026-12-19/)).toBeTruthy();
  expect(screen.getByText("Pay, Deadline")).toBeTruthy();
});

it("calls a saved link a reference, never a verified opening", () => {
  render(
    <WhyThisResult
      answers={{ ...answers, verified: { ...answers.verified, reference_only: true, failed_since: null, statement: "A link you saved. Saving it doesn't confirm that the opening exists." } }}
    />,
  );
  expect(screen.getByText("Saved reference")).toBeTruthy();
  expect(screen.queryByText("Last verified")).toBeNull();
  expect(screen.queryByText("Source")).toBeNull();
});
