import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  api,
  type AssistantEditResult,
  type BulletEdit,
  type ChatConversation,
  type ChatTurn,
  type Preview,
  type Version,
} from "../api";
import Studio from "../pages/Studio";

vi.mock("./PdfPreview", () => ({
  default: ({ preview }: { preview: Preview }) => <div data-testid="pdf-preview" data-pdf={preview.pdf_base64} />,
}));

const bullet = (id: string, text: string) => ({
  id,
  text,
  library_text: text,
  override_text: null,
  variant_id: null,
  raw_typst: null,
  hidden: false,
  variants: [],
  evidence: [],
});

function makeVersion(a: string, b: string): Version {
  return {
    id: "ver_1",
    resume_id: "res_1",
    resume_name: "Synthetic résumé",
    archived: false,
    posting_text: "",
    name: "resume-2026-12-16",
    pinned: false,
    template: "jake",
    settings: { font_size: 10.5, spacing: 1, margin: 0.5 },
    header: { name: "Casey Example", contact: [] },
    skills: [],
    updated_at: "2026-12-16T00:00:00Z",
    used_by: [],
    versions: [{ id: "ver_1", name: "resume-2026-12-16", used_by: 0 }],
    sections: [
      {
        id: "sec_1",
        title: "Projects",
        kind: "project",
        hidden: false,
        entries: [
          {
            id: "ent_1",
            kind: "project",
            title: "Field Survey App",
            url: null,
            tech: "",
            details: "",
            subtitle: "",
            location: "",
            dates: "2026",
            note: "",
            contribution: "I wrote the sync service.",
            hidden: false,
            evidence: [],
            bullets: [bullet("bul_a", a), bullet("bul_b", b)],
          },
        ],
      },
    ],
  };
}

const preview = (tag: string): Preview => ({
  pages: 1,
  fill: 0.5,
  page_width: 612,
  page_height: 792,
  boxes: {},
  warnings: [],
  pdf_base64: tag,
});

const edit: BulletEdit = {
  id: "edit_1",
  version_id: "ver_1",
  bullet_id: "bul_b",
  action: "ask",
  label: "Ask",
  request: "Use the latest test results to make this more specific.",
  before_text: "Tested the sync service with volunteers.",
  after_text: "Tested sync on 50 devices; 47 synced within 30 seconds.",
  comment: "Added the measured result.",
  source: {
    id: "ev_1",
    title: "Test report · page 2",
    body: "…",
    source_path: "sources/projects/test-report.pdf",
    quote: "47 of 50 volunteer devices synced within 30 seconds.",
  },
  created_at: "2026-12-16T00:00:01Z",
  undone: false,
  can_undo: true,
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => (resolve = res));
  return { promise, resolve };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const emptyChat = (id = "ver_1"): ChatConversation => ({ version_id: id, protected: null, turns: [], can_undo: false });

describe("Studio assistant", () => {
  beforeEach(() => {
    vi.spyOn(api, "chat").mockImplementation((id) => Promise.resolve(emptyChat(id)));
  });

  it("edits only the requested bullet, shows its source, compares and undoes", async () => {
    const manual = "Built an offline form used by three field teams.";
    const start = makeVersion(manual, edit.before_text);
    const after = makeVersion(manual, edit.after_text);
    const versions = vi.spyOn(api, "version").mockResolvedValueOnce(start).mockResolvedValueOnce(after).mockResolvedValue(start);
    const previews = vi.spyOn(api, "preview").mockResolvedValueOnce(preview("PDF_BEFORE")).mockResolvedValue(preview("PDF_AFTER"));
    vi.spyOn(api, "applications").mockResolvedValue({ applications: [] } as unknown as Awaited<ReturnType<typeof api.applications>>);
    vi.spyOn(api, "requests").mockResolvedValue([]);
    vi.spyOn(api, "bulletEdits").mockResolvedValue([]);
    vi.spyOn(api, "projectSources").mockResolvedValue([
      { id: "ev_r", label: "Test report", path: "sources/projects/test-report.pdf", link: false, readable: true, reason: "", passages: 2 },
      { id: "ev_d", label: "Demo deck", path: "sources/projects/demo-deck.pptx", link: false, readable: true, reason: "", passages: 6 },
      { id: "ev_s", label: "Scanned poster", path: "sources/projects/scan.pdf", link: false, readable: false, reason: "No text could be read.", passages: 0 },
    ]);
    const pending = deferred<AssistantEditResult>();
    const ask = vi.spyOn(api, "assistantEdit").mockReturnValue(pending.promise);
    const undo = vi.spyOn(api, "undoEdit").mockResolvedValue({ edit: { ...edit, undone: true, can_undo: false }, version: start });

    render(
      <MemoryRouter initialEntries={["/resumes/ver_1"]}>
        <Routes>
          <Route path="/resumes/:versionId" element={<Studio />} />
        </Routes>
      </MemoryRouter>,
    );
    expect((await screen.findByTestId("pdf-preview")).getAttribute("data-pdf")).toBe("PDF_BEFORE");
    expect(screen.queryByRole("tab", { name: "Agent handoff" })).toBeNull();

    fireEvent.click(document.querySelector('[data-bullet="bul_b"]')!);
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    const chips = await screen.findByLabelText("What the assistant will use");
    await within(chips).findByText(/Source: Test report/);
    expect(within(chips).getByText(/Bullet: “Tested the sync service/)).toBeTruthy();
    expect(within(chips).getByText(/Résumé: Synthetic résumé/)).toBeTruthy();
    fireEvent.click(within(chips).getByRole("button", { name: "Remove Source: Demo deck" }));
    expect(within(chips).queryByText(/Demo deck/)).toBeNull();
    expect(screen.getByText(/Not readable/)).toBeTruthy();

    fireEvent.change(screen.getByPlaceholderText(/latest test results/), { target: { value: edit.request } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(ask).toHaveBeenCalledWith("ver_1", "bul_b", {
      action: "ask",
      request: edit.request,
      base_text: edit.before_text,
      sources: ["ev_r", "ev_s"],
      application_id: null,
      use_role: false,
    });

    // Selecting another bullet while the request runs doesn't retarget it.
    fireEvent.click(document.querySelector('[data-bullet="bul_a"]')!);
    expect(screen.getByText(/Working on “Tested the sync service/)).toBeTruthy();
    pending.resolve({ status: "applied", message: edit.comment, edit, unreadable: [{ id: "ev_s", label: "Scanned poster", reason: "No text could be read." }] });

    await screen.findByText(/For “Tested the sync service/);
    expect(screen.getByText("Test report · page 2")).toBeTruthy();
    expect(screen.getByText(/Scanned poster: No text could be read/)).toBeTruthy();
    await waitFor(() => expect(screen.getByTestId("pdf-preview").getAttribute("data-pdf")).toBe("PDF_AFTER"));
    expect(versions).toHaveBeenCalledTimes(2);
    expect(previews).toHaveBeenCalledTimes(2);
    expect(document.querySelector('[data-bullet="bul_a"]')!.textContent).toContain(manual);
    expect(document.querySelector('[data-bullet="bul_b"]')!.textContent).toContain(edit.after_text);
    expect(ask).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Compare" }));
    expect(screen.getByText("Before")).toBeTruthy();
    expect(screen.getByText("After")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await screen.findByText("Undone");
    expect(undo).toHaveBeenCalledWith("edit_1");
    await waitFor(() => expect(versions).toHaveBeenCalledTimes(3));
  });

  it("shows the latest undoable edit after a reload, with Compare and Undo", async () => {
    const after = makeVersion("Built an offline form.", edit.after_text);
    vi.spyOn(api, "version").mockResolvedValue(after);
    vi.spyOn(api, "preview").mockResolvedValue(preview("PDF"));
    vi.spyOn(api, "applications").mockResolvedValue({ applications: [] } as unknown as Awaited<ReturnType<typeof api.applications>>);
    vi.spyOn(api, "requests").mockResolvedValue([]);
    vi.spyOn(api, "projectSources").mockResolvedValue([]);
    const history = vi.spyOn(api, "bulletEdits").mockResolvedValue([edit]);
    const undo = vi.spyOn(api, "undoEdit").mockResolvedValue({ edit: { ...edit, undone: true, can_undo: false }, version: after });

    render(
      <MemoryRouter initialEntries={["/resumes/ver_1"]}>
        <Routes>
          <Route path="/resumes/:versionId" element={<Studio />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId("pdf-preview");
    fireEvent.click(document.querySelector('[data-bullet="bul_b"]')!);
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    await screen.findByText(/Latest assistant edit \(Ask\)/);
    expect(history).toHaveBeenCalledWith("ver_1", "bul_b");
    expect(screen.getByText("Test report · page 2")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Compare" }));
    expect(screen.getByText("Before")).toBeTruthy();
    expect(screen.getByText(edit.before_text)).toBeTruthy();
    history.mockResolvedValue([{ ...edit, undone: true, can_undo: false }]);
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(undo).toHaveBeenCalledWith("edit_1"));
    await waitFor(() => expect(screen.queryByText(/Latest assistant edit/)).toBeNull());
  });

  it("ignores a late source list for a previously selected project", async () => {
    const start = makeVersion("Built an offline form.", edit.before_text);
    start.sections[0].entries.push({
      ...start.sections[0].entries[0],
      id: "ent_2",
      title: "Weather Station",
      bullets: [bullet("bul_c", "Logged temperature every minute.")],
    });
    vi.spyOn(api, "version").mockResolvedValue(start);
    vi.spyOn(api, "preview").mockResolvedValue(preview("PDF"));
    vi.spyOn(api, "applications").mockResolvedValue({ applications: [] } as unknown as Awaited<ReturnType<typeof api.applications>>);
    vi.spyOn(api, "requests").mockResolvedValue([]);
    vi.spyOn(api, "bulletEdits").mockResolvedValue([]);
    const first = deferred<Awaited<ReturnType<typeof api.projectSources>>>();
    const source = (id: string, label: string) => ({ id, label, path: `sources/${id}.pdf`, link: false, readable: true, reason: "", passages: 1 });
    vi.spyOn(api, "projectSources").mockImplementation((entry) =>
      entry === "ent_1" ? first.promise : Promise.resolve([source("ev_w", "Station log")]),
    );

    render(
      <MemoryRouter initialEntries={["/resumes/ver_1"]}>
        <Routes>
          <Route path="/resumes/:versionId" element={<Studio />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByTestId("pdf-preview");
    fireEvent.click(document.querySelector('[data-bullet="bul_b"]')!);
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    await screen.findByLabelText("What the assistant will use");
    fireEvent.click(document.querySelector('[data-bullet="bul_c"]')!);
    const chips = screen.getByLabelText("What the assistant will use");
    await within(chips).findByText(/Source: Station log/);
    first.resolve([source("ev_r", "Test report")]);
    await new Promise((done) => setTimeout(done, 0));
    expect(within(chips).queryByText(/Test report/)).toBeNull();
    expect(within(chips).getByText(/Source: Station log/)).toBeTruthy();
  });
});

const SHORT = "Tested sync on 50 devices.";

function chatTurn(status: "applied" | "undone"): ChatTurn {
  return {
    id: "turn_1",
    created_at: "2026-12-16T00:00:02Z",
    request: "Shorten the Field Survey App bullets",
    reply: "I shortened the testing bullet; the scheduler figure isn't in your material, so I left it.",
    notes: [],
    changes: [
      {
        id: "chg_1",
        op: "rewrite",
        target: "bul_b",
        label: "Field Survey App: Tested the sync service with volunteers.",
        before: "Tested the sync service with volunteers.",
        after: SHORT,
        why: "Shorter.",
        sources: [],
        status,
        reason: "",
      },
      {
        id: "chg_2",
        op: "rewrite",
        target: "bul_a",
        label: "Field Survey App: Built an offline form.",
        before: "Built an offline form.",
        after: null,
        why: "",
        sources: [],
        status: "not_applied",
        reason: "The wording adds a figure (90) that isn't in your résumé library, approved project evidence or profile, so it was not applied.",
      },
    ],
    can_undo: status === "applied",
  };
}

function renderStudio(path = "/resumes/ver_1") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/resumes/:versionId" element={<Studio />} />
      </Routes>
    </MemoryRouter>,
  );
}

function quietStudio() {
  vi.spyOn(api, "applications").mockResolvedValue({ applications: [] } as unknown as Awaited<ReturnType<typeof api.applications>>);
  vi.spyOn(api, "requests").mockResolvedValue([]);
  vi.spyOn(api, "bulletEdits").mockResolvedValue([]);
  vi.spyOn(api, "projectSources").mockResolvedValue([]);
}

describe("Assistant conversation", () => {
  it("applies a turn at once, refreshes the preview, logs each change and undoes the turn or everything", async () => {
    quietStudio();
    const start = makeVersion("Built an offline form.", "Tested the sync service with volunteers.");
    const after = makeVersion("Built an offline form.", SHORT);
    const versions = vi.spyOn(api, "version").mockResolvedValueOnce(start).mockResolvedValueOnce(after).mockResolvedValue(start);
    const previews = vi.spyOn(api, "preview").mockResolvedValueOnce(preview("PDF_BEFORE")).mockResolvedValue(preview("PDF_AFTER"));
    vi.spyOn(api, "chat").mockResolvedValue(emptyChat());
    const applied = chatTurn("applied");
    const send = vi.spyOn(api, "chatTurn").mockResolvedValue({
      version_id: "ver_1",
      turn: applied,
      conversation: { version_id: "ver_1", protected: null, turns: [applied], can_undo: true },
      version: after,
    });
    const undone = chatTurn("undone");
    const undo = vi.spyOn(api, "chatUndo").mockResolvedValue({
      undone: ["chg_1"],
      skipped: [],
      conversation: { version_id: "ver_1", protected: null, turns: [undone], can_undo: false },
      version: start,
    });

    renderStudio();
    await screen.findByTestId("pdf-preview");
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    const box = await screen.findByLabelText("Message the assistant");
    fireEvent.change(box, { target: { value: "Shorten the Field Survey App bullets" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(send).toHaveBeenCalledWith("ver_1", {
      message: "Shorten the Field Survey App bullets",
      application_id: null,
      use_role: false,
    });

    // No accept step: the version and its preview reload as soon as the turn returns.
    await waitFor(() => expect(screen.getByTestId("pdf-preview").getAttribute("data-pdf")).toBe("PDF_AFTER"));
    expect(versions).toHaveBeenCalledTimes(2);
    expect(previews).toHaveBeenCalledTimes(2);
    expect(document.querySelector('[data-bullet="bul_b"]')!.textContent).toContain(SHORT);
    const log = screen.getByLabelText("Changes in this turn");
    expect(within(log).getByText("Applied")).toBeTruthy();
    expect(within(log).getByLabelText("New wording").textContent).toContain(SHORT);
    expect(within(log).getByText("Not applied")).toBeTruthy();
    expect(within(log).getByText(/adds a figure \(90\)/)).toBeTruthy();
    expect(screen.getByText(/I shortened the testing bullet/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Undo this turn" }));
    await screen.findByText("Undid 1 change(s).");
    expect(undo).toHaveBeenCalledWith("ver_1", "turn_1");
    await waitFor(() => expect(versions).toHaveBeenCalledTimes(3));
    expect(screen.queryByRole("button", { name: "Undo this turn" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Undo all" })).toBeNull();
    expect(within(screen.getByLabelText("Changes in this turn")).getByText("Undone")).toBeTruthy();
  });

  it("undoes the whole conversation with Undo all", async () => {
    quietStudio();
    vi.spyOn(api, "version").mockResolvedValue(makeVersion("Built an offline form.", SHORT));
    vi.spyOn(api, "preview").mockResolvedValue(preview("PDF"));
    const applied = chatTurn("applied");
    vi.spyOn(api, "chat").mockResolvedValue({ version_id: "ver_1", protected: null, turns: [applied], can_undo: true });
    const undo = vi.spyOn(api, "chatUndo").mockResolvedValue({
      undone: ["chg_1"],
      skipped: ["chg_9"],
      conversation: { version_id: "ver_1", protected: null, turns: [chatTurn("undone")], can_undo: false },
      version: makeVersion("Built an offline form.", "Tested the sync service with volunteers."),
    });
    renderStudio();
    await screen.findByTestId("pdf-preview");
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    fireEvent.click(await screen.findByRole("button", { name: "Undo all" }));
    await screen.findByText("Undid 1 change(s). 1 kept because you edited them since.");
    expect(undo).toHaveBeenCalledWith("ver_1", null);
  });

  it("logs library items the assistant added, with how many bullets came along", async () => {
    quietStudio();
    vi.spyOn(api, "version").mockResolvedValue(makeVersion("Built an offline form.", SHORT));
    vi.spyOn(api, "preview").mockResolvedValue(preview("PDF"));
    const base = chatTurn("applied");
    const added: ChatTurn = {
      ...base,
      request: "Make room for another project",
      changes: [
        { ...base.changes[0], id: "chg_3", op: "add", target: "ent_m", label: "Modular synth playground", before: null, after: 2 },
        { ...base.changes[0], id: "chg_4", op: "add", target: "bul_x", label: "Field Survey App: Packaged the app.", before: null, after: "Packaged the app." },
      ],
    };
    vi.spyOn(api, "chat").mockResolvedValue({ version_id: "ver_1", protected: null, turns: [added], can_undo: true });
    renderStudio();
    await screen.findByTestId("pdf-preview");
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    const log = await screen.findByLabelText("Changes in this turn");
    expect(log.textContent).toContain("Add Modular synth playground with 2 bullets from your library");
    expect(log.textContent).toContain("Add Field Survey App: Packaged the app. from your library");
  });

  it("opens the working version the assistant made from a pinned one, on the Assistant tab", async () => {
    quietStudio();
    const pinned = { ...makeVersion("Built an offline form.", "Tested the sync service with volunteers."), pinned: true };
    const working = {
      ...makeVersion("Built an offline form.", SHORT),
      id: "ver_2",
      name: "resume-2026-12-16-2",
      versions: [
        { id: "ver_1", name: "resume-2026-12-16", used_by: 0 },
        { id: "ver_2", name: "resume-2026-12-16-2", used_by: 0 },
      ],
    };
    vi.spyOn(api, "version").mockImplementation((id) => Promise.resolve(id === "ver_2" ? working : pinned));
    vi.spyOn(api, "preview").mockResolvedValue(preview("PDF"));
    const turn = { ...chatTurn("applied"), notes: ["resume-2026-12-16 is pinned as a starting point, so it stays as it is."] };
    vi.spyOn(api, "chat").mockImplementation((id) =>
      Promise.resolve(
        id === "ver_2"
          ? { version_id: "ver_2", protected: null, turns: [turn], can_undo: true }
          : { ...emptyChat(), protected: "pinned" },
      ),
    );
    vi.spyOn(api, "chatTurn").mockResolvedValue({
      version_id: "ver_2",
      turn,
      conversation: { version_id: "ver_2", protected: null, turns: [turn], can_undo: true },
      version: working,
    });
    renderStudio();
    await screen.findByTestId("pdf-preview");
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    await screen.findByText(/pinned as a starting point, so it stays as it is\. The assistant's first change/);
    fireEvent.change(screen.getByLabelText("Message the assistant"), { target: { value: "Shorten it" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect((screen.getByLabelText("Resume version") as HTMLSelectElement).value).toBe("ver_2"));
    expect(screen.getByRole("tab", { name: "Assistant" }).getAttribute("aria-selected")).toBe("true");
    expect(await screen.findByText(/pinned as a starting point, so it stays as it is\.$/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo this turn" })).toBeTruthy();
  });

  it("keeps the message and shows the reason when a turn can't run", async () => {
    quietStudio();
    vi.spyOn(api, "version").mockResolvedValue(makeVersion("Built an offline form.", "Tested."));
    vi.spyOn(api, "preview").mockResolvedValue(preview("PDF"));
    vi.spyOn(api, "chatTurn").mockRejectedValue(new Error("Connect AI in Assistant to edit with it."));
    renderStudio();
    await screen.findByTestId("pdf-preview");
    fireEvent.click(screen.getByRole("tab", { name: "Assistant" }));
    const box = await screen.findByLabelText("Message the assistant");
    fireEvent.change(box, { target: { value: "Tailor this to the posting" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByText("Connect AI in Assistant to edit with it.");
    expect((box as HTMLTextAreaElement).value).toBe("Tailor this to the posting");
  });
});
