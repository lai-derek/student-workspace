import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";
import DraftDocument from "./DraftDocument";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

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
      <DraftDocument endpoint="/document" model="" onFilesChanged={vi.fn()} onDraft={onDraft} onAttach={onAttach} />
    </MemoryRouter>,
  );
  await waitFor(() => expect(onDraft).toHaveBeenCalledWith(true));
  fireEvent.click(screen.getByRole("button", { name: "Attach to the form", hidden: true }));
  await waitFor(() => expect(onAttach).toHaveBeenCalledWith("applications/a/Cover letter.pdf"));
  expect(calls).toEqual(["/document/save", "/document/pdf"]);
  expect(screen.getByText("Attached to the form as Cover letter.pdf.")).toBeTruthy();
});
