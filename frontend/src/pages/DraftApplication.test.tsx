import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import DraftApplication from "./DraftApplication";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the destination, file hash and verbatim attestation, then confirms the saved edit", async () => {
  const url = "https://company.example/apply";
  const action = "https://hiring.example/receipt";
  const file = { path: "applications/example/resume.pdf", name: "resume.pdf", sha256: "a".repeat(64) };
  const attestation = "I certify the answers are accurate and include all required documents.";
  const field = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action,
  };
  const initialHash = "1".repeat(64);
  const savedHash = "2".repeat(64);
  const initial = {
    saved_url: url, hash: initialHash, confirmed: false, valid: true, selectable_files: [{ path: file.path }],
    package: {
      url, files: [file], warnings: [], answers: { project: "Built it.", attest: "Check" },
      resume: { path: file.path, name: "resume.pdf", marked: false },
      fields: [
        { ...field, id: "project", label: "Describe the project", max_length: 22, attestation: false },
        { ...field, id: "attest", kind: "checkbox", label: attestation, max_length: null, attestation: true },
      ],
    },
  };
  const saved = { ...initial, hash: savedHash };
  const fetch = vi.fn(async (path: string, _init: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/edit")) return Response.json(saved);
    if (path.endsWith("/confirm")) return Response.json({ ...saved, confirmed: true });
    if (path.endsWith("/browser/start")) return Response.json({ state: "ready", binding: savedHash });
    if (path.endsWith("/browser/submit")) return Response.json({ state: "submitted", message: "Receipt recorded." });
    return Response.json(initial);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<DraftApplication />} /></Routes>
    </MemoryRouter>,
  );

  const answer = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  const confirm = screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" });
  expect(screen.getByText(attestation)).toBeTruthy();
  expect(screen.getByText("Destination " + url)).toBeTruthy();
  expect(screen.getByText("Form action " + action)).toBeTruthy();
  expect(screen.getByText(file.sha256)).toBeTruthy();
  expect(screen.getByText("Résumé: resume.pdf")).toBeTruthy();
  expect(screen.getByText("Limit 22 characters")).toBeTruthy();
  expect(answer.maxLength).toBe(22);
  fireEvent.change(answer, { target: { value: "Built and tested it." } });
  expect(confirm.disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));
  await waitFor(() => expect(confirm.disabled).toBe(false));
  expect(JSON.parse(fetch.mock.calls.find(([path]) => path.endsWith("/edit"))![1].body as string)).toEqual({
    binding: initialHash, answers: { project: "Built and tested it." }, files: [file.path],
  });
  fireEvent.click(confirm);
  await screen.findByRole("button", { name: "Open copy sheet" });
  expect(JSON.parse(fetch.mock.calls.find(([path]) => path.endsWith("/confirm"))![1].body as string)).toEqual({
    binding: savedHash,
  });
  fireEvent.click(screen.getByRole("button", { name: "Open and fill form" }));
  const submit = await screen.findByRole("button", { name: "Submit confirmed package" });
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/browser/submit"))).toBe(false);
  fireEvent.click(submit);
  await screen.findByText("Receipt recorded.");
  expect(JSON.parse(fetch.mock.calls.find(([path]) => path.endsWith("/browser/submit"))![1].body as string)).toEqual({
    binding: savedHash,
  });
});

it("attaches the linked Studio résumé and saves the student's résumé mark", async () => {
  const url = "https://company.example/apply";
  const letter = "applications/example/letter.pdf";
  const frozen = "applications/example/Lab Version 1.pdf";
  const initial = {
    saved_url: url, hash: "1".repeat(64), confirmed: false, valid: true,
    selectable_files: [{ path: letter }],
    resume_versions: [{ version_id: "ver_1", label: "Lab · Version 1" }],
    package: { url, files: [], warnings: [], answers: {}, fields: [], resume: null },
  };
  const attached = { ...initial, selectable_files: [{ path: letter }, { path: frozen }], attached: frozen };
  const saved = {
    ...initial, hash: "2".repeat(64), selectable_files: attached.selectable_files,
    package: {
      ...initial.package,
      files: [{ path: frozen, name: "Lab Version 1.pdf", sha256: "b".repeat(64) }],
      resume: { path: frozen, name: "Lab Version 1.pdf", version_id: "ver_1", label: "Lab · Version 1", marked: true },
    },
  };
  const fetch = vi.fn(async (path: string, _init: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/resume-pdf")) return Response.json(attached);
    if (path.endsWith("/edit")) return Response.json(saved);
    return Response.json(initial);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<DraftApplication />} /></Routes>
    </MemoryRouter>,
  );

  expect(await screen.findByText("Résumé: none")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Attach PDF of Lab · Version 1" }));
  const mark = await screen.findByRole<HTMLSelectElement>("combobox", { name: /Résumé in this package/ });
  expect(JSON.parse(fetch.mock.calls.find(([path]) => path.endsWith("/resume-pdf"))![1].body as string)).toEqual({
    version_id: "ver_1",
  });
  expect(screen.getByRole<HTMLInputElement>("checkbox", { name: frozen }).checked).toBe(true);
  fireEvent.change(mark, { target: { value: frozen } });
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));
  await screen.findByText("Résumé: Lab Version 1.pdf (Studio version Lab · Version 1)");
  expect(JSON.parse(fetch.mock.calls.find(([path]) => path.endsWith("/edit"))![1].body as string)).toEqual({
    binding: "1".repeat(64), answers: {}, files: [frozen], resume: frozen,
  });
});

it("opens the form for the student to sign in, then scans that page", async () => {
  const url = "https://portal.example/apply";
  const field = {
    kind: "select-one", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const empty = { saved_url: url, hash: null, confirmed: false, package: null, selectable_files: [] };
  const scanned = {
    ...empty, hash: "3".repeat(64), valid: true,
    package: {
      url, files: [], warnings: [], answers: {},
      fields: [
        { ...field, id: "shirt", label: "T-shirt size", step: 3, student_only: true },
        { ...field, id: "rules", kind: "checkbox", label: "I agree to the Code of Conduct", step: 3,
          attestation: true, agreement: true },
        { ...field, id: "essay", kind: "textarea", label: "Why this event?", step: 1, max_words: 200 },
      ],
    },
  };
  const fetch = vi.fn(async (path: string, _init: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/browser/open")) return Response.json({ state: "sign_in", message: "Sign in yourself." });
    if (path.endsWith("/scan")) return Response.json(scanned);
    return Response.json(empty);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<DraftApplication />} /></Routes>
    </MemoryRouter>,
  );

  fireEvent.click(await screen.findByRole("button", { name: "Open to sign in" }));
  fireEvent.click(await screen.findByRole("button", { name: "Scan the open form" }));
  await screen.findByText("You answer this");
  expect(JSON.parse(fetch.mock.calls.find(([path]) => path.endsWith("/scan"))![1].body as string)).toEqual({
    url, browser: true,
  });
  expect(screen.getAllByText("Page 3")).toHaveLength(2);
  expect(screen.getByText("Limit 200 words")).toBeTruthy();
  expect(screen.getByText(/Check this yourself in the application browser/)).toBeTruthy();
});
