import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import AppliedChanges, { type AppliedChange } from "./AppliedChanges";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const change = (n: number, extra: Partial<AppliedChange> = {}): AppliedChange => ({
  id: `chg_${n}`, bullet_id: `b${n}`, before: `Old ${n}`, after: `New ${n}`, status: "applied", flags: [], ...extra,
});

it("views changes, undoes one and reports an edit kept since and a stale PDF", async () => {
  const bodies: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options?: RequestInit) => {
    bodies.push(JSON.parse(String(options?.body)));
    return Response.json({ undone: ["chg_1"], skipped: ["chg_2"], pdf: { status: "stale", message: "Rebuild it before confirming." } });
  }));
  const changed = vi.fn();
  render(<MemoryRouter><AppliedChanges endpoint="/api/x/tailoring" version="ver_2" onChanged={changed}
    changes={[change(1), change(2, { flags: ["Is the 40 Hz figure supported?"] })]} /></MemoryRouter>);
  expect(screen.getByRole("link", { name: "Open working résumé" }).getAttribute("href")).toBe("/resumes/ver_2");
  expect(screen.getByText("1 to check")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "View changes" }));
  expect(screen.getByText("Is the 40 Hz figure supported?")).toBeTruthy();
  // The new wording comes first; the original follows, folded.
  const proposed = screen.getByText("New 1", { selector: ".change-proposed-text" });
  const original = screen.getByText("Old 1", { selector: ".change-original-text" });
  expect(proposed.compareDocumentPosition(original) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(original.closest("details")?.open).toBe(false);
  fireEvent.click(screen.getAllByRole("button", { name: "Undo" })[0]);
  expect(await screen.findByText(/Undid 1 change\(s\)\. 1 kept because you edited them since\./)).toBeTruthy();
  expect(screen.getByText("Rebuild it before confirming.")).toBeTruthy();
  expect(bodies).toEqual([{ changes: ["chg_1"] }]);
  expect(changed).toHaveBeenCalled();
});
