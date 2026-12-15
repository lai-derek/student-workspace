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
      <Routes><Route path="/applications/:applicationId/prepare" element={<DraftApplication />} /></Routes>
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
    draftGetCount += 1;
    if (draftGetCount >= 2) {
      return Response.json({ detail: "Version refresh failed." }, { status: 500 });
    }
    return Response.json(baseView);
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter initialEntries={["/applications/example/prepare"]}>
      <Routes><Route path="/applications/:applicationId/prepare" element={<DraftApplication />} /></Routes>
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

it("shows explicit failure feedback and manual fallback when clipboard copy fails on Prepare application", async () => {
  const fetch = vi.fn(async (path: string) => {
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/diagnostics/report")) {
      return Response.json({
        application_id: "app_0123456789abcdef",
        enabled: true,
        event_count: 2,
        markdown: "# Application Debug Context\n\nManual fallback text.",
      });
    }
    return Response.json({
      saved_url: "https://company.example/apply",
      hash: null,
      confirmed: false,
      package: null,
      selectable_files: [],
    });
  });
  vi.stubGlobal("fetch", fetch);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: vi.fn().mockRejectedValue(new Error("Clipboard blocked")) },
  });
  Object.defineProperty(document, "execCommand", { configurable: true, value: vi.fn().mockReturnValue(false) });

  render(
    <MemoryRouter initialEntries={["/applications/app_0123456789abcdef/drafting"]}>
      <Routes><Route path="/applications/:applicationId/drafting" element={<DraftApplication />} /></Routes>
    </MemoryRouter>,
  );

  fireEvent.click(await screen.findByRole("button", { name: "Copy debug context" }));
  expect(await screen.findByText(/Could not copy debug context to the clipboard automatically/)).toBeTruthy();
  const box = (await screen.findByRole("textbox", { name: "Debug context Markdown" })) as HTMLTextAreaElement;
  expect(box.readOnly).toBe(true);
  expect(box.value).toContain("Manual fallback text.");
});
