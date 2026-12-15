import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { home } from "../opportunities/homeClient";
import { afterEach, expect, it, vi } from "vitest";
import { api, type Section } from "../api";
import WorkspaceSettings from "./WorkspaceSettings";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const opportunities = [{ id: "opportunities" } as Section];

it("says when daily collection runs for another workspace", async () => {
  vi.spyOn(api, "workspaceSettings").mockResolvedValue({ agent_files: true });
  vi.spyOn(api, "sections").mockResolvedValue(opportunities);
  vi.spyOn(api, "dailyCollection").mockResolvedValue({ enabled: false, other_workspace: "D:\Other" });
  vi.spyOn(home, "settings").mockResolvedValue({ auto_evaluate: true, daily_cap: 15, shortlist_count: 8, freshness: "3d" });
  render(<MemoryRouter><WorkspaceSettings /></MemoryRouter>);

  expect((await screen.findByText(/on for another workspace \(D:\Other\)/)).textContent).toContain(
    "moves it to this one",
  );
  expect((screen.getByRole("checkbox", { name: /collect new opportunities daily/i }) as HTMLInputElement).checked).toBe(false);
});

it("shows no note when the task is off or runs here", async () => {
  vi.spyOn(api, "workspaceSettings").mockResolvedValue({ agent_files: true });
  vi.spyOn(api, "sections").mockResolvedValue(opportunities);
  vi.spyOn(api, "dailyCollection").mockResolvedValue({ enabled: true, other_workspace: null });
  vi.spyOn(home, "settings").mockResolvedValue({ auto_evaluate: true, daily_cap: 15, shortlist_count: 8, freshness: "3d" });
  render(<MemoryRouter><WorkspaceSettings /></MemoryRouter>);

  expect(await screen.findByRole("checkbox", { name: /collect new opportunities daily/i, checked: true })).toBeTruthy();
  expect(screen.queryByText(/another workspace/)).toBeNull();
});
