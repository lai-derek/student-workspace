import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { FullApplication } from "../api";
import { ReferencePane } from "./Workbench";

vi.mock("../PdfView", () => ({ default: ({ url }: { url: string }) => <div data-testid="pdf">{url}</div> }));
afterEach(() => cleanup());

it("shows the résumé, or the posting when chosen", async () => {
  const application = {
    resume: { version_id: "ver_9", label: "Lab · Tailored", deleted: false },
    posting: { text: "Bench testing role.", kind: "full", copied_at: "2026-12-18" },
    files: [{ path: "applications/x/letter.pdf", source: "folder", request: null, kind: "pdf", bytes: 10 }],
  } as unknown as FullApplication;
  render(<MemoryRouter><ReferencePane application={application} /></MemoryRouter>);
  expect(await screen.findByText("Lab · Tailored")).toBeTruthy();
  expect(screen.getByTestId("pdf").textContent).toContain("ver_9");
  fireEvent.click(screen.getByRole("tab", { name: "Posting" }));
  expect(screen.getByText("Bench testing role.")).toBeTruthy();
});
