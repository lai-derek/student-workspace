import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import Resumes from "./Resumes";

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
  fireEvent.change(screen.getByRole("combobox", { name: "Start from" }), { target: { value: "copy" } });

  const groups = screen.getAllByRole("group");
  expect(groups.map((group) => group.getAttribute("label"))).toEqual(["Pinned starting points", "Other resumes"]);
  expect(groups[0].textContent).toBe("example · Earlier");
  expect(groups[1].textContent).toBe("example · Latest");
});
