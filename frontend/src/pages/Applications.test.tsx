import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import Applications from "./Applications";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("lists pinned versions first without moving them ahead of the latest version in the application list", async () => {
  const current = { id: "latest", name: "Latest", template: "jake", updated_at: "", exported_at: null, pinned: false };
  vi.spyOn(api, "resumes").mockResolvedValue([
    {
      id: "example",
      application_folder: "applications/example",
      updated_at: "",
      versions: [current, { ...current, id: "older", name: "Earlier", pinned: true }],
    },
  ]);
  render(<MemoryRouter><Applications /></MemoryRouter>);

  expect((await screen.findByRole("link", { name: "example" })).getAttribute("href")).toBe("/applications/latest");
  fireEvent.click(screen.getByRole("button", { name: "New resume" }));
  fireEvent.change(screen.getByRole("combobox", { name: "Start from" }), { target: { value: "copy" } });

  const groups = screen.getAllByRole("group");
  expect(groups.map((group) => group.getAttribute("label"))).toEqual(["Pinned starting points", "Other resumes"]);
  expect(groups[0].textContent).toBe("example · Earlier");
  expect(groups[1].textContent).toBe("example · Latest");
});
