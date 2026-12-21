import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useParams } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import type { PreparationJob, PreparationStep } from "../api";
import { resetDraftStore } from "../draftStore";
import { CopyDebugContextButton } from "./ApplicationParts";
import { resetModelChoiceForTests } from "../modelChoice";
import DraftApplication from "./DraftApplication";

// The drafting part sits on the application page; these tests mount it alone on a route.
function Draft({ job = null, scanRequest = 0 }: { job?: PreparationJob | null; scanRequest?: number }) {
  const { applicationId = "" } = useParams();
  return <DraftApplication applicationId={applicationId} job={job} scanRequest={scanRequest} />;
}

vi.mock("../PdfView", () => ({
  default: ({ url }: { url: string }) => <div data-testid="pdf-view">{url}</div>,
}));

afterEach(() => {
  cleanup();
  resetDraftStore();
  resetModelChoiceForTests();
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
    if (path.endsWith("/browser/start")) {
      return Response.json({ state: "ready", binding: savedHash, step: { current: 2, count: 3 } });
    }
    if (path.endsWith("/browser/submit")) return Response.json({ state: "submitted", message: "Receipt recorded." });
    return Response.json(initial);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<Draft />} /></Routes>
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
  expect(screen.getByText("Step 2 of 3")).toBeTruthy();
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
      <Routes><Route path="/applications/:applicationId/prepare" element={<Draft />} /></Routes>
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

it("replaces a stale Studio PDF in its saved upload and prompts for review again", async () => {
  const url = "https://company.example/apply";
  const oldPdf = "applications/example/resume.pdf";
  const newPdf = "applications/example/resume-2.pdf";
  const letter = "applications/example/letter.pdf";
  const resume = { path: oldPdf, name: "resume.pdf", version_id: "ver_working", marked: true };
  const file = (path: string) => ({ path, name: path.split("/").pop(), sha256: "a".repeat(64) });
  const field = { kind: "file", required: true, options: [], action: url };
  const initial = {
    saved_url: url, hash: "1".repeat(64), confirmed: true, valid: true, resume_stale: true,
    selectable_files: [{ path: oldPdf }, { path: letter }],
    package: {
      url, warnings: [], answers: {}, resume, files: [file(oldPdf), file(letter)],
      uploads: { resume_upload: [oldPdf], letter_upload: [letter] },
      fields: [
        { ...field, id: "resume_upload", label: "Résumé upload" },
        { ...field, id: "letter_upload", label: "Cover letter upload" },
      ],
    },
  };
  const saved = {
    ...initial, hash: "2".repeat(64), confirmed: false, resume_stale: false,
    selectable_files: [...initial.selectable_files, { path: newPdf }],
    package: {
      ...initial.package, resume: { ...resume, path: newPdf, name: "resume-2.pdf" },
      files: [file(newPdf), file(letter)],
      uploads: { resume_upload: [newPdf], letter_upload: [letter] },
    },
  };
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/resume-pdf")) return Response.json({ ...initial, attached: newPdf });
    if (path.endsWith("/edit")) return Response.json(saved);
    if (init.method === "POST") throw new Error("Unexpected write: " + path);
    return Response.json(initial);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const replace = await screen.findByRole("button", { name: "Attach current PDF" });
  expect(fetch.mock.calls.filter(([, init]) => init.method === "POST")).toHaveLength(0);
  fireEvent.click(replace);
  await screen.findByText(saved.hash);
  expect(fetch.mock.calls.filter(([, init]) => init.method === "POST").map(([path, init]) => [
    path.split("/").pop(), JSON.parse(String(init.body)),
  ])).toEqual([
    ["resume-pdf", { version_id: "ver_working", replace_path: oldPdf }],
    ["edit", {
      binding: initial.hash, answers: {}, files: [newPdf, letter],
      uploads: { resume_upload: [newPdf], letter_upload: [letter] }, resume: newPdf,
    }],
  ]);
  expect(screen.getByText("Résumé: resume-2.pdf")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Attach current PDF" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Open copy sheet" })).toBeNull();
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" }).disabled).toBe(false);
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
      <Routes><Route path="/applications/:applicationId/prepare" element={<Draft />} /></Routes>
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

it("builds and saves a tailored résumé, offers the new version for manual PDF attachment, and preserves unsaved form state", async () => {
  const url = "https://company.example/apply";
  const letter = "applications/example/letter.pdf";
  const oldResume = "applications/example/old-resume.pdf";
  const frozen = "applications/example/Application Version 2.pdf";
  const field = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  let resumeVersions = [{ version_id: "ver_1", label: "General · Pinned" }];
  const baseView = {
    saved_url: url, hash: "1".repeat(64), confirmed: false, valid: true,
    selectable_files: [{ path: letter }, { path: oldResume }],
    package: {
      url, warnings: [], answers: { project: "Initial draft." },
      files: [{ path: letter, name: "letter.pdf", sha256: "a".repeat(64) }],
      uploads: { resume_file: [letter] },
      resume: { path: letter, name: "letter.pdf", marked: true },
      fields: [
        { ...field, id: "project", label: "Describe the project" },
        { ...field, id: "resume_file", kind: "file", label: "Upload résumé" },
      ],
    },
  };
  const tailoringInitial = {
    starting_points: [{ id: "ver_1", label: "General · Pinned" }],
    binding: null,
    proposal: null,
  };
  const tailoringProposed = {
    starting_points: tailoringInitial.starting_points,
    binding: "bind_tailored",
    proposal: {
      starting_point: "ver_1",
      preview: true,
      reader_rounds: 1,
      stop: "Readers raised no consequential findings",
      plan: { questions: [], highlights: ["Highlighted systems lab project."] },
      checks: { errors: [], warnings: [], pages: 1, coverage: { covered: 6, missing: 0 } },
      findings: [],
    },
  };
  const tailoringSaved = {
    ...tailoringProposed,
    proposal: {
      ...tailoringProposed.proposal,
      saved: {
        version: "ver_2",
        wording_reviews: ["/review/wording?request=requests/req_1&version=ver_2"],
      },
    },
  };

  let tailoringState: Record<string, unknown> = tailoringInitial;
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: true, api_key: false });
    if (path.endsWith("/ai/models/chatgpt")) return Response.json({ models: ["gpt-6.2-sol"] });
    if (path.endsWith("/ai/model-choice")) return Response.json({ connection: "chatgpt", models: {}, revision: 0, updated_at: null, effective: { source: "chatgpt", model: "gpt-6.2-sol", origin: "suggested" }, problem: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (init?.method === "POST" && path.endsWith("/tailoring")) {
      tailoringState = tailoringProposed;
      return Response.json(tailoringState);
    }
    if (init?.method === "POST" && path.endsWith("/tailoring/save")) {
      resumeVersions = [
        { version_id: "ver_1", label: "General · Pinned" },
        { version_id: "ver_2", label: "Application · Version 2" },
      ];
      tailoringState = tailoringSaved;
      return Response.json({ version: "ver_2", wording_reviews: tailoringSaved.proposal.saved.wording_reviews });
    }
    if (path.endsWith("/tailoring")) return Response.json(tailoringState);
    if (init?.method === "POST" && path.endsWith("/resume-pdf")) {
      return Response.json({
        ...baseView,
        resume_versions: resumeVersions,
        selectable_files: [{ path: letter }, { path: oldResume }, { path: frozen }],
        attached: frozen,
      });
    }
    return Response.json({ ...baseView, resume_versions: resumeVersions });
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const answer = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  const oldResumeBox = screen.getByRole<HTMLInputElement>("checkbox", { name: oldResume });
  const markSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: /Résumé in this package/ });
  const confirm = screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" });

  fireEvent.change(answer, { target: { value: "Unsaved edited answer." } });
  fireEvent.click(oldResumeBox);
  const oldUploadSelect = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Upload field for " + oldResume });
  fireEvent.change(oldUploadSelect, { target: { value: "resume_file" } });
  fireEvent.change(markSelect, { target: { value: oldResume } });
  expect(confirm.disabled).toBe(true);

  await waitFor(() => expect(
    screen.getByRole<HTMLButtonElement>("button", { name: "Build résumé proposal" }).disabled,
  ).toBe(false));
  const documentGetsBefore = fetch.mock.calls.filter(([path]) => path.endsWith("/document")).length;
  const aiCallsBefore = fetch.mock.calls.filter(([path]) => path.includes("/ai/")).length;

  fireEvent.change(screen.getByRole("combobox", { name: "Pinned starting point" }), { target: { value: "ver_1" } });
  fireEvent.click(screen.getByRole("button", { name: "Build résumé proposal" }));

  const saveVersion = await screen.findByRole("button", { name: "Save structure as a new version" });
  expect(screen.getByText("Highlighted systems lab project.")).toBeTruthy();
  fireEvent.click(saveVersion);

  const attachNew = await screen.findByRole("button", { name: "Attach PDF of Application · Version 2" });
  expect(attachNew).toBeTruthy();
  expect(screen.queryByRole("checkbox", { name: frozen })).toBeNull();
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/resume-pdf"))).toBe(false);
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/edit"))).toBe(false);
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/confirm"))).toBe(false);
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/browser/submit"))).toBe(false);
  expect(fetch.mock.calls.filter(([path]) => path.endsWith("/document")).length).toBe(documentGetsBefore);
  expect(fetch.mock.calls.filter(([path]) => path.includes("/ai/")).length).toBe(aiCallsBefore);

  expect(answer.value).toBe("Unsaved edited answer.");
  expect(screen.getByRole<HTMLInputElement>("checkbox", { name: letter }).checked).toBe(true);
  expect(oldResumeBox.checked).toBe(true);
  expect(oldUploadSelect.value).toBe("resume_file");
  expect(markSelect.value).toBe(oldResume);
  expect(confirm.disabled).toBe(true);

  fireEvent.click(attachNew);
  const frozenBox = await screen.findByRole<HTMLInputElement>("checkbox", { name: frozen });
  expect(frozenBox.checked).toBe(true);
  expect(JSON.parse(fetch.mock.calls.find(([path]) => path.endsWith("/resume-pdf"))![1]!.body as string)).toEqual({
    version_id: "ver_2",
  });
  expect(answer.value).toBe("Unsaved edited answer.");
  expect(screen.getByRole<HTMLInputElement>("checkbox", { name: letter }).checked).toBe(true);
  expect(oldResumeBox.checked).toBe(true);
  expect(oldUploadSelect.value).toBe("resume_file");
  expect(markSelect.value).toBe(oldResume);
  expect(confirm.disabled).toBe(true);
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/confirm"))).toBe(false);
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/browser/submit"))).toBe(false);
});

it("preserves unsaved form state when tailoring save, version refresh, or PDF attachment fails", async () => {
  const url = "https://company.example/apply";
  const letter = "applications/example/letter.pdf";
  const notes = "applications/example/notes.pdf";
  const field = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const baseView = {
    saved_url: url, hash: "1".repeat(64), confirmed: false, valid: true,
    selectable_files: [{ path: letter }, { path: notes }],
    resume_versions: [{ version_id: "ver_1", label: "General · Pinned" }],
    package: {
      url, warnings: [], answers: { project: "Initial draft." },
      files: [{ path: letter, name: "letter.pdf", sha256: "a".repeat(64) }],
      resume: { path: letter, name: "letter.pdf", marked: true },
      fields: [{ ...field, id: "project", label: "Describe the project" }],
    },
  };
  const proposed = {
    starting_points: [{ id: "ver_1", label: "General · Pinned" }],
    binding: "bind_fail_test",
    proposal: {
      starting_point: "ver_1",
      preview: true,
      reader_rounds: 1,
      stop: "Readers raised no consequential findings",
      plan: { questions: [] },
      checks: { errors: [], warnings: [], pages: 1, coverage: { covered: 4, missing: 0 } },
      findings: [],
    },
  };

  let saveAttempt = 0;
  let draftGetCount = 0;
  let tailoringState: Record<string, unknown> = proposed;
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (init?.method === "POST" && path.endsWith("/tailoring/save")) {
      saveAttempt += 1;
      if (saveAttempt === 1) {
        return Response.json({ detail: "Proposal expired." }, { status: 400 });
      }
      tailoringState = {
        ...proposed,
        proposal: { ...proposed.proposal, saved: { version: "ver_2", wording_reviews: [] } },
      };
      return Response.json({ version: "ver_2", wording_reviews: [] });
    }
    if (path.endsWith("/tailoring")) return Response.json(tailoringState);
    if (init?.method === "POST" && path.endsWith("/resume-pdf")) {
      return Response.json({ detail: "PDF export failed." }, { status: 500 });
    }
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    draftGetCount += 1;
    if (draftGetCount >= 2) {
      return Response.json({ detail: "Version refresh failed." }, { status: 500 });
    }
    return Response.json(baseView);
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const answer = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  const notesBox = screen.getByRole<HTMLInputElement>("checkbox", { name: notes });
  const markSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: /Résumé in this package/ });
  const confirm = screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" });

  fireEvent.change(answer, { target: { value: "Unsaved answer before failures." } });
  fireEvent.click(notesBox);
  fireEvent.change(markSelect, { target: { value: notes } });

  const saveVersion = await screen.findByRole("button", { name: "Save structure as a new version" });
  fireEvent.click(saveVersion);
  expect((await screen.findByText("Proposal expired.")).textContent).toBe("Proposal expired.");
  expect(draftGetCount).toBe(1);
  expect(answer.value).toBe("Unsaved answer before failures.");
  expect(notesBox.checked).toBe(true);
  expect(markSelect.value).toBe(notes);
  expect(confirm.disabled).toBe(true);

  fireEvent.click(saveVersion);
  expect((await screen.findByText("Version refresh failed.")).textContent).toBe("Version refresh failed.");
  expect((await screen.findByRole("link", { name: "Open the new version" })).getAttribute("href")).toBe("/resumes/ver_2");
  expect(answer.value).toBe("Unsaved answer before failures.");
  expect(notesBox.checked).toBe(true);
  expect(markSelect.value).toBe(notes);
  expect(confirm.disabled).toBe(true);

  fireEvent.click(screen.getByRole("button", { name: "Attach PDF of General · Pinned" }));
  expect((await screen.findByText("PDF export failed.")).textContent).toBe("PDF export failed.");
  expect(answer.value).toBe("Unsaved answer before failures.");
  expect(notesBox.checked).toBe(true);
  expect(markSelect.value).toBe(notes);
  expect(confirm.disabled).toBe(true);
});

it("shows explicit failure feedback and manual fallback when clipboard copy fails", async () => {
  const fetch = vi.fn(async (path: string) => {
    if (path.endsWith("/diagnostics/report")) {
      return Response.json({
        application_id: "app_0123456789abcdef",
        enabled: true,
        event_count: 2,
        markdown: "# Application Debug Context\n\nManual fallback text.",
      });
    }
    return Response.json({});
  });
  vi.stubGlobal("fetch", fetch);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: vi.fn().mockRejectedValue(new Error("Clipboard blocked")) },
  });
  Object.defineProperty(document, "execCommand", { configurable: true, value: vi.fn().mockReturnValue(false) });

  render(<CopyDebugContextButton applicationId="app_0123456789abcdef" />);

  fireEvent.click(await screen.findByRole("button", { name: "Copy debug context" }));
  expect(await screen.findByText(/Could not copy debug context to the clipboard automatically/)).toBeTruthy();
  const box = (await screen.findByRole("textbox", { name: "Debug context Markdown" })) as HTMLTextAreaElement;
  expect(box.readOnly).toBe(true);
  expect(box.value).toContain("Manual fallback text.");
});

it("acknowledges only exact submitted values when a second edit and file choice happen while Save package is outstanding", async () => {
  const url = "https://company.example/apply";
  const letter = "applications/example/letter.pdf";
  const notes = "applications/example/notes.pdf";
  const field = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const initialHash = "1".repeat(64);
  const savedHash = "2".repeat(64);
  const letterFile = { path: letter, name: "letter.pdf", sha256: "a".repeat(64) };
  const initial = {
    saved_url: url, hash: initialHash, confirmed: false, valid: true,
    selectable_files: [{ path: letter }, { path: notes }],
    package: {
      url, files: [letterFile], warnings: [], answers: { project: "Initial" },
      resume: { path: letter, name: "letter.pdf", marked: true },
      fields: [{ ...field, id: "project", label: "Describe the project" }],
    },
  };
  let resolveEdit!: (value: Response) => void;
  const fetch = vi.fn((path: string) => {
    if (path.endsWith("/ai/settings")) return Promise.resolve(Response.json({ chatgpt: false, api_key: false }));
    if (path.endsWith("/tailoring")) return Promise.resolve(Response.json({ starting_points: [], proposal: null }));
    if (path.endsWith("/document")) return Promise.resolve(Response.json({ document: null, files: [] }));
    if (path.endsWith("/edit")) {
      return new Promise<Response>((resolve) => {
        resolveEdit = resolve;
      });
    }
    return Promise.resolve(Response.json(initial));
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const answer = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  fireEvent.change(answer, { target: { value: "First edit" } });
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));

  // While Save package is outstanding, type a second edit and change file choices.
  fireEvent.change(answer, { target: { value: "Second edit" } });
  const notesBox = screen.getByRole<HTMLInputElement>("checkbox", { name: notes });
  fireEvent.click(notesBox);
  const markSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: /Résumé in this package/ });
  fireEvent.change(markSelect, { target: { value: notes } });

  await act(async () => {
    resolveEdit(
      Response.json({
        ...initial,
        hash: savedHash,
        package: { ...initial.package, answers: { project: "First edit" } },
      }),
    );
  });

  await waitFor(() => expect(screen.getByText(savedHash)).toBeTruthy());
  expect(answer.value).toBe("Second edit");
  expect(notesBox.checked).toBe(true);
  expect(markSelect.value).toBe(notes);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" }).disabled).toBe(true);
});

it("preserves allowed drafts scoped by application across remounts without persisting attestation/private fields, and protects against older replies", async () => {
  const url = "https://company.example/apply";
  const letter = "applications/app_1/letter.pdf";
  const notes = "applications/app_1/notes.pdf";
  const baseField = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, action: url, max_length: null,
  };
  const viewFor = (id: string, hash: string, projectAnswer = "Initial") => ({
    saved_url: url,
    hash,
    confirmed: false,
    valid: true,
    selectable_files: id === "app_1" ? [{ path: letter }, { path: notes }] : [],
    package: {
      url,
      files: id === "app_1" ? [{ path: letter, name: "letter.pdf", sha256: "a".repeat(64) }] : [],
      warnings: [],
      answers: { project: projectAnswer, attest: "", ssn: "" },
      resume: id === "app_1" ? { path: letter, name: "letter.pdf", marked: true } : null,
      fields: [
        { ...baseField, id: "project", label: "Describe the project", attestation: false, private: null },
        { ...baseField, id: "attest", kind: "checkbox", label: "I certify", attestation: true, private: null },
        { ...baseField, id: "ssn", label: "Tax ID", attestation: false, private: "tax_id" },
      ],
    },
  });

  let resolveApp1Edit!: (value: Response) => void;
  const fetch = vi.fn((path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Promise.resolve(Response.json({ chatgpt: false, api_key: false }));
    if (path.endsWith("/tailoring")) return Promise.resolve(Response.json({ starting_points: [], proposal: null }));
    if (path.endsWith("/document")) return Promise.resolve(Response.json({ document: null, files: [] }));
    if (path.includes("/app_1/drafting/edit") && init?.method === "POST") {
      return new Promise<Response>((resolve) => {
        resolveApp1Edit = resolve;
      });
    }
    if (path.includes("/app_2/drafting")) return Promise.resolve(Response.json(viewFor("app_2", "9".repeat(64), "")));
    return Promise.resolve(Response.json(viewFor("app_1", "1".repeat(64))));
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/app_1/drafting"]}>
      <nav>
        <Link to="/applications/app_2/drafting">Go to app 2</Link>
        <Link to="/applications/app_1/drafting">Go to app 1</Link>
      </nav>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const projectBox = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  const attestSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: /I certify/ });
  const privateSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: /Tax ID/ });
  const notesCheckbox = screen.getByRole<HTMLInputElement>("checkbox", { name: notes });

  fireEvent.change(projectBox, { target: { value: "Saved draft" } });
  fireEvent.change(attestSelect, { target: { value: "Check" } });
  fireEvent.change(privateSelect, { target: { value: "{{tax_id}}" } });
  fireEvent.click(notesCheckbox);
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));

  // Leave app_1 while Save package is outstanding.
  fireEvent.click(screen.getByRole("link", { name: "Go to app 2" }));
  const app2Project = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  expect(app2Project.value).toBe("");

  // Return to app_1 before the earlier Save package resolves.
  fireEvent.click(screen.getByRole("link", { name: "Go to app 1" }));
  const returnedProject = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  expect(returnedProject.value).toBe("Saved draft");
  expect(screen.getByRole<HTMLInputElement>("checkbox", { name: notes }).checked).toBe(true);
  // Attestation and private inputs must not be persisted across route changes.
  expect(screen.getByRole<HTMLSelectElement>("combobox", { name: /I certify/ }).value).toBe("");
  expect(screen.getByRole<HTMLSelectElement>("combobox", { name: /Tax ID/ }).value).toBe("");

  // Type a newer edit after remount, then resolve the older Save package reply.
  fireEvent.change(returnedProject, { target: { value: "Newer draft after remount" } });
  await act(async () => {
    resolveApp1Edit(Response.json(viewFor("app_1", "2".repeat(64), "Saved draft")));
  });

  expect(returnedProject.value).toBe("Newer draft after remount");
  expect(screen.getByRole<HTMLInputElement>("checkbox", { name: notes }).checked).toBe(true);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" }).disabled).toBe(true);
});

it("surfaces rejected stale saves with a visible retry path that refreshes the binding and preserves text", async () => {
  const url = "https://company.example/apply";
  const field = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const makeView = (hash: string, answer = "Initial") => ({
    saved_url: url,
    hash,
    confirmed: false,
    valid: true,
    selectable_files: [],
    package: {
      url, files: hash === "1".repeat(64) ? [] : [{ path: "saved-elsewhere.pdf", name: "Résumé", sha256: "abc" }],
      warnings: [], answers: { project: answer }, resume: null,
      fields: [{ ...field, id: "project", label: "Describe the project" }],
    },
  });

  let getCount = 0;
  let editCount = 0;
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/edit") && init?.method === "POST") {
      editCount += 1;
      if (editCount === 1) {
        return Response.json({ detail: "Package binding is stale." }, { status: 409 });
      }
      return Response.json(makeView("4".repeat(64), "Draft to retry"));
    }
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    getCount += 1;
    return Response.json(makeView(getCount === 1 ? "1".repeat(64) : "3".repeat(64)));
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const answer = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  fireEvent.change(answer, { target: { value: "Draft to retry" } });
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));

  expect(await screen.findByText("Package binding is stale.")).toBeTruthy();
  expect(answer.value).toBe("Draft to retry");
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" }).disabled).toBe(true);

  const retryButton = screen.getByRole("button", { name: "Retry save" });
  fireEvent.click(retryButton);

  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" }).disabled).toBe(false));
  const editCalls = fetch.mock.calls.filter(([path]) => path.endsWith("/edit"));
  expect(JSON.parse(editCalls[1][1]!.body as string)).toEqual({
    binding: "3".repeat(64),
    answers: { project: "Draft to retry" },
    files: ["saved-elsewhere.pdf"],
  });
  expect(screen.queryByText("Package binding is stale.")).toBeNull();
});

it("presents saved recovery for intentional copy or reuse without automatically inserting into changed questions", async () => {
  const url = "https://company.example/apply";
  const field = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });

  const view = {
    saved_url: url,
    hash: "1".repeat(64),
    confirmed: false,
    valid: true,
    selectable_files: [],
    recovery: [
      {
        field_id: "q_old",
        identity: "id_why",
        label: "Why this role?",
        kind: "textarea",
        value: "Earlier motivation paragraph.",
        reason: "question_changed",
        target_field_id: "q_why",
        scanned_at: "2026-12-15T10:00:00Z",
      },
      {
        field_id: "q_gone",
        identity: "id_gone",
        label: "Removed question",
        kind: "text",
        value: "Removed answer text.",
        reason: "removed",
        target_field_id: null,
        scanned_at: "2026-12-15T10:00:00Z",
      },
    ],
    package: {
      url, files: [], warnings: [], answers: { q_why: "" }, resume: null,
      fields: [{ ...field, id: "q_why", identity: "id_why", kind: "textarea", label: "Why this team?" }],
    },
  };

  const fetch = vi.fn(async (path: string) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    return Response.json(view);
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const whyBox = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Why this team\?/ });
  expect(screen.getByRole("heading", { name: "Saved recovery" })).toBeTruthy();
  expect(screen.getByText("Earlier motivation paragraph.")).toBeTruthy();
  expect(screen.getByText("Removed answer text.")).toBeTruthy();
  // Never automatically inserted into the changed question.
  expect(whyBox.value).toBe("");

  const copyButtons = screen.getAllByRole("button", { name: "Copy" });
  expect(copyButtons).toHaveLength(2);
  fireEvent.click(copyButtons[1]);
  expect(writeText).toHaveBeenCalledWith("Removed answer text.");
  expect(screen.queryByRole("button", { name: /Use in Removed/ })).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Use in Why this team?" }));
  expect(whyBox.value).toBe("Earlier motivation paragraph.");
});

it("remaps unsaved edits by stable identity and keeps removed answers available to copy", async () => {
  const url = "https://company.example/apply";
  const baseField = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  let app1ScanCount = 0;
  const fetch = vi.fn(async (path: string) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.includes("/app_2/drafting")) {
      return Response.json({
        saved_url: url, hash: "9".repeat(64), confirmed: false, valid: true, selectable_files: [],
        package: { url, files: [], warnings: [], answers: {}, resume: null, fields: [] },
      });
    }
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    app1ScanCount += 1;
    if (app1ScanCount === 1) {
      return Response.json({
        saved_url: url, hash: "1".repeat(64), confirmed: false, valid: true, selectable_files: [],
        package: {
          url, files: [], warnings: [], answers: { q1: "Initial", q2: "Old extra" }, resume: null,
          fields: [
            { ...baseField, id: "q1", identity: "id_project", label: "Describe the project" },
            { ...baseField, id: "q2", identity: "id_extra", label: "Extra question" },
          ],
        },
      });
    }
    // Rescan inserted a new field at q1, shifted id_project to q2, and removed id_extra.
    return Response.json({
      saved_url: url, hash: "2".repeat(64), confirmed: false, valid: true, selectable_files: [],
      package: {
        url, files: [], warnings: [], answers: { q1: "", q2: "Initial" }, resume: null,
        fields: [
          { ...baseField, id: "q1", identity: "id_inserted", label: "New inserted question" },
          { ...baseField, id: "q2", identity: "id_project", label: "Describe the project" },
        ],
      },
    });
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/app_1/drafting"]}>
      <nav>
        <Link to="/applications/app_2/drafting">Go to app 2</Link>
        <Link to="/applications/app_1/drafting">Go to app 1</Link>
      </nav>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const projectBox = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  const extraBox = screen.getByRole<HTMLTextAreaElement>("textbox", { name: /Extra question/ });
  fireEvent.change(projectBox, { target: { value: "My shifted edit" } });
  fireEvent.change(extraBox, { target: { value: "Should not move to inserted" } });

  fireEvent.click(screen.getByRole("link", { name: "Go to app 2" }));
  await screen.findByRole("button", { name: "Save package" });

  fireEvent.click(screen.getByRole("link", { name: "Go to app 1" }));
  const insertedBox = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /New inserted question/ });
  const shiftedProjectBox = screen.getByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  expect(insertedBox.value).toBe("");
  expect(shiftedProjectBox.value).toBe("My shifted edit");
  expect(screen.getByRole("heading", { name: "Unsaved answers from an earlier form" })).toBeTruthy();
  expect(screen.getByText("Should not move to inserted")).toBeTruthy();
});

it("aborts a delayed stale-save refresh before writing when navigating to a different application", async () => {
  const url = "https://company.example/apply";
  const baseField = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const view1 = {
    saved_url: url, hash: "1".repeat(64), confirmed: false, valid: true, selectable_files: [],
    package: {
      url, files: [], warnings: [], answers: { project: "Initial 1" }, resume: null,
      fields: [{ ...baseField, id: "project", identity: "id_p1", label: "App 1 project" }],
    },
  };
  const view2 = {
    saved_url: url, hash: "2".repeat(64), confirmed: false, valid: true, selectable_files: [],
    package: {
      url, files: [], warnings: [], answers: { project: "Initial 2" }, resume: null,
      fields: [{ ...baseField, id: "project", identity: "id_p2", label: "App 2 project" }],
    },
  };

  let app1GetCount = 0;
  let resolveDelayedApp1Get!: (value: Response) => void;
  const fetch = vi.fn((path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Promise.resolve(Response.json({ chatgpt: false, api_key: false }));
    if (path.endsWith("/tailoring")) return Promise.resolve(Response.json({ starting_points: [], proposal: null }));
    if (path.endsWith("/document")) return Promise.resolve(Response.json({ document: null, files: [] }));
    if (path.includes("/app_1/drafting/edit") && init?.method === "POST") {
      return Promise.resolve(Response.json({ detail: "Package binding is stale." }, { status: 409 }));
    }
    if (path.includes("/app_2/drafting")) return Promise.resolve(Response.json(view2));
    if (path.includes("/app_1/drafting")) {
      app1GetCount += 1;
      if (app1GetCount === 1) return Promise.resolve(Response.json(view1));
      return new Promise<Response>((resolve) => {
        resolveDelayedApp1Get = resolve;
      });
    }
    return Promise.resolve(Response.json(view1));
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/app_1/drafting"]}>
      <nav>
        <Link to="/applications/app_2/drafting">Go to app 2</Link>
      </nav>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const box1 = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /App 1 project/ });
  fireEvent.change(box1, { target: { value: "App 1 dirty" } });
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));
  fireEvent.click(await screen.findByRole("button", { name: "Retry save" }));

  // Navigate to app_2 while app_1's retry GET is still pending, and type into app_2.
  fireEvent.click(screen.getByRole("link", { name: "Go to app 2" }));
  const box2 = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /App 2 project/ });
  fireEvent.change(box2, { target: { value: "App 2 secret text" } });

  await act(async () => {
    resolveDelayedApp1Get(Response.json({ ...view1, hash: "3".repeat(64) }));
  });

  // Must not have posted a second /edit to app_1 with app_2's live refs or after leaving app_1.
  const app1Edits = fetch.mock.calls.filter(([path]) => path.includes("/app_1/drafting/edit"));
  expect(app1Edits).toHaveLength(1);
  expect(box2.value).toBe("App 2 secret text");
});

it("presents an explicit conflict choice instead of blindly retrying when another window changed the same field", async () => {
  const url = "https://company.example/apply";
  const field = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const makeView = (hash: string, answer: string) => ({
    saved_url: url,
    hash,
    confirmed: false,
    valid: true,
    selectable_files: [],
    package: {
      url, files: [], warnings: [], answers: { project: answer }, resume: null,
      fields: [{ ...field, id: "project", identity: "id_project", label: "Describe the project" }],
    },
  });

  let getCount = 0;
  let editCount = 0;
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/edit") && init?.method === "POST") {
      editCount += 1;
      if (editCount === 1) {
        return Response.json({ detail: "Package binding is stale." }, { status: 409 });
      }
      return Response.json(makeView("4".repeat(64), "My local text"));
    }
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    getCount += 1;
    return Response.json(getCount === 1 ? makeView("1".repeat(64), "Initial") : makeView("3".repeat(64), "Other window text"));
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  const answer = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Describe the project/ });
  fireEvent.change(answer, { target: { value: "My local text" } });
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));
  fireEvent.click(await screen.findByRole("button", { name: "Retry save" }));

  // Conflict detected: must NOT blindly POST /edit; must show both values and preserve original text.
  expect(await screen.findByRole("heading", { name: "Save conflict" })).toBeTruthy();
  expect(editCount).toBe(1);
  expect(screen.getByText("Other window text")).toBeTruthy();
  // Shown in the conflict choice, and kept in the (single-line) field itself.
  expect(screen.getAllByText("My local text").length).toBeGreaterThanOrEqual(1);
  expect(answer.value).toBe("My local text");

  fireEvent.click(screen.getByRole("button", { name: "Keep my text" }));
  expect(screen.queryByRole("heading", { name: "Save conflict" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));

  await waitFor(() => expect(editCount).toBe(2));
  const editCalls = fetch.mock.calls.filter(([path]) => path.endsWith("/edit"));
  expect(JSON.parse(editCalls[1][1]!.body as string)).toEqual({
    binding: "3".repeat(64),
    answers: { project: "My local text" },
    files: [],
  });
});

it("reads the draft again when the preparation job above it moves on, without losing unsaved typing or starting preparation", async () => {
  resetDraftStore();

  const appId = "app_deeplink12345678";
  const url = "https://company.example/apply";
  const fieldBase = {
    kind: "text",
    multiple: false,
    required: true,
    options: [],
    disabled: false,
    hidden: false,
    offscreen: false,
    voluntary: false,
    never_held: false,
    private: null,
    action: url,
    attestation: false,
    max_length: null,
  };
  const draftInitial = {
    saved_url: url,
    hash: "1".repeat(64),
    confirmed: false,
    valid: true,
    selectable_files: [],
    package: {
      url,
      files: [],
      warnings: [],
      answers: { q_why: "", q_exp: "" },
      resume: null,
      fields: [
        { ...fieldBase, id: "q_why", identity: "id_why", label: "Why this company?" },
        { ...fieldBase, id: "q_exp", identity: "id_exp", label: "Relevant experience" },
      ],
    },
  };
  const draftUpdated = {
    ...draftInitial,
    hash: "2".repeat(64),
    selectable_files: [{ path: "applications/acme/Tailored.pdf" }],
    package: {
      ...draftInitial.package,
      files: [{ path: "applications/acme/Tailored.pdf", name: "Tailored.pdf", sha256: "b".repeat(64) }],
      answers: { q_why: "Student typed value?", q_exp: "AI drafted experience." },
    },
  };

  const step = (id: string, status: PreparationStep["status"]): PreparationStep => ({
    id,
    title: id,
    ai: false,
    status,
    message: "",
    needs_review: false,
    produced: {},
    started_at: null,
    finished_at: null,
  });
  const stepsFor = (statuses: Record<string, PreparationStep["status"]>) =>
    ["posting", "form_scan", "resume_choice", "tailor", "documents", "answers", "attach", "package"]
      .map((id) => step(id, statuses[id] ?? "pending"));
  const jobBase = {
    job_id: "prep_deeplink12345678",
    application_id: appId,
    active: true,
    cancel_requested: false,
    trigger: "automatic" as const,
    created_at: "2026-12-15T10:00:00Z",
    based_on: { application_updated_at: "2026-12-15T10:00:00Z", posting_sha256: "abc", package_hash: null },
    ai: { source: "chatgpt" as const, model: "gpt-5.2" },
    paused: null,
    error: null,
    blockers: [],
    questions: [],
    links: {
      resume_version: null,
      resume_pdf: null,
      document: null,
      package_hash: null,
      answers: 0,
      unscanned: false,
    },
  };
  const jobRunning: PreparationJob = {
    ...jobBase,
    status: "running" as const,
    updated_at: "2026-12-15T10:00:05Z",
    progress: { done: 5, total: 8 },
    steps: stepsFor({
      posting: "done",
      form_scan: "done",
      resume_choice: "done",
      tailor: "done",
      documents: "skipped",
      answers: "running",
    }),
  };
  const jobDone: PreparationJob = {
    ...jobBase,
    status: "ready_for_review" as const,
    active: false,
    updated_at: "2026-12-15T10:00:10Z",
    progress: { done: 8, total: 8 },
    steps: stepsFor({
      posting: "done",
      form_scan: "done",
      resume_choice: "done",
      tailor: "done",
      documents: "skipped",
      answers: "done",
      attach: "done",
      package: "done",
    }),
  };

  let advanced = false;
  const fetch = vi.fn(async (path: string) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    return Response.json(advanced ? draftUpdated : draftInitial);
  });
  vi.stubGlobal("fetch", fetch);

  const host = (job: PreparationJob) => (
    <MemoryRouter initialEntries={[`/applications/${appId}`]}>
      <Routes><Route path="/applications/:applicationId" element={<Draft job={job} />} /></Routes>
    </MemoryRouter>
  );
  const view = render(host(jobRunning));

  const whyBox = await screen.findByRole<HTMLTextAreaElement>("textbox", { name: /Why this company\?/ });
  const expBox = screen.getByRole<HTMLTextAreaElement>("textbox", { name: /Relevant experience/ });
  fireEvent.change(whyBox, { target: { value: "My unsaved answer" } });
  expect(expBox.value).toBe("");

  // Preparation finished the answers and the attachment: the draft is read again.
  advanced = true;
  view.rerender(host(jobDone));
  await waitFor(() => expect(expBox.value).toBe("AI drafted experience."));
  expect(whyBox.value).toBe("My unsaved answer");
  expect(fetch.mock.calls.some(([path]) => String(path).includes("/preparation"))).toBe(false);
});

const RESUME_CHOICE_NOTE = "You chose the résumé attachment yourself, so preparation leaves it alone.";

function resumeChoiceView(hash: string, confirmed: boolean, student: boolean | undefined) {
  const url = "https://company.example/apply";
  const file = { path: "applications/example/resume.pdf", name: "resume.pdf", sha256: "a".repeat(64) };
  return {
    saved_url: url, hash, confirmed, valid: true,
    selectable_files: [{ path: file.path }],
    package: {
      url, files: [file], warnings: [], answers: {}, fields: [],
      resume: { path: file.path, name: "resume.pdf", marked: true },
      ...(student === undefined ? {} : { student_resume_choice: student }),
    },
  };
}

function renderResumeChoiceDrafting(view: ReturnType<typeof resumeChoiceView>, onReset?: () => Response) {
  const fetch = vi.fn(async (path: string, _init?: RequestInit) => {
    if (path.endsWith("/resume-choice/reset")) {
      return onReset ? onReset() : Response.json(view);
    }
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    return Response.json(view);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );
  return fetch;
}

it("shows the résumé handback note only when the student owns the choice and the package is unconfirmed, without calling reset automatically", async () => {
  const owned = renderResumeChoiceDrafting(resumeChoiceView("1".repeat(64), false, true));
  expect(await screen.findByText(RESUME_CHOICE_NOTE)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Let preparation manage the résumé" })).toBeTruthy();
  expect(owned.mock.calls.some(([path]) => path.endsWith("/resume-choice/reset"))).toBe(false);
  cleanup();
  resetDraftStore();

  renderResumeChoiceDrafting(resumeChoiceView("1".repeat(64), false, false));
  expect(await screen.findByText("Résumé: resume.pdf")).toBeTruthy();
  expect(screen.queryByText(RESUME_CHOICE_NOTE)).toBeNull();
  expect(screen.queryByRole("button", { name: "Let preparation manage the résumé" })).toBeNull();
  cleanup();
  resetDraftStore();

  renderResumeChoiceDrafting(resumeChoiceView("1".repeat(64), true, true));
  expect(await screen.findByText("Résumé: resume.pdf")).toBeTruthy();
  expect(screen.queryByText(RESUME_CHOICE_NOTE)).toBeNull();
  expect(screen.queryByRole("button", { name: "Let preparation manage the résumé" })).toBeNull();
});

it("posts the current drafting hash to reset the résumé choice and refreshes the view", async () => {
  const released = resumeChoiceView("2".repeat(64), false, false);
  const fetch = renderResumeChoiceDrafting(
    resumeChoiceView("1".repeat(64), false, true),
    () => Response.json(released),
  );

  fireEvent.click(await screen.findByRole("button", { name: "Let preparation manage the résumé" }));
  await waitFor(() => expect(screen.queryByText(RESUME_CHOICE_NOTE)).toBeNull());
  expect(await screen.findByText("2".repeat(64))).toBeTruthy();

  const resetCalls = fetch.mock.calls.filter(([path]) => path.endsWith("/resume-choice/reset"));
  expect(resetCalls).toHaveLength(1);
  expect(resetCalls[0][1]?.method).toBe("POST");
  expect(JSON.parse(resetCalls[0][1]!.body as string)).toEqual({ binding: "1".repeat(64) });
});

it("shows a stale reset refusal, reloads the drafting view, and does not retry the reset", async () => {
  let draftGets = 0;
  const fresh = resumeChoiceView("3".repeat(64), false, false);
  const initial = resumeChoiceView("1".repeat(64), false, true);
  const fetch = vi.fn(async (path: string) => {
    if (path.endsWith("/resume-choice/reset")) {
      return Response.json({ detail: "The package changed. Reload it before continuing." }, { status: 400 });
    }
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    draftGets += 1;
    return Response.json(draftGets === 1 ? initial : fresh);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );

  fireEvent.click(await screen.findByRole("button", { name: "Let preparation manage the résumé" }));
  expect(await screen.findByText("The package changed. Reload it before continuing.")).toBeTruthy();
  await waitFor(() => expect(screen.getByText("3".repeat(64))).toBeTruthy());
  expect(screen.queryByText(RESUME_CHOICE_NOTE)).toBeNull();
  expect(draftGets).toBe(2);
  expect(fetch.mock.calls.filter(([path]) => path.endsWith("/resume-choice/reset"))).toHaveLength(1);
});

function choiceDraftView(answers: Record<string, string>) {
  const url = "https://company.example/apply";
  const field = {
    kind: "select-one", multiple: false, required: true, disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url,
    attestation: false, max_length: null,
    options: [
      { value: "yes_value", label: "Yes", disabled: false },
      { value: "no_value", label: "No", disabled: false },
    ],
  };
  return {
    saved_url: url, hash: "1".repeat(64), confirmed: false, valid: true, selectable_files: [],
    package: {
      url, files: [], warnings: [], answers, resume: null,
      fields: [
        { ...field, id: "choice_by_label", label: "Authorized to work in this country?" },
        { ...field, id: "choice_by_value", label: "Available for the internship term?" },
      ],
    },
  };
}

function renderChoiceDraft(view: ReturnType<typeof choiceDraftView>) {
  const fetch = vi.fn(async (path: string) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    return Response.json(view);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );
  return fetch;
}

it("selects the matching option when a drafted answer is stored as its label, without a duplicate option", async () => {
  const fetch = renderChoiceDraft(
    choiceDraftView({ choice_by_label: "Yes", choice_by_value: "no_value" }),
  );

  const labelSelect = await screen.findByRole<HTMLSelectElement>("combobox", {
    name: /Authorized to work in this country\?/,
  });
  expect(labelSelect.value).toBe("yes_value");
  expect(Array.from(labelSelect.options).map((option) => option.textContent)).toEqual(["Leave empty", "Yes", "No"]);
  expect(Array.from(labelSelect.options).map((option) => option.value)).toEqual(["", "yes_value", "no_value"]);

  const valueSelect = screen.getByRole<HTMLSelectElement>("combobox", {
    name: /Available for the internship term\?/,
  });
  expect(valueSelect.value).toBe("no_value");
  expect(Array.from(valueSelect.options).map((option) => option.textContent)).toEqual(["Leave empty", "Yes", "No"]);

  // Displaying the mapped option must not change the stored answer by itself.
  const confirm = screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" });
  expect(confirm.disabled).toBe(false);
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/edit"))).toBe(false);

  fireEvent.change(labelSelect, { target: { value: "no_value" } });
  expect(confirm.disabled).toBe(true);
});

it("still shows an unknown stored choice answer as an extra option", async () => {
  renderChoiceDraft(choiceDraftView({ choice_by_label: "Maybe", choice_by_value: "" }));

  const select = await screen.findByRole<HTMLSelectElement>("combobox", {
    name: /Authorized to work in this country\?/,
  });
  expect(select.value).toBe("Maybe");
  expect(Array.from(select.options).map((option) => option.textContent)).toEqual([
    "Leave empty",
    "Yes",
    "No",
    "Maybe",
  ]);
  expect(Array.from(select.options).map((option) => option.value)).toEqual(["", "yes_value", "no_value", "Maybe"]);
});

function reviewFetch(view: object, heading?: object) {
  return vi.fn(async (path: string, init: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path === "/api/applications/example") return Response.json(heading ?? { title: "Sensor Role", opportunity: { organization: "Example Lab" } });
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: false, ai_connected: false });
    if (path.endsWith("/edit")) {
      const body = JSON.parse(init.body as string) as { answers?: Record<string, string> };
      const base = view as { package: { answers: Record<string, string> } };
      return Response.json({
        ...view,
        package: { ...base.package, answers: { ...base.package.answers, ...(body.answers ?? {}) } },
      });
    }
    return Response.json(view);
  });
}

function reviewView(extra: object, answers: Record<string, string>) {
  const url = "https://company.example/apply";
  const file = { path: "applications/example/Lab Version 1.pdf", name: "Lab Version 1.pdf", sha256: "a".repeat(64) };
  return {
    title: "Example Lab — Sensor Role",
    saved_url: url, hash: "1".repeat(64), confirmed: false, valid: true,
    selectable_files: [{ path: file.path }],
    ...extra,
    package: {
      url, files: [file], warnings: [], answers,
      resume: { path: file.path, name: file.name, version_id: "ver_1", label: "Lab · Version 1", marked: false },
      fields: [
        {
          id: "project", kind: "textarea", multiple: false, required: true, options: [], disabled: false,
          hidden: false, offscreen: false, voluntary: false, never_held: false, private: null,
          action: url, label: "Describe the project", max_length: null, attestation: false,
        },
      ],
    },
  };
}

function renderReview(view: object) {
  vi.stubGlobal("fetch", reviewFetch(view));
  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );
}

it("shows the employer, the exact attached résumé preview, and blocks confirming a stale résumé", async () => {
  renderReview(reviewView({ resume_stale: true }, { project: "Built it." }));

  expect(await screen.findByText("Example Lab — Sensor Role")).toBeTruthy();
  expect(screen.getByText(/no longer matches the working Studio version/)).toBeTruthy();
  // The package's details are folded; the attached résumé PDF loads once they are opened.
  const details = screen.getByText("Package details").closest("details") as HTMLDetailsElement;
  expect(details.open).toBe(false);
  expect(screen.queryByTestId("pdf-view")).toBeNull();
  details.open = true;
  fireEvent(details, new Event("toggle"));
  expect((await screen.findByTestId("pdf-view")).textContent).toContain(
    "/api/applications/example/preview?path=" + encodeURIComponent("applications/example/Lab Version 1.pdf"),
  );
  const confirm = screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" });
  expect(confirm.disabled).toBe(true);
});

it("blocks confirmation until a required answer is filled, then the confirm button takes keyboard focus", async () => {
  renderReview(reviewView({ resume_stale: false }, { project: "" }));

  expect(await screen.findByText(/Answer "Describe the project"/)).toBeTruthy();
  const confirm = screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" });
  expect(confirm.disabled).toBe(true);
  fireEvent.change(await screen.findByRole("textbox", { name: /Describe the project/ }), {
    target: { value: "Built it." },
  });
  await waitFor(() => expect(screen.queryByText(/Answer "Describe the project"/)).toBeNull());
  // Filling an edit still needs a save before confirming, so the blocker clears first.
  expect(confirm.disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Save package" }));
  await waitFor(() => expect(confirm.disabled).toBe(false));
  confirm.focus();
  expect(document.activeElement).toBe(confirm);
});

it("does not block confirmation on a required agreement the student checks in the application browser", async () => {
  const view = reviewView({ resume_stale: false }, { project: "Built it." });
  view.package.fields.push({
    ...view.package.fields[0], id: "terms", kind: "checkbox", label: "I agree to the terms", agreement: true,
  } as (typeof view.package.fields)[number]);
  renderReview(view);

  expect(await screen.findByText(/I agree to the terms · Check this yourself/)).toBeTruthy();
  expect(screen.queryByText(/Answer "I agree to the terms"/)).toBeNull();
  const confirm = screen.getByRole<HTMLButtonElement>("button", { name: "Confirm this package" });
  await waitFor(() => expect(confirm.disabled).toBe(false));
});

it("scans the saved link once when Prepare or Continue sends the student here, and never on a reload", async () => {
  const url = "https://jobs.example/acme/role-1";
  const empty = { saved_url: url, hash: null, confirmed: false, package: null, selectable_files: [] };
  const scanned = {
    ...empty, hash: "4".repeat(64), valid: true,
    package: {
      url, files: [], warnings: [], answers: {},
      fields: [{
        kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
        offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
        max_length: null, id: "name", label: "Full name",
      }],
    },
  };
  const fetch = vi.fn(async (path: string, _init: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/scan")) return Response.json(scanned);
    return Response.json(empty);
  });
  vi.stubGlobal("fetch", fetch);
  const scans = () => fetch.mock.calls.filter(([path]) => path.endsWith("/scan"));
  const view = render(
    <MemoryRouter initialEntries={["/applications/example"]}>
      <Routes><Route path="/applications/:applicationId" element={<Draft scanRequest={1} />} /></Routes>
    </MemoryRouter>,
  );
  await screen.findByText("Full name", { selector: ".field-label" });
  expect(scans()).toHaveLength(1);
  expect(JSON.parse(scans()[0][1].body as string)).toEqual({ url });
  view.unmount();
  fetch.mockClear();
  render(
    <MemoryRouter initialEntries={["/applications/example"]}>
      <Routes><Route path="/applications/:applicationId" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );
  await screen.findByRole("button", { name: "Scan this URL" });
  expect(scans()).toHaveLength(0);
});

it("lists each missing answer once with a fitting editor, folds completed answers and autosaves", async () => {
  const url = "https://company.example/apply";
  const base = {
    kind: "text", multiple: false, required: true, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const fields = [
    { ...base, id: "start", identity: "id_start", kind: "date", label: "Earliest start date" },
    { ...base, id: "essay", identity: "id_essay", kind: "textarea", label: "Why this team?", max_words: 250 },
    ...Array.from({ length: 8 }, (_, n) => ({ ...base, id: `q${n}`, identity: `id_q${n}`, label: `Short question ${n}` })),
    { ...base, id: "done", identity: "id_done", label: "Already answered" },
    { ...base, id: "transcript", identity: "id_transcript", kind: "file", label: "Transcript" },
  ];
  const view = (hash: string, answers: Record<string, string>) => ({
    saved_url: url, hash, confirmed: false, valid: true, selectable_files: [],
    package: { url, files: [], warnings: [], answers, resume: null, fields },
  });
  const edits: unknown[] = [];
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    if (path.endsWith("/edit") && init?.method === "POST") {
      edits.push(JSON.parse(String(init.body)));
      return Response.json(view("2".repeat(64), { done: "Yes", q0: "Typed" }));
    }
    return Response.json(view("1".repeat(64), { done: "Yes" }));
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );
  const needs = await screen.findByRole("region", { name: "Needs your input" });
  // Ten required questions are listed once; the upload is handled under Attachments.
  expect(within(needs).getByText("10")).toBeTruthy();
  expect((within(needs).getByLabelText(/Earliest start date/) as HTMLInputElement).type).toBe("date");
  expect(within(needs).getByRole("textbox", { name: /Why this team/ }).tagName).toBe("TEXTAREA");
  const short = within(needs).getByRole("textbox", { name: /Short question 0/ }) as HTMLInputElement;
  expect(short.tagName).toBe("INPUT");
  expect(screen.getByText("1 completed answer")).toBeTruthy();
  expect(screen.getByRole("link", { name: /items need your input/ }).getAttribute("href")).toBe("#needs-input");
  fireEvent.change(short, { target: { value: "Typed" } });
  // The field stays where it is while the answer is saved in the background.
  await waitFor(() => expect(edits).toHaveLength(1), { timeout: 4000 });
  expect(edits[0]).toMatchObject({ binding: "1".repeat(64), answers: { q0: "Typed" } });
  expect(within(screen.getByRole("region", { name: "Needs your input" })).getByRole("textbox", { name: /Short question 0/ })).toBe(short);
});

it("shows a select-all-that-apply question as the form's own checkboxes and saves exactly the chosen ones", async () => {
  const url = "https://company.example/apply";
  const base = {
    kind: "checkbox", multiple: false, required: false, options: [], disabled: false, hidden: false,
    offscreen: false, voluntary: false, never_held: false, private: null, action: url, attestation: false,
    max_length: null,
  };
  const TEAMS = "Which teams interest you?";
  const TOOLS = "Which tools have you used? Select all that apply.";
  const box = (id: string, key: string, question: string, options: string[], position: number, required = false) => ({
    ...base,
    id,
    identity: "id_" + id,
    required,
    label: `${question}: ${options[position]}`,
    choice: options[position],
    group: { key, question, options, multiple: true, position },
  });
  const teams = ["Analog design", "Audio DSP", "Test tools"];
  const tools = ["SPICE", "KiCad", "MATLAB", "Other"];
  const fields = [
    ...teams.map((_, n) => box(`team${n}`, "g_teams", TEAMS, teams, n, true)),
    {
      ...base, id: "term", identity: "id_term", kind: "select-one", label: "Preferred start term",
      options: [{ value: "", label: "Choose", disabled: false }, { value: "summer", label: "Summer 2027", disabled: false },
        { value: "fall", label: "Fall 2027", disabled: false }],
    },
    ...tools.map((_, n) => box(`tool${n}`, "g_tools", TOOLS, tools, n)),
    { ...base, id: "other", identity: "id_other", kind: "text", label: "Other tools", group_other: "g_tools" },
  ];
  const view = (hash: string, answers: Record<string, string>) => ({
    saved_url: url, hash, confirmed: false, valid: true, selectable_files: [],
    package: { url, files: [], warnings: [], answers, resume: null, fields },
  });
  const edits: { answers: Record<string, string> }[] = [];
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: true, ai_connected: false });
    if (path.endsWith("/edit") && init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      edits.push(body);
      return Response.json(view("2".repeat(64), body.answers));
    }
    return Response.json(view("1".repeat(64), {}));
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter initialEntries={["/applications/example/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<Draft />} /></Routes>
    </MemoryRouter>,
  );
  const needs = await screen.findByRole("region", { name: "Needs your input" });
  // The required group is one question with exactly the employer's labels, in order, as checkboxes.
  expect(within(needs).getByText("1")).toBeTruthy();
  const group = within(needs).getByRole("group", { name: TEAMS });
  const boxes = within(group).getAllByRole("checkbox") as HTMLInputElement[];
  expect(boxes.map((item) => item.parentElement!.textContent!.trim())).toEqual([
    ...teams,
    "Fill this in myself in the application browser",
  ]);
  expect(within(group).queryByRole("combobox")).toBeNull();

  // The optional group keeps its own four choices and its Other text box; the dropdown stays a dropdown.
  const toolsGroup = screen.getByRole("group", { name: TOOLS });
  expect((within(toolsGroup).getAllByRole("checkbox") as HTMLInputElement[]).slice(0, 4).map((item) => item.parentElement!.textContent!.trim())).toEqual(tools);
  const otherBox = within(toolsGroup.parentElement!).getByRole("textbox", { name: /Other tools/ });
  expect(otherBox).toBeTruthy();
  const term = screen.getByRole("combobox", { name: /Preferred start term/ }) as HTMLSelectElement;
  expect(Array.from(term.options, (option) => option.textContent)).toEqual(["Leave empty", "Summer 2027", "Fall 2027"]);

  fireEvent.click(boxes[1]);
  await waitFor(() => expect(edits).toHaveLength(1), { timeout: 4000 });
  expect(edits[0].answers).toEqual({ team0: "Leave unchecked", team1: "Check", team2: "Leave unchecked" });
  await waitFor(() => expect(within(screen.getByRole("region", { name: "Needs your input" })).getByText("Done")).toBeTruthy());
  expect((within(screen.getByRole("group", { name: TEAMS })).getAllByRole("checkbox") as HTMLInputElement[]).map((item) => item.checked))
    .toEqual([false, true, false, false]);
});
