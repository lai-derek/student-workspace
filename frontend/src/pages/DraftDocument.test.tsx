import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";
import DraftDocument, { resetUnsavedForTests } from "./DraftDocument";

vi.mock("../unsaved", () => ({ setUnsaved: vi.fn() })); // tested on its own

afterEach(() => { cleanup(); resetUnsavedForTests(); vi.unstubAllGlobals(); });

it("attaches a drafted cover letter to the form in one step", async () => {
  const draft = { title: "Cover letter", text: "Dear team,", source: null as string | null, origin: "ai" };
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "POST") calls.push(path);
    if (path.endsWith("/save")) return Response.json({ document: { ...draft, source: "applications/a/letter.md", origin: "student" }, files: [] });
    if (path.endsWith("/pdf")) return Response.json({ path: "applications/a/Cover letter.pdf" });
    return Response.json({ document: draft, files: [] });
  }));
  const onAttach = vi.fn();
  const onDraft = vi.fn();
  render(
    <MemoryRouter>
      <DraftDocument endpoint="/document" model="" onFilesChanged={vi.fn()} due onDraft={onDraft} onAttach={onAttach} />
    </MemoryRouter>,
  );
  await waitFor(() => expect(onDraft).toHaveBeenCalledWith(true));
  // A letter the form needs shows at once, without opening the section.
  expect(screen.getByText("Read it, then attach it").closest("details")!.open).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Attach to the form", hidden: true }));
  await waitFor(() => expect(onAttach).toHaveBeenCalledWith("applications/a/Cover letter.pdf"));
  expect(calls).toEqual(["/document/save", "/document/pdf"]);
  expect(screen.getByText("Attached to the form as Cover letter.pdf.")).toBeTruthy();
});

it("shows a letter the preparation drafts while the page is open, and keeps typed text", async () => {
  let document: object | null = null;
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ document, files: [] })));
  const page = (revision: string) => (
    <MemoryRouter><DraftDocument endpoint="/document" model="" revision={revision} onFilesChanged={vi.fn()} /></MemoryRouter>
  );
  const shown = render(page("running"));
  const text = screen.getByLabelText("Text") as HTMLTextAreaElement;
  document = { title: "Cover letter", text: "Dear team,", source: null, origin: "ai" };
  shown.rerender(page("done"));
  await waitFor(() => expect(text.value).toBe("Dear team,"));

  fireEvent.change(text, { target: { value: "My own words" } });
  document = { title: "Cover letter", text: "Another draft", source: null, origin: "ai" };
  shown.rerender(page("stale"));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
  await new Promise((done) => setTimeout(done, 20));
  expect(text.value).toBe("My own words");

  // Leaving the page before saving keeps it too.
  shown.unmount();
  render(page("stale"));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
  await new Promise((done) => setTimeout(done, 20));
  expect((screen.getByLabelText("Text") as HTMLTextAreaElement).value).toBe("My own words");
});
