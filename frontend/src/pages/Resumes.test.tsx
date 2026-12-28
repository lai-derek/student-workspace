import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { api, ApiError } from "../api";
import { saveFile } from "../download";
import { profileFacts } from "../profileFacts";
import Resumes from "./Resumes";

vi.mock("../download", () => ({ saveFile: vi.fn(async () => undefined) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("lists pinned versions first without moving them ahead of the latest version in the resume list", async () => {
  const current = { id: "latest", name: "Latest", template: "jake", updated_at: "", pinned: false, used_by: [] };
  vi.spyOn(api, "resumes").mockResolvedValue([
    {
      id: "example",
      name: "example",
      archived: false,
      created_at: "",
      updated_at: "",
      versions: [current, { ...current, id: "older", name: "Earlier", pinned: true }],
    },
  ]);
  render(<MemoryRouter><Resumes /></MemoryRouter>);

  expect((await screen.findByRole("link", { name: "example" })).getAttribute("href")).toBe("/resumes/latest");
  fireEvent.click(screen.getByRole("button", { name: "New résumé" }));
  const startSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: "Start from" });
  expect(Array.from(startSelect.options).map((option) => option.textContent)).toEqual([
    "Blank résumé",
    "Copy an existing résumé",
    "Import a LaTeX résumé",
  ]);
  expect(screen.queryByText(/Jake/)).toBeNull();
  const templateSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: "Template" });
  expect(Array.from(templateSelect.options).map((option) => option.textContent)).toEqual([
    "Technical",
    "Classic (Harvard-style)",
    "Modern",
  ]);
  fireEvent.change(startSelect, { target: { value: "copy" } });

  const groups = screen.getAllByRole("group").filter((group) => group.tagName === "OPTGROUP");
  expect(groups.map((group) => group.getAttribute("label"))).toEqual(["Starting points", "Other résumés"]);
  expect(groups[0].textContent).toBe("example · Earlier");
  expect(groups[1].textContent).toBe("example · Latest");
});

it("downloads the latest version as a PDF named for that version from the library", async () => {
  const current = { id: "latest", name: "Version 2", template: "jake", updated_at: "", pinned: false, used_by: [] };
  vi.spyOn(api, "resumes").mockResolvedValue([
    {
      id: "example",
      name: "Lab",
      archived: false,
      created_at: "",
      updated_at: "",
      versions: [current],
    },
  ]);
  render(<MemoryRouter><Resumes /></MemoryRouter>);

  fireEvent.click(await screen.findByRole("button", { name: "Download PDF" }));
  expect(saveFile).toHaveBeenCalledWith("/api/studio/versions/latest/download/pdf", "Lab Version 2.pdf");
});

// Opened from an application that needs a starting résumé: choosing a row selects it and returns.
function pickerSetup(search = "?pick=app_1&job=prep_0123456789abcdef", pinned = false) {
  const version = { id: "ver_1", name: "Version 1", template: "jake", updated_at: "", pinned, used_by: [] };
  vi.spyOn(api, "resumes").mockResolvedValue([
    {
      id: "res_1",
      name: "Hardware",
      archived: false,
      created_at: "",
      updated_at: "",
      versions: [version, { ...version, id: "ver_0", name: "Version 0", pinned: false }],
    },
  ]);
  const setPinned = vi.spyOn(api, "setPinned").mockResolvedValue({} as never);
  const choose = vi.spyOn(api, "choosePreparationResume").mockResolvedValue({ job: null } as never);
  render(
    <MemoryRouter initialEntries={["/resumes" + search]}>
      <Routes>
        <Route path="/resumes" element={<Resumes />} />
        <Route path="/resumes/:versionId" element={<div>Studio opened</div>} />
        <Route path="/applications/:applicationId" element={<div>Application page</div>} />
      </Routes>
    </MemoryRouter>,
  );
  return { setPinned, choose };
}

it("selects a résumé for the application and returns to it instead of opening it in Studio", async () => {
  const { setPinned, choose } = pickerSetup();
  // The name is plain text here: clicking it must not open the résumé. Opening is a separate, secondary link.
  expect(await screen.findByRole("heading", { name: "Choose a résumé" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Hardware" })).toBeNull();
  expect(screen.getByRole("link", { name: "Open in Studio" }).getAttribute("href")).toBe("/resumes/ver_1");

  const use = screen.getByRole("button", { name: "Use Hardware" });
  expect(use.className).not.toContain("btn-small"); // a normal-size button
  fireEvent.click(use);

  expect(await screen.findByText("Application page")).toBeTruthy();
  expect(screen.queryByText("Studio opened")).toBeNull();
  expect(setPinned).toHaveBeenCalledWith("ver_1", true);
  expect(choose).toHaveBeenCalledWith("app_1", "ver_1", "prep_0123456789abcdef");
});

it("does not pin again when the chosen version already is a starting point", async () => {
  const { setPinned, choose } = pickerSetup("?pick=app_1&job=prep_0123456789abcdef", true);
  fireEvent.click(await screen.findByRole("button", { name: "Use Hardware" }));
  expect(await screen.findByText("Application page")).toBeTruthy();
  expect(setPinned).not.toHaveBeenCalled();
  expect(choose).toHaveBeenCalledTimes(1);
});

it("uses the version picked in the row", async () => {
  const { setPinned, choose } = pickerSetup();
  fireEvent.change(await screen.findByRole("combobox", { name: "Version of Hardware" }), { target: { value: "ver_0" } });
  fireEvent.click(screen.getByRole("button", { name: "Use Hardware" }));
  expect(await screen.findByText("Application page")).toBeTruthy();
  expect(setPinned).toHaveBeenCalledWith("ver_0", true);
  expect(choose).toHaveBeenCalledWith("app_1", "ver_0", "prep_0123456789abcdef");
});

it("only pins and returns when no preparation job is named", async () => {
  const { setPinned, choose } = pickerSetup("?pick=app_1");
  fireEvent.click(await screen.findByRole("button", { name: "Use Hardware" }));
  expect(await screen.findByText("Application page")).toBeTruthy();
  expect(setPinned).toHaveBeenCalledWith("ver_1", true);
  expect(choose).not.toHaveBeenCalled();
});

it("stays on the list and says so when the preparation changed meanwhile", async () => {
  const { choose } = pickerSetup();
  choose.mockRejectedValue(new ApiError(409, "This preparation was replaced."));
  fireEvent.click(await screen.findByRole("button", { name: "Use Hardware" }));
  expect(await screen.findByText(/This preparation changed/)).toBeTruthy();
  expect(screen.queryByText("Application page")).toBeNull();
});

it("opens a résumé from its name when the list is not picking for an application", async () => {
  pickerSetup("");
  expect((await screen.findByRole("link", { name: "Hardware" })).getAttribute("href")).toBe("/resumes/ver_1");
  expect(screen.queryByRole("button", { name: "Use Hardware" })).toBeNull();
});

it("draws the New resume form and the preview frame from theme colors, leaving only the page white", async () => {
  // Vitest stubs CSS imports, so read the stylesheet from disk.
  const fs = (await import(/* @vite-ignore */ "node:" + "fs")) as { readFileSync(path: string, encoding: "utf8"): string };
  // Tests run from frontend/.
  const css = fs.readFileSync("src/styles.css", "utf8");
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  render(<MemoryRouter><Resumes /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "New résumé" }));
  // Typing goes into the name, and Enter creates instead of pressing Cancel.
  expect(document.activeElement).toBe(screen.getByRole("textbox", { name: /^Résumé name/ }));
  const form = screen.getByRole("form", { name: "New résumé" });
  // No fixed light background: the inset panel takes the theme's surface.
  expect(form.getAttribute("style")).toBeNull();
  expect(form.classList.contains("card-inset")).toBe(true);
  const rule = (selector: string) => {
    const found = [...css.matchAll(new RegExp(`(?:^|\\n)${selector.replace(".", "\\.")} \\{([^}]*)\\}`, "g"))];
    return found.map((match) => match[1]).join(";");
  };
  expect(rule(".card-inset")).toMatch(/background: var\(--surface-2\)/);
  // The last word on the preview frame is a theme token; the page inside it stays --paper.
  const frames = [...css.matchAll(/\n\.preview \{([^}]*)\}/g)].map((match) => match[1]);
  expect(frames.at(-1)).toMatch(/background: var\(--preview-frame\)/);
  expect(css).toMatch(/:root\[data-theme="dark"\] \{ --preview-frame: [^;]+; \}/);
  expect(rule(".preview-page")).toMatch(/background: var\(--paper\)/);
});

it("starts a new résumé with the name saved in Profile", async () => {
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  vi.spyOn(profileFacts, "read").mockResolvedValue({ facts: [
    { key: "given_name", label: "Given name", value: "Ada Example", source: "student" },
    { key: "family_name", label: "Family name", value: "Example", source: "student" },
  ] });
  render(<MemoryRouter><Resumes /></MemoryRouter>);
  fireEvent.click(await screen.findByRole("button", { name: "New résumé" }));
  expect(await screen.findByDisplayValue("Ada Example")).toBeTruthy();
});

it("keeps the typed name when a rename is refused", async () => {
  vi.spyOn(api, "resumes").mockResolvedValue([{
    id: "example", name: "Lab", archived: false, created_at: "", updated_at: "",
    versions: [{ id: "latest", name: "Version 2", template: "jake", updated_at: "", pinned: false, used_by: [] }],
  }]);
  const refuse = vi.spyOn(api, "renameResume").mockRejectedValue(new Error("that name is taken"));
  render(<MemoryRouter><Resumes /></MemoryRouter>);
  await screen.findByRole("link", { name: "Lab" });
  fireEvent.click(screen.getByText("Rename"));
  const box = screen.getByRole("textbox", { name: "Résumé name" }) as HTMLInputElement;
  fireEvent.change(box, { target: { value: "Other" } });
  fireEvent.submit(box.form!);
  expect(await screen.findByText("That name is taken")).toBeTruthy(); // shown as a sentence
  expect((screen.getByRole("textbox", { name: "Résumé name" }) as HTMLInputElement).value).toBe("Other");
  refuse.mockResolvedValue(undefined as never);
  fireEvent.submit(box.form!);
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "Résumé name" })).toBeNull());
});

it("deletes a résumé only after saying which applications use it", async () => {
  vi.spyOn(api, "resumes").mockResolvedValue([{
    id: "example", name: "Lab", archived: false, created_at: "", updated_at: "",
    versions: [{ id: "latest", name: "Version 2", template: "jake", updated_at: "", pinned: false,
      used_by: [{ application_id: "app_1", title: "Analog Intern", status: "in-progress", path: "applications/a", open: true }] }],
  }]);
  const remove = vi.spyOn(api, "deleteResume").mockResolvedValue({ status: "ok" });
  const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
  render(<MemoryRouter><Resumes /></MemoryRouter>);
  await screen.findByRole("link", { name: "Lab" });
  fireEvent.click(screen.getByText("Delete"));
  expect(ask.mock.calls[0][0]).toContain("Lab is used by Analog Intern");
  expect(remove).not.toHaveBeenCalled();
  ask.mockReturnValue(true);
  fireEvent.click(screen.getByText("Delete"));
  await waitFor(() => expect(remove).toHaveBeenCalledWith("example", true));
});
