import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { saveFile } from "../download";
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
  fireEvent.click(screen.getByRole("button", { name: "New resume" }));
  const startSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: "Start from" });
  expect(Array.from(startSelect.options).map((option) => option.textContent)).toEqual([
    "Blank resume",
    "Copy an existing resume",
    "Import a LaTeX resume",
  ]);
  expect(screen.queryByText(/Jake/)).toBeNull();
  const templateSelect = screen.getByRole<HTMLSelectElement>("combobox", { name: "Template" });
  expect(Array.from(templateSelect.options).map((option) => option.textContent)).toEqual([
    "Technical",
    "Classic (Harvard-style)",
    "Modern",
  ]);
  fireEvent.change(startSelect, { target: { value: "copy" } });

  const groups = screen.getAllByRole("group");
  expect(groups.map((group) => group.getAttribute("label"))).toEqual(["Pinned starting points", "Other resumes"]);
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
