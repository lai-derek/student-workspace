import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Preview, type Version } from "../api";
import Studio from "./Studio";

vi.mock("../studio/PdfPreview", () => ({
  default: ({ preview }: { preview: Preview }) => (
    <div data-testid="pdf-preview" data-pdf={preview.pdf_base64}>
      Preview {preview.pdf_base64}
    </div>
  ),
}));

function makeVersion(overrides: Partial<Version> = {}): Version {
  return {
    id: "ver_1",
    resume_id: "res_1",
    resume_name: "Acme",
    archived: false,
    posting_text: "",
    name: "resume-2026-12-01",
    pinned: false,
    template: "jake",
    settings: { font_size: 10.5, spacing: 1.0, margin: 0.5 },
    header: { name: "Alex Rivera", contact: [{ text: "alex@example.edu", url: "mailto:alex@example.edu" }] },
    skills: [{ label: "Languages", value: "Python, TypeScript" }],
    updated_at: "2026-12-01T00:00:00+00:00",
    used_by: [],
    versions: [
      { id: "ver_1", name: "resume-2026-12-01", used_by: 0 },
      { id: "ver_2", name: "resume-2026-12-02", used_by: 0 },
    ],
    sections: [
      {
        id: "sec_edu",
        title: "Education",
        kind: "education",
        hidden: false,
        entries: [
          {
            id: "ent_edu",
            kind: "education",
            title: "Old College",
            url: null,
            tech: "",
            details: "",
            subtitle: "B.S. Computer Science",
            location: "Los Angeles, CA",
            dates: "2026",
            note: "",
            hidden: false,
            evidence: [],
            bullets: [
              {
                id: "bul_1",
                text: "Built a fast cache",
                library_text: "Built a fast cache",
                override_text: null,
                variant_id: null,
                raw_typst: null,
                hidden: false,
                variants: [],
                evidence: [],
              },
              {
                id: "bul_2",
                text: "Second bullet",
                library_text: "Second bullet",
                override_text: null,
                variant_id: null,
                raw_typst: null,
                hidden: false,
                variants: [],
                evidence: [],
              },
            ],
          },
        ],
      },
    ],
    ...overrides,
  };
}

function makePreview(pdfTag: string, pages = 1): Preview {
  return {
    pages,
    fill: 0.5,
    page_width: 612,
    page_height: 792,
    boxes: {},
    warnings: [],
    pdf_base64: pdfTag,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function renderStudio(initialPath = "/resumes/ver_1") {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/resumes/:versionId" element={<Studio />} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Studio", () => {
  it("refreshes the preview after every save even when updated_at is unchanged", async () => {
    const initial = makeVersion();
    const updated = makeVersion({
      // Simulate a shared entry edit where updated_at happens to be identical.
      updated_at: initial.updated_at,
      sections: [
        {
          ...initial.sections[0],
          entries: [{ ...initial.sections[0].entries[0], title: "New College" }],
        },
      ],
    });
    vi.spyOn(api, "version").mockResolvedValue(initial);
    const previewSpy = vi
      .spyOn(api, "preview")
      .mockResolvedValueOnce(makePreview("PDF_OLD"))
      .mockResolvedValueOnce(makePreview("PDF_NEW"));
    vi.spyOn(api, "updateEntry").mockResolvedValue(updated);

    renderStudio();

    expect((await screen.findByTestId("pdf-preview")).getAttribute("data-pdf")).toBe("PDF_OLD");
    const entryRow = document.querySelector('[data-entry="ent_edu"]')!;
    fireEvent.click(within(entryRow as HTMLElement).getAllByRole("button", { name: /^Edit/ })[0]);
    const titleInput = screen.getByLabelText("School") as HTMLInputElement;
    fireEvent.change(titleInput, { target: { value: "New College" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.getByTestId("pdf-preview").getAttribute("data-pdf")).toBe("PDF_NEW"));
    expect(previewSpy).toHaveBeenCalledTimes(2);
    expect(screen.getByText("New College")).toBeTruthy();
  });

  it("ignores out-of-order preview and version responses during rapid edits and version switches", async () => {
    const v1 = makeVersion({ id: "ver_1" });
    const v1Edit1 = makeVersion({ id: "ver_1", template: "classic" });
    const v1Edit2 = makeVersion({ id: "ver_1", template: "modern" });
    const v2 = makeVersion({ id: "ver_2", name: "resume-2026-12-02" });

    const p1 = deferred<Preview>();
    const p2 = deferred<Preview>();
    const p3 = deferred<Preview>();
    const pv2 = deferred<Preview>();

    vi.spyOn(api, "version").mockImplementation(async (id) => (id === "ver_2" ? v2 : v1));
    vi.spyOn(api, "setTemplate")
      .mockResolvedValueOnce(v1Edit1)
      .mockResolvedValueOnce(v1Edit2);
    vi.spyOn(api, "preview")
      .mockImplementationOnce(() => p1.promise)
      .mockImplementationOnce(() => p2.promise)
      .mockImplementationOnce(() => p3.promise)
      .mockImplementationOnce(() => pv2.promise);

    renderStudio();
    fireEvent.click(await screen.findByRole("button", { name: "Layout" }));
    p1.resolve(makePreview("PDF_INITIAL"));
    expect((await screen.findByTestId("pdf-preview")).getAttribute("data-pdf")).toBe("PDF_INITIAL");

    // Rapid edits: p2 starts, then p3 starts before p2 finishes; p2 resolves AFTER p3.
    fireEvent.change(screen.getByLabelText("Template"), { target: { value: "classic" } });
    await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(2));
    fireEvent.change(screen.getByLabelText("Template"), { target: { value: "modern" } });
    await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(3));

    p3.resolve(makePreview("PDF_LATEST_EDIT"));
    await waitFor(() => expect(screen.getByTestId("pdf-preview").getAttribute("data-pdf")).toBe("PDF_LATEST_EDIT"));
    p2.resolve(makePreview("PDF_STALE_EDIT"));
    await waitFor(() => expect(screen.getByTestId("pdf-preview").getAttribute("data-pdf")).toBe("PDF_LATEST_EDIT"));

    // Switch versions while a request is in flight: stale ver_1 preview must not overwrite ver_2.
    fireEvent.change(screen.getByLabelText("Résumé version"), { target: { value: "ver_2" } });
    await waitFor(() => expect(api.preview).toHaveBeenCalledWith("ver_2", expect.any(AbortSignal)));
    pv2.resolve(makePreview("PDF_VER_2"));
    await waitFor(() => expect(screen.getByTestId("pdf-preview").getAttribute("data-pdf")).toBe("PDF_VER_2"));
  });

  it("hides stale PDF on render failure and offers a working retry button", async () => {
    const v1 = makeVersion();
    const v1Updated = makeVersion({ template: "modern" });
    vi.spyOn(api, "version").mockResolvedValue(v1);
    vi.spyOn(api, "setTemplate").mockResolvedValue(v1Updated);
    vi.spyOn(api, "preview")
      .mockResolvedValueOnce(makePreview("PDF_V1"))
      .mockRejectedValueOnce(new Error("typesetting failed"))
      .mockResolvedValueOnce(makePreview("PDF_RECOVERED"));

    renderStudio();
    expect((await screen.findByTestId("pdf-preview")).getAttribute("data-pdf")).toBe("PDF_V1");

    fireEvent.click(screen.getByRole("button", { name: "Layout" }));
    fireEvent.change(screen.getByLabelText("Template"), { target: { value: "modern" } });
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("typesetting failed");
    expect(screen.queryByTestId("pdf-preview")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retry preview" }));
    await waitFor(() => expect(screen.getByTestId("pdf-preview").getAttribute("data-pdf")).toBe("PDF_RECOVERED"));
  });

  it("preserves existing editing controls and keeps selection, unsaved draft, and visibility across panel switches", async () => {
    const initial = makeVersion();
    const hiddenVersion = makeVersion({
      sections: [
        {
          ...initial.sections[0],
          entries: [
            {
              ...initial.sections[0].entries[0],
              bullets: [
                initial.sections[0].entries[0].bullets[0],
                { ...initial.sections[0].entries[0].bullets[1], hidden: true },
              ],
            },
          ],
        },
      ],
    });

    vi.spyOn(api, "version").mockResolvedValue(initial);
    vi.spyOn(api, "preview").mockResolvedValue(makePreview("PDF_1"));
    vi.spyOn(api, "hide").mockResolvedValue(hiddenVersion);
    vi.spyOn(api, "checks").mockResolvedValue({
      parse: { result: "ok", pages: 1, findings: [] },
      keywords: { covered: 0, missing: 0, terms: [] },
    });
    vi.spyOn(api, "applications").mockResolvedValue({
      applications: [],
      problems: [],
      duplicates: [],
      folders: [],
      statuses: [],
    });

    renderStudio();
    await screen.findByTestId("pdf-preview");

    // Edit is the first view with reorder, hide/show, direct editing, adjacent preview, and Header & skills panel.
    const editTab = screen.getByRole("tab", { name: "Edit" });
    expect(editTab.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: "Contact & skills" })).toBeTruthy();

    // Hide bul_2 (visibility choice).
    const bul2Row = document.querySelector('[data-bullet="bul_2"]')!;
    fireEvent.click(within(bul2Row as HTMLElement).getByRole("button", { name: "Hide" }));
    await waitFor(() => expect(document.querySelector('[data-bullet="bul_2"]')?.classList.contains("hidden-item")).toBe(true));

    // Select bul_1, open its inline editor, and type an unsaved draft.
    const bul1Row = document.querySelector('[data-bullet="bul_1"]')!;
    fireEvent.click(bul1Row);
    expect(bul1Row.classList.contains("selected")).toBe(true);
    fireEvent.doubleClick(bul1Row.querySelector(".bullet-text")!);
    const box = screen.getByLabelText("Bullet text") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "Unsaved bullet draft" } });

    // Switch to Header & skills, enter an unsaved header draft, visit Screening checks, then return to Edit.
    fireEvent.click(screen.getByRole("tab", { name: "Contact & skills" }));
    const nameInput = screen.getByLabelText("Name") as HTMLInputElement;
    fireEvent.change(nameInput, { target: { value: "Unsaved Header Name" } });

    fireEvent.click(screen.getByRole("tab", { name: "Checks" }));
    fireEvent.click(screen.getByRole("tab", { name: "Edit" }));

    expect((screen.getByLabelText("Bullet text") as HTMLTextAreaElement).value).toBe("Unsaved bullet draft");
    expect(document.querySelector('[data-bullet="bul_1"]')?.classList.contains("selected")).toBe(true);
    expect(document.querySelector('[data-bullet="bul_2"]')?.classList.contains("hidden-item")).toBe(true);
    expect(within(document.querySelector<HTMLElement>('[data-bullet="bul_2"]')!).getByRole("button", { name: "Show" })).toBeTruthy();

    // Switching back to Header & skills also preserves its unsaved draft.
    fireEvent.click(screen.getByRole("tab", { name: "Contact & skills" }));
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Unsaved Header Name");
  });

  it("saves contact and skills together, and shows what changed elsewhere", async () => {
    const initial = makeVersion();
    vi.spyOn(api, "version").mockResolvedValue(initial);
    vi.spyOn(api, "preview").mockResolvedValue(makePreview("PDF_1"));
    const saveHeader = vi.spyOn(api, "setHeader");
    const skills = [{ label: "Languages", value: "Python, Rust" }];
    const saveSkills = vi.spyOn(api, "setSkills").mockResolvedValue(makeVersion({ skills }));
    renderStudio();
    await screen.findByTestId("pdf-preview");
    fireEvent.click(screen.getByRole("tab", { name: "Contact & skills" }));
    const save = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save().disabled).toBe(true);
    fireEvent.change(screen.getByDisplayValue("Python, TypeScript"), { target: { value: "Python, Rust" } });
    fireEvent.click(screen.getByRole("button", { name: "+ Contact item" })); // left empty, so it isn't saved
    fireEvent.click(save());
    await waitFor(() => expect(saveSkills).toHaveBeenCalledWith(initial.id, skills));
    expect(saveHeader).not.toHaveBeenCalled();
    // The saved version replaces the form, so an old value can't be saved over it later.
    await waitFor(() => expect(screen.queryByPlaceholderText("Email, phone or website")).toHaveProperty("value", "alex@example.edu"));
    expect(save().disabled).toBe(true);
  });

  it("labels the template options Technical, Classic (Harvard-style) and Modern", async () => {
    const initial = makeVersion();
    vi.spyOn(api, "version").mockResolvedValue(initial);
    vi.spyOn(api, "preview").mockResolvedValue(makePreview("PDF_1"));

    renderStudio();
    fireEvent.click(await screen.findByRole("button", { name: "Layout" }));
    const templateSelect = screen.getByLabelText("Template") as HTMLSelectElement;
    expect(Array.from(templateSelect.options).map((option) => option.textContent)).toEqual([
      "Technical",
      "Classic (Harvard-style)",
      "Modern",
    ]);
    expect(templateSelect.value).toBe("jake");
  });

  it("makes a version a starting point from its menu", async () => {
    vi.spyOn(api, "version").mockResolvedValue(makeVersion());
    vi.spyOn(api, "preview").mockResolvedValue(makePreview("PDF_1"));
    const pin = vi.spyOn(api, "setPinned").mockResolvedValue(makeVersion({ pinned: true }));

    renderStudio();
    const button = await screen.findByRole("button", { name: "Use as a starting point for AI" });
    fireEvent.click(button);
    await waitFor(() => expect(pin).toHaveBeenCalledWith("ver_1", true));
    expect(await screen.findByRole("button", { name: "Stop using as a starting point" })).toBeTruthy();
  });
});
