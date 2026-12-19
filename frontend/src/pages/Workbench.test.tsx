import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { FullApplication, ReadinessIssue } from "../api";
import { ReferencePane, WorkbenchNav } from "./Workbench";

vi.mock("../PdfView", () => ({ default: ({ url }: { url: string }) => <div data-testid="pdf">{url}</div> }));
afterEach(() => cleanup());

let mounts = 0;
function Page({ issues }: { issues: ReadinessIssue[] }) {
  const { hash } = useLocation();
  return <><WorkbenchNav issues={issues} /><Counter /><p data-testid="hash">{hash}</p></>;
}
function Counter() {
  const [first] = [mounts === 0 ? ++mounts : mounts];
  return <p data-testid="mounts">{first}</p>;
}

it("links each section with its open count and scrolls without remounting the page", () => {
  const issue = (key: string): ReadinessIssue => ({ key, severity: "blocking", message: "", action: "", field: null, file: null });
  render(
    <MemoryRouter initialEntries={["/applications/app_1"]}>
      <Routes><Route path="/applications/:id" element={<Page issues={[issue("field:a"), issue("field:b"), issue("file:t")]} />} /></Routes>
    </MemoryRouter>,
  );
  expect(screen.getByRole("link", { name: /Answers/ }).textContent).toBe("Answers2");
  expect(screen.getByRole("link", { name: /Documents/ }).textContent).toBe("Documents1");
  fireEvent.click(screen.getByRole("link", { name: /Answers/ }));
  expect(screen.getByTestId("hash").textContent).toBe("#prepare");
  expect(screen.getByTestId("mounts").textContent).toBe("1");
});

it("shows the working résumé by default and keeps a manual tab choice", async () => {
  const application = {
    resume: { version_id: "ver_9", label: "Lab · Tailored", deleted: false },
    posting: { text: "Bench testing role.", kind: "full", copied_at: "2026-12-18" },
    files: [{ path: "applications/x/letter.pdf", source: "folder", request: null, kind: "pdf", bytes: 10 }],
  } as unknown as FullApplication;
  render(<MemoryRouter><ReferencePane application={application} /></MemoryRouter>);
  expect(await screen.findByText(/working version/)).toBeTruthy();
  expect(screen.getByTestId("pdf").textContent).toContain("ver_9");
  fireEvent.click(screen.getByRole("tab", { name: "Posting" }));
  expect(screen.getByText("Bench testing role.")).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Documents" }));
  expect(screen.getByText("letter.pdf")).toBeTruthy();
});
