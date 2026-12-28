import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { WhatItAsks, workLine } from "./ResultDetail";
import type { Answers, Fit, FitItem } from "./client";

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

const ask = (requirement: string, mandatory = true): FitItem => ({
  requirement, kind: mandatory ? "requirement" : "preferred", mandatory, posting_evidence: requirement, status: "supported",
  profile_evidence: { kind: "project", id: "p1", title: "Synthetic oscillator board", terms: ["position", "control"] },
});
const fit = (items: FitItem[], given = answers): Fit => ({
  items, supported: [], missing: [], hard_conflicts: [], unknown: [], gap: null, summary: "", answers: given,
});

it("lists what the posting asks for without claiming the student has it", () => {
  render(<WhatItAsks fit={fit([ask("May require access to export-controlled information."), ask("Verilog", false)])} />);
  expect(screen.getByText("May require access to export-controlled information")).toBeTruthy();
  expect(screen.getByText("(preferred)")).toBeTruthy();
  expect(screen.getByText("Must be pursuing a PhD")).toBeTruthy(); // a real conflict
  // Shared words ("position", "control") are no proof, so no project is named.
  expect(screen.queryByText(/oscillator|matches/i)).toBeNull();
});

it("leaves the end of a long list to the posting", () => {
  render(<WhatItAsks fit={fit(Array.from({ length: 9 }, (_, i) => ask(`Skill ${i}`)))} />);
  expect(screen.getAllByRole("listitem").filter((row) => row.textContent?.startsWith("Skill"))).toHaveLength(8);
  expect(screen.getByText("The rest is in the posting.")).toBeTruthy();
});

it("shows the work as one line without the part that was cut off", () => {
  expect(workLine("- Design boards. - Test them. - Co")).toBe("Design boards. · Test them. …");
  expect(workLine("Build test-ready boards.")).toBe("Build test-ready boards.");
});

it("calls a saved link a reference, never a verified opening", () => {
  const statement = "A link you saved. Saving it doesn't confirm that the opening exists.";
  render(<WhatItAsks fit={fit([], { ...answers, verified: { ...answers.verified, reference_only: true, statement } })} />);
  expect(screen.getByText(statement)).toBeTruthy();
});
