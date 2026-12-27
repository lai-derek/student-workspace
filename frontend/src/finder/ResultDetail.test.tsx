import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { WhyThisResult, workLine } from "./ResultDetail";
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

it("answers what matches and what could rule the student out", () => {
  render(<WhyThisResult answers={answers} />);
  expect(screen.getByText(/coursework in circuits\./)).toBeTruthy();
  expect(screen.getByText("Confirmed: Must be pursuing a PhD.")).toBeTruthy();
  expect(screen.getByText(/Not shown in your records: US work authorization\./)).toBeTruthy();
  // How it was found and what the posting leaves out aren't the student's concern here.
  expect(screen.queryByText(/synthetic-board/)).toBeNull();
});

it("shows the work as one line without the part that was cut off", () => {
  expect(workLine("- Design boards. - Test them. - Co")).toBe("Design boards. · Test them. …");
  expect(workLine("Build test-ready boards.")).toBe("Build test-ready boards.");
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
