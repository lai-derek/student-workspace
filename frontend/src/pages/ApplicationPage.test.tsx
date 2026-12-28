import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { api, type FullApplication, type PracticeNote } from "../api";
import { resetDraftStore } from "../draftStore";
import { resetModelChoiceForTests } from "../modelChoice";
import ApplicationPage from "./ApplicationPage";

beforeAll(() => {
  // jsdom has the dialog element but lacks its native open and close methods.
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true; } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.open = false; } },
  });
});

afterEach(() => {
  cleanup();
  resetDraftStore();
  resetModelChoiceForTests();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const application: FullApplication = {
  application_id: "app_0123456789abcdef",
  title: "Example Lab",
  path: "applications/example-lab",
  opportunity_id: null,
  opportunity: null,
  link: null,
  posting: { text: "We build sensors.", kind: "excerpt", copied_at: "2026-12-01T00:00:00Z" },
  status: "in-progress",
  history: [{ status: "in-progress", on: "2026-12-01", interview_on: null, note: null }],
  interview_on: null,
  deadline: { date: "2027-01-15", time: null, time_zone: null, source: "stated" },
  effective_deadline: { date: "2027-01-20", time: null, time_zone: null, source: "verified" },
  next_action: null,
  resume: { version_id: "ver_1", label: "Hardware · resume-2026-12-01", deleted: true },
  archived: false,
  open: true,
  notes: ["The posting on the board changed after this copy was made. Your copy is unchanged."],
  updated_at: "2026-12-01T00:00:00Z",
  requests: [],
  request_problems: [],
  files: [{ path: "applications/example-lab/essay.md", source: "folder", request: null, kind: "markdown", bytes: 9 }],
  submissions: [
    {
      folder: "2026-12-02-sub_0123456789ab",
      path: "applications/example-lab/submissions/2026-12-02-sub_0123456789ab",
      submission_id: "sub_0123456789ab",
      submitted_on: "2026-12-02",
      note: null,
      corrects: null,
      resume: null,
      files: [],
      problems: [],
    },
  ],
  suggested_action: "Choose a resume",
};

/** Opens one of the application's tabs once the page has loaded. */
async function openTab(name: "Posting" | "Files" | "Details") {
  fireEvent.click(await screen.findByRole("tab", { name }));
}

function setup(shown = application) {
  vi.spyOn(api, "application").mockResolvedValue(shown);
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  const setStatus = vi.spyOn(api, "setStatus").mockResolvedValue({ ...application, status: "submitted" });
  render(
    <MemoryRouter initialEntries={["/applications/app_0123456789abcdef"]}>
      <Routes>
        <Route path="/applications/:applicationId" element={<ApplicationPage />} />
      </Routes>
    </MemoryRouter>,
  );
  return { setStatus };
}

it("shows the status, deadline, notes, posting and a deleted resume", async () => {
  setup();
  expect(await screen.findByText(/posting on the board changed/)).toBeTruthy();
  expect(screen.getByText("Due Jan 20, 2027")).toBeTruthy();
  expect(screen.getByText("We build sensors.")).toBeTruthy();
  expect(screen.getAllByRole("alert").some((node) => node.textContent?.includes("was deleted"))).toBe(true);
});

it("saves a status change with its date as soon as it is chosen", async () => {
  const { setStatus } = setup();
  const select = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Status" });
  fireEvent.change(select, { target: { value: "submitted" } });
  await waitFor(() => expect(setStatus).toHaveBeenCalled());
  expect(setStatus.mock.calls[0][1].status).toBe("submitted");
  expect(setStatus.mock.calls[0][1].on).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  await waitFor(() => expect(select.value).toBe("submitted"));
});

it("records something the student sent themselves, with the chosen files", async () => {
  setup();
  await openTab("Files");
  const record = vi.spyOn(api, "recordSubmission").mockResolvedValue(application);
  fireEvent.click(screen.getByRole("button", { name: "Record something I sent myself" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /essay\.md/ }));
  fireEvent.click(screen.getByRole("button", { name: "Save what I sent" }));
  await waitFor(() => expect(record).toHaveBeenCalled());
  const body = record.mock.calls[0][1];
  expect(body.files).toEqual(["applications/example-lab/essay.md"]);
  expect(body.version_id).toBeUndefined(); // the linked resume was deleted
});

function recorded(submissionId: string, label: string) {
  return {
    ...application.submissions[0],
    folder: `2026-12-02-${submissionId}`,
    submission_id: submissionId,
    resume: { kind: "studio" as const, label, file: "resume.pdf", structure: "resume-structure.json" },
  };
}

it("practices the chosen recorded résumé offline, reveals omissions and order, and resets on retry or close", async () => {
  const a = recorded("sub_0123456789ab", "Hardware · Recorded A");
  const b = recorded("sub_0123456789ac", "Hardware · Recorded B");
  const practice = vi.spyOn(api, "recallMaterial").mockResolvedValue({
    kind: "outline",
    sections: [
      { title: "Projects", entries: ["Sensor Rig", "Software Demo", "Sensor Rig"] },
      { title: "Activities", entries: ["Example Club"] },
    ],
  });
  setup({ ...application, submissions: [b, a] });
  await openTab("Files");
  fireEvent.click(await screen.findByRole("button", { name: /Practice this résumé.*Recorded A/ }));
  const dialog = within(screen.getByRole("dialog", { name: "Practice this résumé" }));
  expect(dialog.getByText(/Sent Dec 2, 2026/)).toBeTruthy();
  const input = await dialog.findByRole("textbox");
  expect(practice).toHaveBeenCalledExactlyOnceWith(application.application_id, a.submission_id, expect.any(AbortSignal));
  expect(dialog.queryByText("Sensor Rig")).toBeNull();
  fireEvent.change(input, { target: { value: "activities!\n- EXAMPLE CLUB\nprojects:\n- software demo\n- sensor—rig." } });
  fireEvent.click(dialog.getByRole("button", { name: "Reveal outline" }));
  expect(dialog.getAllByText("Missed")).toHaveLength(1); // One occurrence of the repeated title was omitted.
  expect(dialog.getByText("Some recalled sections were in a different order.")).toBeTruthy();
  expect(dialog.getByText("Some recalled entries were in a different order.")).toBeTruthy();
  fireEvent.click(dialog.getByRole("button", { name: "Try again" }));
  expect((dialog.getByRole("textbox") as HTMLTextAreaElement).value).toBe("");
  expect(dialog.queryByText("Sensor Rig")).toBeNull();
  expect(practice).toHaveBeenCalledTimes(1);
  fireEvent.change(dialog.getByRole("textbox"), { target: { value: "Discard this attempt" } });
  fireEvent.click(dialog.getByRole("button", { name: "Close practice" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(practice.mock.calls[0][2].aborted).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: /Practice this résumé.*Recorded A/ }));
  const freshDialog = screen.getByRole("dialog");
  const fresh = within(freshDialog);
  expect((await fresh.findByRole("textbox") as HTMLTextAreaElement).value).toBe("");
  fireEvent(freshDialog, new Event("cancel", { cancelable: true }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("labels saved PDF lines and keeps private notes available for a scan", async () => {
  const pdf = { ...recorded("sub_0123456789ab", "External"), resume: { kind: "file" as const, file: "external.pdf", structure: "resume-structure.json" } };
  const scan = { ...recorded("sub_0123456789ac", "Scanned PDF"), resume: { kind: "file" as const, file: "scan.pdf", structure: "resume-structure.json" } };
  const practice = vi.spyOn(api, "recallMaterial")
    .mockResolvedValueOnce({ kind: "lines", corrected: true, lines: ["First corrected line", "Second corrected line"] })
    .mockRejectedValueOnce(new Error("This PDF has no saved text for practice. It may be a scan. Open the PDF in the submission’s file list."));
  vi.spyOn(api, "practiceNotes").mockResolvedValue({
    targets: [{ id: "whole", label: "Whole résumé" }],
    notes: [{ id: "note-1", revision: 1, kind: "gap", text: "Review the bench readings.", target: "whole", resolved: false }],
  });
  setup({ ...application, submissions: [pdf, scan] });
  await openTab("Files");
  fireEvent.click(await screen.findByRole("button", { name: /Practice this résumé.*external.pdf/ }));
  const dialog = within(screen.getByRole("dialog"));
  expect(await dialog.findByText(/Corrected PDF lines are saved in plain text/)).toBeTruthy();
  expect(dialog.queryByText("First corrected line")).toBeNull();
  fireEvent.change(dialog.getByRole("textbox"), { target: { value: "FIRST CORRECTED LINE!" } });
  fireEvent.click(dialog.getByRole("button", { name: "Reveal lines" }));
  expect(dialog.getByText("Second corrected line")).toBeTruthy();
  expect(dialog.getAllByText("Missed")).toHaveLength(1);
  fireEvent.click(dialog.getByRole("button", { name: "Close practice" }));
  fireEvent.click(screen.getByRole("button", { name: /Practice this résumé.*scan.pdf/ }));
  const unavailable = within(screen.getByRole("dialog"));
  expect((await unavailable.findByRole("alert")).textContent).toContain("Open the PDF in the submission’s file list.");
  expect((unavailable.getByRole("button", { name: "Guided practice" }) as HTMLButtonElement).disabled).toBe(true);
  expect(unavailable.queryByRole("textbox")).toBeNull();
  fireEvent.click(unavailable.getByRole("button", { name: "Private notes" }));
  expect(await unavailable.findByText("Review the bench readings.")).toBeTruthy();
  expect(practice).toHaveBeenLastCalledWith(application.application_id, scan.submission_id, expect.any(AbortSignal));
});

const practiceSource = {
  material: { binding: "binding", lines: [
    { line: 1, text: "Built and calibrated a test fixture.", entry: "Hardware" },
    { line: 2, text: "Organized the club equipment checkout.", entry: "Example club" },
  ] },
  question: { kind: "question" as const, line: 2, question: "How did you decide who could check out equipment?" },
};

async function openPractice() {
  const sent = recorded("sub_0123456789ab", "Recorded A");
  vi.spyOn(api, "recallMaterial").mockResolvedValue({ kind: "outline", sections: [{ title: "Projects", entries: ["Test fixture"] }] });
  setup({ ...application, submissions: [sent] });
  await openTab("Files");
  const button = await screen.findByRole("button", { name: /Practice this résumé.*Recorded A/ });
  fireEvent.click(button);
  return within(screen.getByRole("dialog"));
}

function connectedPractice() {
  const settings = vi.spyOn(api, "practiceSettings").mockResolvedValue({ chatgpt: false, api_key: true });
  // The one saved model is used; practice has no chooser of its own.
  vi.stubGlobal("fetch", vi.fn(async (path: string) => path === "/api/ai/model-choice"
    ? Response.json({ effective: { source: "api_key", model: "fake-model", origin: "saved" } })
    : Response.json({ detail: "Not used here." }, { status: 404 })));
  const material = vi.spyOn(api, "practiceMaterial").mockResolvedValue(practiceSource.material);
  const step = vi.spyOn(api, "practiceStep").mockResolvedValue(practiceSource.question);
  return { settings, material, step };
}

it("saves only an explicitly chosen offline note and can resolve, edit and delete it later", async () => {
  const target = "a".repeat(64);
  const targets = [{ id: "b".repeat(64), label: "Whole résumé" }, { id: target, label: "Projects · Test fixture" }];
  let notes: PracticeNote[] = [];
  const list = vi.spyOn(api, "practiceNotes").mockImplementation(async () => ({ targets, notes }));
  const save = vi.spyOn(api, "changePracticeNote").mockImplementation(async (_application, _submission, change) => {
    if (change.action === "delete") notes = [];
    else {
      const { kind, text, resolved } = change;
      notes = [{ id: "note-1", target, kind, text, resolved, revision: (notes[0]?.revision ?? 0) + 1 }];
    }
    return { saved: true };
  });
  const settings = vi.spyOn(api, "practiceSettings");
  const step = vi.spyOn(api, "practiceStep");
  const dialog = await openPractice();
  const noteText = "Explain how I chose the time window.";
  expect(dialog.queryByRole("button", { name: "Add a private note" })).toBeNull();
  expect(list).not.toHaveBeenCalled();
  fireEvent.change(await dialog.findByRole("textbox", { name: /Sections and entries/ }), { target: { value: "My temporary recall attempt" } });
  fireEvent.click(dialog.getByRole("button", { name: "Reveal outline" }));
  expect(save).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: "Add a private note" }));
  const field = await dialog.findByRole("textbox", { name: /^Note$/ }) as HTMLTextAreaElement;
  expect(field.value).toBe("");
  fireEvent.change(dialog.getByRole("combobox", { name: "Résumé source" }), { target: { value: target } });
  fireEvent.change(field, { target: { value: noteText } });
  expect(save).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: "Save private note" }));
  expect(await dialog.findByText("Saved privately.")).toBeTruthy();
  expect(save.mock.calls[0][2]).toEqual({ action: "create", target, kind: "gap", consent: true, text: noteText, resolved: false });
  fireEvent.click(dialog.getByRole("button", { name: "Try again" }));
  expect(dialog.queryByText(noteText)).toBeNull();
  expect(dialog.queryByRole("textbox", { name: /^Note$/ })).toBeNull();
  expect(list).toHaveBeenCalledTimes(1);

  fireEvent.click(dialog.getByRole("button", { name: "Close practice" }));
  fireEvent.click(screen.getByRole("button", { name: /Practice this résumé.*Recorded A/ }));
  const reopened = within(screen.getByRole("dialog"));
  expect(reopened.queryByText(noteText)).toBeNull();
  fireEvent.click(reopened.getByRole("button", { name: "Private notes" }));
  expect(await reopened.findByText(noteText)).toBeTruthy();
  fireEvent.click(reopened.getByRole("button", { name: "Mark resolved" }));
  expect(await reopened.findByRole("button", { name: "Reopen gap" })).toBeTruthy();
  fireEvent.click(reopened.getByRole("button", { name: "Edit" }));
  fireEvent.change(reopened.getByRole("combobox", { name: "Note type" }), { target: { value: "later" } });
  fireEvent.change(reopened.getByRole("textbox", { name: /^Note$/ }), { target: { value: "I learned how to compare windows." } });
  fireEvent.click(reopened.getByRole("button", { name: "Save changes" }));
  expect(await reopened.findByText("I learned how to compare windows.", { selector: "p" })).toBeTruthy();
  expect(reopened.getByText("What I learned later")).toBeTruthy();
  fireEvent.click(reopened.getByRole("button", { name: "Delete" }));
  expect(save).toHaveBeenCalledTimes(3);
  fireEvent.click(reopened.getByRole("button", { name: "Confirm delete" }));
  expect(await reopened.findByText(/No saved notes/)).toBeTruthy();
  expect(settings).not.toHaveBeenCalled();
  expect(step).not.toHaveBeenCalled();
});

it("keeps recall offline and runs a selected line through questions, pause, help and debrief", async () => {
  const { settings, material, step } = connectedPractice();
  const target = "a".repeat(64);
  const list = vi.spyOn(api, "practiceNotes").mockResolvedValue({
    targets: [{ id: target, label: "Example club · Checkout" }], notes: [],
  });
  const save = vi.spyOn(api, "changePracticeNote").mockResolvedValue({ saved: true });
  step.mockResolvedValueOnce(practiceSource.question).mockResolvedValueOnce({
    kind: "question", line: 2, question: "What did you do when equipment came back late?",
  }).mockResolvedValueOnce({
    kind: "debrief", items: [{
      line: 2, note_target: target, quote: practiceSource.material.lines[1].text,
      observation: "You explained how you chose a checkout policy.", practice: "Explain your role in tracking returns.",
    }],
  });
  const dialog = await openPractice();
  fireEvent.click(await dialog.findByRole("button", { name: "Reveal outline" }));
  expect(settings).not.toHaveBeenCalled();
  expect(material).not.toHaveBeenCalled();
  expect(step).not.toHaveBeenCalled();

  fireEvent.click(dialog.getByRole("button", { name: "Guided practice" }));
  expect(await dialog.findByText(/Starting shares.*OpenAI/)).toBeTruthy();
  await dialog.findByRole("textbox", { name: /Your walkthrough/ });
  expect(step).not.toHaveBeenCalled();
  fireEvent.change(dialog.getByRole("combobox", { name: "Practice focus" }), { target: { value: "2" } });
  fireEvent.change(dialog.getByRole("textbox", { name: /Your walkthrough/ }), { target: { value: "I created a checkout policy." } });
  fireEvent.click(dialog.getByRole("button", { name: "Start guided practice" }));
  const first = await dialog.findByText(practiceSource.question.question);
  expect(step.mock.calls[0][2]).toMatchObject({
    line: 2, source: "api_key", model: "fake-model", walkthrough: "I created a checkout policy.", action: "question", turns: [],
  });
  fireEvent.change(dialog.getByRole("textbox", { name: "Your answer" }), { target: { value: "I checked the tool inventory." } });
  fireEvent.click(dialog.getByRole("button", { name: "Get help" }));
  expect(dialog.getByText(/Start with what you personally did/)).toBeTruthy();
  fireEvent.click(dialog.getByRole("button", { name: "Pause" }));
  expect(dialog.getByRole("heading", { name: "Practice paused" })).toBeTruthy();
  fireEvent.click(dialog.getByRole("button", { name: "Resume practice" }));
  expect(dialog.getByText(first.textContent!)).toBeTruthy();
  expect((dialog.getByRole("textbox", { name: "Your answer" }) as HTMLTextAreaElement).value).toBe("I checked the tool inventory.");
  expect(step).toHaveBeenCalledTimes(1);
  fireEvent.click(dialog.getByRole("button", { name: "Send answer" }));
  expect(await dialog.findByText(/equipment came back late/)).toBeTruthy();
  expect(dialog.queryByText(first.textContent!)).toBeNull();
  fireEvent.click(dialog.getByRole("button", { name: "Finish now" }));
  expect(await dialog.findByRole("heading", { name: "Practice debrief" })).toBeTruthy();
  expect(dialog.getByText(practiceSource.material.lines[1].text)).toBeTruthy();
  expect(step.mock.calls[2][2]).toMatchObject({ action: "finish", turns: [
    { line: 2, answer: "I checked the tool inventory." }, { line: 2, answer: "" },
  ] });
  expect(list).not.toHaveBeenCalled();
  expect(save).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: "Save to private notes" }));
  const note = await dialog.findByRole("textbox", { name: /^Note$/ }) as HTMLTextAreaElement;
  expect(note.value).toBe("Explain your role in tracking returns.");
  fireEvent.change(note, { target: { value: "Explain how I tracked loaner equipment." } });
  expect(save).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: "Save private note" }));
  expect(await dialog.findByText("Saved privately.")).toBeTruthy();
  expect(save.mock.calls[0][2]).toMatchObject({ action: "create", target, text: "Explain how I tracked loaner equipment." });
  fireEvent.click(dialog.getByRole("button", { name: "Practice again" }));
  expect((dialog.getByRole("textbox", { name: /Your walkthrough/ }) as HTMLTextAreaElement).value).toBe("");
  expect(dialog.queryByText(/Explain your role in tracking returns/)).toBeNull();
  expect(dialog.queryByText(/tracked loaner equipment/)).toBeNull();
  expect(step).toHaveBeenCalledTimes(3);
});

it.each([
  { problem: "The folder is missing.", files: [] },
  {
    problem: "The submission record has changed since it was recorded.",
    files: [{ name: "attachment.txt", sha256: "hash", bytes: 16, from: "attachment.txt" }],
  },
])("opens detached private notes for a damaged submission ($problem)", async ({ problem, files }) => {
  const recall = vi.spyOn(api, "recallMaterial");
  vi.spyOn(api, "practiceNotes").mockResolvedValue({
    targets: [],
    notes: [{ id: "note-1", revision: 1, kind: "original", text: "I built the test jig.", target: null, resolved: false }],
  });
  setup({ ...application, submissions: [{ ...recorded("sub_0123456789ab", "Lost"), resume: null, files, problems: [problem] }] });
  await openTab("Files");
  fireEvent.click(await screen.findByRole("button", { name: /Review practice notes/ }));
  const dialog = within(screen.getByRole("dialog", { name: "Review practice notes" }));
  expect(await dialog.findByText("I built the test jig.")).toBeTruthy();
  expect(dialog.getByText("Saved source unavailable")).toBeTruthy();
  expect(dialog.getByRole("button", { name: "Delete" })).toBeTruthy();
  expect(recall).not.toHaveBeenCalled();
});

it("keeps the interrupted legacy copy visible without offering practice", async () => {
  setup({
    ...application,
    submissions: [{
      ...recorded("sub_0123456789ab", "Interrupted"),
      files: [{ name: "resume.pdf", sha256: "hash", bytes: 16, from: "resume.pdf" }],
      interrupted: true,
      problems: ["The record was interrupted."],
    }],
  });
  await openTab("Files");
  expect(await screen.findByText("The record was interrupted.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "resume.pdf" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Practice this résumé|Review practice notes/ })).toBeNull();
});

it("keeps a failed start editable and ignores late responses after cancellation or closing", async () => {
  const { step } = connectedPractice();
  let cancelled!: (value: typeof practiceSource.question) => void;
  let closed!: (value: typeof practiceSource.question) => void;
  step.mockRejectedValueOnce(new Error("Guided practice couldn't complete this turn."))
    .mockImplementationOnce(() => new Promise((resolve) => { cancelled = resolve; }))
    .mockImplementationOnce(() => new Promise((resolve) => { closed = resolve; }));
  const dialog = await openPractice();
  fireEvent.click(await dialog.findByRole("button", { name: "Guided practice" }));
  await dialog.findByRole("textbox", { name: /Your walkthrough/ });
  fireEvent.change(dialog.getByRole("textbox", { name: /Your walkthrough/ }), { target: { value: "My test fixture." } });
  fireEvent.click(dialog.getByRole("button", { name: "Start guided practice" }));
  expect(await dialog.findByRole("alert")).toBeTruthy();
  expect((dialog.getByRole("textbox", { name: /Your walkthrough/ }) as HTMLTextAreaElement).value).toBe("My test fixture.");
  fireEvent.click(dialog.getByRole("button", { name: "Start guided practice" }));
  fireEvent.click(dialog.getByRole("button", { name: "Cancel request" }));
  expect(step.mock.calls[1][3].aborted).toBe(true);
  expect((dialog.getByRole("textbox", { name: /Your walkthrough/ }) as HTMLTextAreaElement).value).toBe("");

  fireEvent.change(dialog.getByRole("textbox", { name: /Your walkthrough/ }), { target: { value: "New attempt." } });
  fireEvent.click(dialog.getByRole("button", { name: "Start guided practice" }));
  await act(async () => cancelled({ ...practiceSource.question, question: "Late response from cancelled practice?" }));
  expect(dialog.queryByText(/Late response/)).toBeNull();
  expect(dialog.getByRole("status").textContent).toContain("Preparing");
  fireEvent.click(dialog.getByRole("button", { name: "Close practice" }));
  expect(step.mock.calls[2][3].aborted).toBe(true);

  fireEvent.click(screen.getByRole("button", { name: /Practice this résumé.*Recorded A/ }));
  const fresh = within(screen.getByRole("dialog"));
  fireEvent.click(await fresh.findByRole("button", { name: "Guided practice" }));
  await fresh.findByRole("textbox", { name: /Your walkthrough/ });
  await act(async () => closed({ ...practiceSource.question, question: "Late response from closed practice?" }));
  expect(fresh.queryByText(/Late response/)).toBeNull();
  expect((fresh.getByRole("textbox", { name: /Your walkthrough/ }) as HTMLTextAreaElement).value).toBe("");
  expect(step.mock.calls[2][2]).toMatchObject({ line: null, walkthrough: "New attempt.", turns: [] });
});

it("uses the existing connection setup when disconnected without preparing anything", async () => {
  const { settings, material, step } = connectedPractice();
  settings.mockResolvedValue({ chatgpt: false, api_key: false });
  const dialog = await openPractice();
  fireEvent.click(await dialog.findByRole("button", { name: "Guided practice" }));
  expect((await dialog.findByRole("link", { name: /Set up an AI connection/ })).getAttribute("href")).toBe("/assistant");
  expect(material).not.toHaveBeenCalled();
  expect(step).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: "From memory" }));
  expect(dialog.getByRole("button", { name: "Reveal outline" })).toBeTruthy();
});

it("copies debug context Markdown to the clipboard with explicit status feedback", async () => {
  setup();
  await openTab("Details");
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  const report = vi.spyOn(api, "applicationDiagnosticsReport").mockResolvedValue({
    application_id: application.application_id,
    enabled: true,
    event_count: 3,
    markdown: "# Application Debug Context\n\n- **Application ID**: `app_0123456789abcdef`\n",
  });

  fireEvent.click(await screen.findByRole("button", { name: "Copy details for a bug report" }));
  await waitFor(() => expect(report).toHaveBeenCalledWith(application.application_id));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(expect.stringContaining("# Application Debug Context")));
  expect(await screen.findByText("Copied debug context to clipboard (3 events).")).toBeTruthy();
});

it("preserves an unsaved next action when status is saved and updated_at changes", async () => {
  vi.spyOn(api, "application").mockResolvedValue(application);
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  vi.spyOn(api, "setStatus").mockResolvedValue({
    ...application,
    status: "submitted",
    updated_at: "2026-12-05T00:00:00Z",
  });
  render(
    <MemoryRouter initialEntries={["/applications/app_0123456789abcdef"]}>
      <Routes>
        <Route path="/applications/:applicationId" element={<ApplicationPage />} />
      </Routes>
    </MemoryRouter>,
  );

  await openTab("Details");
  const nextActionInput = screen.getByRole<HTMLInputElement>("textbox", { name: "Next step" });
  fireEvent.change(nextActionInput, { target: { value: "Email Dr. Smith" } });
  fireEvent.change(screen.getByLabelText("By (optional)"), { target: { value: "2027-01-25" } });

  const status = screen.getByRole<HTMLSelectElement>("combobox", { name: "Status" });
  fireEvent.change(status, { target: { value: "submitted" } });
  await waitFor(() => expect(status.value).toBe("submitted"));
  expect(screen.getByRole<HTMLInputElement>("textbox", { name: "Next step" }).value).toBe("Email Dr. Smith");
  expect(screen.getByLabelText<HTMLInputElement>("By (optional)").value).toBe("2027-01-25");
});

it("scopes next action drafts by application across route changes and preserves newer edits or failed saves", async () => {
  const appA = { ...application, application_id: "app_a", title: "Alpha Lab" };
  const appB = { ...application, application_id: "app_b", title: "Beta Lab" };
  vi.spyOn(api, "application").mockImplementation(async (id) => (id === "app_b" ? appB : appA));
  vi.spyOn(api, "resumes").mockResolvedValue([]);

  let resolveSave!: (value: FullApplication) => void;
  let rejectNext = false;
  const setDetails = vi.spyOn(api, "setDetails").mockImplementation(
    () =>
      new Promise((resolve, reject) => {
        if (rejectNext) {
          reject(new Error("Save next action failed."));
        } else {
          resolveSave = resolve;
        }
      }),
  );

  render(
    <MemoryRouter initialEntries={["/applications/app_a"]}>
      <nav>
        <Link to="/applications/app_b">Go to B</Link>
        <Link to="/applications/app_a">Go to A</Link>
      </nav>
      <Routes>
        <Route path="/applications/:applicationId" element={<ApplicationPage />} />
      </Routes>
    </MemoryRouter>,
  );

  await openTab("Details");
  const inputA = screen.getByRole<HTMLInputElement>("textbox", { name: "Next step" });
  fireEvent.change(inputA, { target: { value: "Follow up v1" } });

  // Leave app_a for app_b: app_b must not see app_a's draft.
  fireEvent.click(screen.getByRole("link", { name: "Go to B" }));
  await screen.findByRole("heading", { name: /Beta Lab/ });
  await openTab("Details");
  expect((screen.getByRole("textbox", { name: "Next step" }) as HTMLInputElement).value).toBe("");

  // Return to app_a: draft is preserved.
  fireEvent.click(screen.getByRole("link", { name: "Go to A" }));
  await screen.findByRole("heading", { name: /Alpha Lab/ });
  await openTab("Details");
  expect((screen.getByRole("textbox", { name: "Next step" }) as HTMLInputElement).value).toBe("Follow up v1");

  // Save while typing a second edit; deferred resolution must preserve the newer edit.
  fireEvent.click(screen.getByRole("button", { name: "Save next step" }));
  expect(setDetails).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole("textbox", { name: "Next step" }), {
    target: { value: "Follow up v2" },
  });
  await act(async () => {
    resolveSave({
      ...appA,
      next_action: { text: "Follow up v1", date: null },
      updated_at: "2026-12-06T00:00:00Z",
    });
  });
  expect((screen.getByRole("textbox", { name: "Next step" }) as HTMLInputElement).value).toBe("Follow up v2");

  // Failed save preserves the text for retry.
  rejectNext = true;
  fireEvent.click(screen.getByRole("button", { name: "Save next step" }));
  expect(await screen.findByText("Save next action failed.")).toBeTruthy();
  expect((screen.getByRole("textbox", { name: "Next step" }) as HTMLInputElement).value).toBe("Follow up v2");
});

it("keeps the posting, files and details in tabs of their own", async () => {
  setup({
    ...application,
    opportunity_id: "opp_1",
    opportunity: { id: "opp_1", title: "Sensor Role", organization: "Acme Labs", link: "https://acme.example" },
  });
  await screen.findByRole("heading", { name: "Example Lab" });
  expect(screen.getByText(/Acme Labs/)).toBeTruthy();
  expect(screen.getByRole("tab", { name: "Apply" }).getAttribute("aria-selected")).toBe("true");
  expect(screen.queryByRole("button", { name: "Paste the full posting" })).toBeNull();

  await openTab("Posting");
  expect(screen.getByRole("button", { name: "Paste the full posting" })).toBeTruthy();
  await openTab("Details");
  expect(screen.getByRole("heading", { name: "History" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Sensor Role" })).toBeTruthy();
  for (const name of ["Unlink", "Archive", "Open folder", "Copy details for a bug report"]) {
    expect(screen.getByRole("button", { name })).toBeTruthy();
  }
  expect(screen.getByText("Delete this application")).toBeTruthy();
});

// ---------- the drafting part, on this page ----------

const APP = "app_0123456789abcdef";
const FORM_URL = "https://jobs.example/acme/role-1";

function Where() {
  const { pathname, hash } = useLocation();
  return <output aria-label="Location">{pathname + hash}</output>;
}

function renderApplication(shown: FullApplication, answer: (path: string, init?: RequestInit) => unknown = () => undefined) {
  vi.spyOn(api, "application").mockResolvedValue(shown);
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  const fetcher = vi.fn(async (path: string, init?: RequestInit) => {
    const given = answer(path, init);
    if (given !== undefined) return Response.json(given);
    if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
    if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
    if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
    if (path.endsWith("/form-map")) return Response.json({ map: null });
    if (path.endsWith("/preparation")) return Response.json({ job: null, auto_prepare: false, ai_connected: false });
    return Response.json({});
  });
  vi.stubGlobal("fetch", fetcher);
  render(
    <MemoryRouter initialEntries={[`/applications/${APP}`]}>
      <Routes>
        <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        <Route path="*" element={<div>Somewhere else</div>} />
      </Routes>
      <Where />
      <Link to="/applications/app_2">To app_2</Link>
    </MemoryRouter>,
  );
  return fetcher;
}

const field = {
  kind: "textarea", multiple: false, required: true, options: [], disabled: false, hidden: false,
  offscreen: false, voluntary: false, never_held: false, private: null, action: FORM_URL, attestation: false,
  max_length: null,
};
const scanned = (answer: string) => ({
  saved_url: FORM_URL, hash: "4".repeat(64), confirmed: false, valid: true, selectable_files: [],
  package: {
    url: FORM_URL, files: [], warnings: [], answers: { why: answer }, resume: null,
    fields: [{ ...field, id: "why", label: "Why this role?" }],
  },
});
const empty = { saved_url: FORM_URL, hash: null, confirmed: false, package: null, selectable_files: [] };

it("opens what needs the student and folds the rest, without leaving the page", async () => {
  const fetcher = renderApplication(
    { ...application, link: FORM_URL, resume: null, files: [], submissions: [], requests: [] },
    (path, init) => {
      if (path.endsWith("/drafting/scan") && init?.method === "POST") return scanned("");
      if (path.endsWith("/drafting")) return empty;
      return undefined;
    },
  );
  fireEvent.click(await screen.findByText("Do a step by hand"));
  fireEvent.click(screen.getByText("Application form"));
  const read = screen.getByRole<HTMLButtonElement>("button", { name: "Read the form" });
  await waitFor(() => expect(read.disabled).toBe(false));
  fireEvent.click(read);
  const answer = await screen.findByRole("textbox", { name: /Why this role\?/ });
  const scans = fetcher.mock.calls.filter(([path]) => String(path).endsWith("/drafting/scan"));
  expect(JSON.parse(String(scans[0][1]!.body))).toEqual({ url: FORM_URL });
  expect(screen.queryByText("Somewhere else")).toBeNull();
  const part = (name: string) => screen.getByRole("heading", { name }).closest("details") as HTMLDetailsElement;
  expect(part("Answers").open).toBe(true);
  expect(part("Check and send").open).toBe(true);
  expect(part("Files to send").open).toBe(false);
  expect(screen.getByRole("group", { name: "Before you can confirm" }).textContent).toContain("1 question above needs");
  expect(screen.getByRole<HTMLButtonElement>("button", { name: /^Confirm/ }).disabled).toBe(true);

  // Typing happens in place; saving follows by itself, or at once with the button.
  fireEvent.change(answer, { target: { value: "I like sensors." } });
  expect(screen.getByRole<HTMLTextAreaElement>("textbox", { name: /Why this role\?/ }).value).toBe("I like sensors.");
  expect(screen.getByRole("button", { name: "Save changes" })).toBeTruthy();
});

it("folds the answers once nothing is left to answer", async () => {
  renderApplication({ ...application, link: FORM_URL }, (path) =>
    path.endsWith("/drafting") ? scanned("Because I like sensors.") : undefined,
  );
  const answers = (await screen.findByRole("heading", { name: "Answers" })).closest("details") as HTMLDetailsElement;
  expect(answers.open).toBe(false);
  expect(screen.queryByRole("group", { name: "Before you can confirm" })).toBeNull();
  fireEvent.click(answers.querySelector("summary")!);
  expect(answers.open).toBe(true);
});

it("opens the tab a link names", async () => {
  vi.spyOn(api, "application").mockResolvedValue(application);
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  render(
    <MemoryRouter initialEntries={[`/applications/${APP}#posting`]}>
      <Routes>
        <Route path="/applications/:applicationId" element={<ApplicationPage />} />
      </Routes>
    </MemoryRouter>,
  );
  await waitFor(() => expect(screen.getByRole("tab", { name: "Posting" }).getAttribute("aria-selected")).toBe("true"));
  expect(screen.getByRole("button", { name: "Paste the full posting" })).toBeTruthy();
});

it("reviews suggested wording in a part of this page", async () => {
  const request = {
    request_id: "req_1", artifact_type: "resume", created_at: "2026-12-02T00:00:00Z", response_status: "drafted",
    path: "requests/req_1", target: { kind: "studio-section", version_id: "ver_1" }, response_errors: [], artifacts: [],
    request_text: "Tighten it.",
  };
  const review = {
    request_path: "requests/req_1", version_id: "ver_1", version: "Version 1", resume_name: "Hardware", section: "Projects",
    pages_now: 1,
    rows: [{
      index: 0, key: "k1", bullet_id: "bul_1", entry: "Sensor rig", based_on: "Built a rig", current: "Built a rig",
      in_version: true, conflict: false, proposed: "Built and calibrated a rig",
      diff: [{ change: "same", text: "Built " }, { change: "added", text: "and calibrated " }, { change: "same", text: "a rig" }],
      evidence: [], unknown_evidence: [], no_evidence: false, pages_if_used: 1, decision: null,
    }],
  };
  renderApplication(
    { ...application, requests: [request], suggested_action: "Review the suggested wording" } as unknown as FullApplication,
    (path) => (path.startsWith("/api/studio/review") ? review : undefined),
  );
  fireEvent.click(await screen.findByText("Suggested résumé wording"));
  expect(await screen.findByText("Built a rig")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Use" })).toBeTruthy();
  expect(screen.queryByText("Somewhere else")).toBeNull();
});

it("keeps the answers open while the last required one is typed", async () => {
  renderApplication({ ...application, link: FORM_URL }, (path) => (path.endsWith("/drafting") ? scanned("") : undefined));
  const answer = await screen.findByRole("textbox", { name: /Why this role\?/ });
  const answers = answer.closest("details") as HTMLDetailsElement;
  expect(answers.open).toBe(true);
  fireEvent.change(answer, { target: { value: "I" } });
  expect(screen.queryByRole("group", { name: "Before you can confirm" })).toBeNull();
  expect(answers.open).toBe(true);
});

it("opens the folded answers when the saved package stopped being valid", async () => {
  renderApplication({ ...application, link: FORM_URL }, (path) =>
    path.endsWith("/drafting") ? { ...scanned("Because I like sensors."), valid: false } : undefined,
  );
  const answers = (await screen.findByRole("heading", { name: "Answers" })).closest("details") as HTMLDetailsElement;
  expect(answers.open).toBe(true);
  expect(within(answers).getByText(/your details changed since/)).toBeTruthy();
});

it("goes to a linked part once, and not again when the application is read again", async () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "application").mockResolvedValue(application);
    vi.spyOn(api, "resumes").mockResolvedValue([]);
    render(
      <MemoryRouter initialEntries={[`/applications/${APP}#details`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );
    const text = await screen.findByRole("textbox", { name: "Next step" });
    await waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));
    vi.spyOn(api, "setDetails").mockResolvedValue({ ...application, title: "Example Lab 2" });
    fireEvent.change(text, { target: { value: "Follow up" } });
    text.focus();
    fireEvent.click(screen.getByRole("button", { name: "Save next step" }));
    expect(await screen.findByRole("heading", { name: "Example Lab 2" })).toBeTruthy();
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(text);
  } finally {
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  }
});

it("reads the package again after a wording choice, so an outdated attached résumé blocks confirming", async () => {
  const row = {
    index: 0, key: "k1", bullet_id: "bul_1", entry: "Sensor rig", based_on: "Built a rig", current: "Built a rig",
    in_version: true, conflict: false, proposed: "Built it", diff: [], evidence: [], unknown_evidence: [],
    no_evidence: false, pages_if_used: 1, decision: null as { choice: string } | null,
  };
  const review = {
    request_path: "requests/req_1", version_id: "ver_1", version: "Version 1", resume_name: "Hardware", section: "Projects",
    pages_now: 1, rows: [row],
  };
  let stale = false;
  renderApplication(
    {
      ...application, link: FORM_URL,
      requests: [{
        request_id: "req_1", artifact_type: "resume", created_at: "2026-12-02T00:00:00Z", response_status: "drafted",
        path: "requests/req_1", target: { kind: "studio-section", version_id: "ver_1" }, response_errors: [], artifacts: [],
      }],
    } as unknown as FullApplication,
    (path) => {
      if (path.startsWith("/api/studio/review")) return review;
      if (path.endsWith("/drafting")) return { ...scanned("Because."), resume_stale: stale };
      return undefined;
    },
  );
  const confirm = await screen.findByRole<HTMLButtonElement>("button", { name: /^Confirm/ });
  expect(confirm.disabled).toBe(false);
  expect(await screen.findByText("1 to review")).toBeTruthy();
  vi.spyOn(api, "chooseWording").mockImplementation(async () => {
    stale = true;
    return { ...review, rows: [{ ...row, decision: { choice: "use" } }] } as never;
  });
  fireEvent.click(screen.getByText("Suggested résumé wording"));
  fireEvent.click(screen.getByRole("button", { name: "Use" }));
  await waitFor(() => expect(confirm.disabled).toBe(true));
  expect(screen.getByText("All reviewed")).toBeTruthy();
  expect(screen.getByRole("group", { name: "Before you can confirm" }).textContent).toContain("no longer matches");
});

it("settles a preparation question answered in the package, listing it once", async () => {
  let answered = false;
  const question = {
    id: "q1", kind: "question", field_id: "why", label: "Why this role?", message: "Only you know.", resolved: false, resolution: null,
  };
  const job = () => ({
    job_id: "prep_1", application_id: APP, status: "waiting_for_student", progress: { done: 1, total: 2 }, steps: [],
    blockers: answered ? [] : [question], questions: answered ? [] : [question], suggestions: [], error: null, paused: null, resume: null,
    ai: null, links: { resume_version: null, resume_pdf: null, document: null, package_hash: null, answers: 0, unscanned: false },
    updated_at: "2026-12-02T00:00:00Z", cancel_requested: false,
  });
  renderApplication({ ...application, link: FORM_URL }, (path, init) => {
    if (path.endsWith("/drafting/edit") && init?.method === "POST") {
      answered = true;
      return scanned("Sensors.");
    }
    if (path.endsWith("/drafting")) return scanned(answered ? "Sensors." : "");
    if (path.endsWith("/preparation")) return { job: job(), auto_prepare: false, ai_connected: true };
    return undefined;
  });
  const blockers = await screen.findByRole("group", { name: "Before you can confirm" });
  expect(blockers.textContent).toContain("1 question above needs your answer first.");
  const answers = screen.getByRole("heading", { name: "Answers" }).closest("details") as HTMLDetailsElement;
  fireEvent.change(within(answers).getByRole("textbox"), { target: { value: "Sensors." } });
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: /^Confirm/ }).disabled).toBe(false));
  expect(screen.queryByRole("button", { name: "Submit answer" })).toBeNull();
});

it("leads with what was sent, folds the draft and leaves out the app's own files", async () => {
  const file = (name: string) => ({ ...application.submissions[0].files![0], name });
  const sent = {
    ...recorded("sub_0123456789ab", "Recorded A"), submitted_on: "2026-12-02",
    files: ["resume.pdf", "answers.md", "confirmed-package.json", "private-answers.bin"].map(file),
  };
  setup({ ...application, status: "submitted", submissions: [sent] });
  expect(await screen.findByText(/^You sent this application on /)).toBeTruthy();
  expect(screen.getByText("The draft you worked from").closest("details")!.open).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "See what you sent" }));
  expect(await screen.findByRole("button", { name: "Your answers" })).toBeTruthy();
  expect(screen.queryByText("confirmed-package.json")).toBeNull();
  expect(screen.queryByText("private-answers.bin")).toBeNull();
});

it("offers interview prep only once there is an interview", async () => {
  setup({ ...application, status: "interview" });
  expect(await screen.findByRole("button", { name: "Help me prepare" })).toBeTruthy();
  cleanup();
  setup();
  await screen.findByRole("tab", { name: "Apply" });
  expect(screen.queryByRole("button", { name: "Help me prepare" })).toBeNull();
});

it("adds a note with Enter", async () => {
  const { setStatus } = setup();
  await openTab("Details");
  const field = screen.getByLabelText<HTMLInputElement>("Add a note");
  fireEvent.change(field, { target: { value: "Two rounds." } });
  const save = screen.getByRole<HTMLButtonElement>("button", { name: "Add note" });
  expect([save.type, save.form]).toEqual(["submit", field.form]); // so Enter presses it
  fireEvent.click(save);
  await waitFor(() => expect(setStatus.mock.calls[0][1].note).toBe("Two rounds."));
});

it("saves a typed interview date once, when its year is whole", async () => {
  const { setStatus } = setup({ ...application, status: "interview" });
  const field = await screen.findByLabelText<HTMLInputElement>("Interview on");
  for (const value of ["0002-01-09", "0020-01-09", "0202-01-09", "2027-01-09"]) fireEvent.change(field, { target: { value } });
  await waitFor(() => expect(setStatus).toHaveBeenCalledTimes(1));
  expect(setStatus.mock.calls[0][1]).toMatchObject({ status: "interview", interview_on: "2027-01-09" });
});
