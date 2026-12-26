import { expect, it } from "vitest";
import { reasonsToFit, reliablePay, requirementLines, roleExcerpt, savedPosting, thingsToCheck, workSummary } from "./cardFormat";

it("keeps only what the role is from a list entry made of labelled fields", () => {
  expect(workSummary({
    description_excerpt: "Status: ✅ **[OPEN]** Organization: Example Org Program: Insight (Rolling Review) — Deadline: "
      + "March 21 Type: Trading insight days for women Location: London, UK Date Posted: Dec 12",
  })).toBe("Trading insight days for women");
  expect(workSummary({
    description_excerpt: "Status: ✅ **[OPEN]** Organization: Example Org Amount: $500 Eligibility: Sophomores Deadline: May 1",
  })).toBe("Sophomores");
  expect(workSummary({ description_excerpt: "Status: ✅ **[OPEN]** Organization: Example Org" })).toBeNull();
});

it("drops bold markers from a summary", () => {
  expect(workSummary({ description_excerpt: "**Build** robots" })).toBe("Build robots");
});

it("separates the items of a list run together on one line", () => {
  expect(workSummary({ description_excerpt: "- Build boards - Test low-power radios" })).toBe("Build boards · Test low-power radios");
  expect(workSummary({ description_excerpt: "Build boards - Test radios" })).toBe("Build boards - Test radios");
});

it("shows requirements once, without their heading above every item", () => {
  const requirements = "Who You Are\nStudying EE\nWho You Are\nCurious about radios";
  const excerpt = "Who You Are Studying EE Who You Are Curious...";
  expect(requirementLines(requirements)).toBe("Who You Are\nStudying EE\nCurious about radios");
  expect(roleExcerpt(excerpt, requirements)).toBeNull();
  expect(roleExcerpt("Build radios.", requirements)).toBe("Build radios.");
  expect(workSummary({ description_excerpt: excerpt, requirements_text: requirements })).toBe("Studying EE Curious about radios");
});

it("shows a list entry's requirements one field a line, without what the page already shows", () => {
  expect(requirementLines(
    "Status: ✅ **[OPEN]** Organization: Example Org Role: Internship — Learn operations. Eligibility: Sophomores — "
      + "Deadline: May 1 Location: Des Moines, Iowa Date Posted: Oct 14, 2026",
  )).toBe("Role: Internship — Learn operations.\nEligibility: Sophomores\nDeadline: May 1");
});

it("keeps both ends of a pay range that repeats its unit", () => {
  expect(reliablePay("ranges from $50/hr - $70/hr including base")).toBe("$50/hr - $70/hr");
  expect(reliablePay("$32-$38 per hour")).toBe("$32-$38 per hour");
});

it("shows a saved posting once, without the excerpt that repeats its start", () => {
  const text = "Who You Are\nStudying EE\nWho You Are\nCurious about radios\n\nWho You Are Studying EE Who You Are Curious...";
  expect(savedPosting(text)).toBe("Who You Are\nStudying EE\nCurious about radios");
  expect(savedPosting("Intro\n\nSomething else")).toBe("Intro\n\nSomething else");
});

it("says what to check in a few words, once each", () => {
  expect(thingsToCheck([
    "Clarify graduation restriction: Must graduate before Summer 2028.",
    "Clarify whether the degree requirement means enrollment, completion, or equivalent experience: Status: **[OPEN]** Organization: Example Eligibility: First-year students",
    "Confirm completed degrees against the source's degree requirement: BS",
    "Personal relevance is unclear from the captured title and requirements.",
    "Something new to ask.",
  ])).toEqual(["Graduation date: Must graduate before Summer 2028.", "Degree: First-year students", "Something new to ask."]);
  expect(reasonsToFit([
    { code: "opportunity-focus-match", message: "Standard focus." },
    { code: "interest-match", message: "Matches your interests.", evidence: "software, AI" },
    { code: "location-match", message: "Source lists a configured location.", evidence: "Example City" },
  ])).toEqual(["Matches software, AI", "In a place you chose"]);
});
