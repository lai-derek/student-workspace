import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import ChangeView, { phrases, wordDiff } from "./ChangeView";

afterEach(cleanup);

/** True when `first` comes before `second` in document order. */
const before = (first: Node, second: Node) =>
  Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING);

it("shows the proposed text first, then the change log, with the original folded", () => {
  render(
    <ChangeView
      proposed="Built a rig that logs 40 readings a second."
      changes={<span>added “that logs 40 readings a second”</span>}
      why={<span>The posting asks for data logging.</span>}
      original="Built a rig."
    />,
  );
  const proposed = screen.getByText("Built a rig that logs 40 readings a second.");
  const why = screen.getByText("The posting asks for data logging.");
  const original = screen.getByText("Built a rig.");
  expect(before(proposed, why)).toBe(true);
  expect(before(why, original)).toBe(true);
  const fold = original.closest("details");
  expect(fold).toBeTruthy();
  expect(fold?.open).toBe(false);
  expect(screen.getByText("Original").tagName).toBe("SUMMARY");
  // Never side by side: the proposal is not inside the folded original.
  expect(proposed.closest("details")).toBeNull();
});

it("leaves out the change log when there is nothing to log", () => {
  render(<ChangeView proposed="Only the new text." />);
  expect(screen.queryByRole("group", { name: "Change log" })).toBeNull();
});

it("diffs two texts word by word and reads back as either text", () => {
  const parts = wordDiff("Built a bigger rig.", "Built a rig that logs data.");
  expect(parts.filter((p) => p.change !== "added").map((p) => p.text).join("")).toBe("Built a bigger rig.");
  expect(parts.filter((p) => p.change !== "removed").map((p) => p.text).join("")).toBe("Built a rig that logs data.");
  expect(parts.some((p) => p.change === "removed" && p.text.includes("bigger"))).toBe(true);
  expect(wordDiff("same", "same")).toEqual([{ change: "same", text: "same" }]);
  expect(wordDiff("", "new")).toEqual([{ change: "added", text: "new" }]);
});

it("shows a rewritten phrase as old then new, not alternating words", () => {
  const parts = phrases(wordDiff("Raised money at a tournament and ran the whole event for relief", "Raised money by hosting a golf tournament for the relief"));
  expect(parts.map((part) => part.change)).toEqual(["same", "removed", "added", "same"]);
  expect(parts[1].text.trim()).toBe("at a tournament and ran the whole event for");
  expect(parts[2].text.trim()).toBe("by hosting a golf tournament for the");
});

it("marks a small edit word by word", () => {
  const small = wordDiff("Built a bigger rig.", "Built a small rig.");
  expect(phrases(small)).toEqual(small);
});
