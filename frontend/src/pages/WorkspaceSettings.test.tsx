import { cleanup, render, screen } from "@testing-library/react";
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
  render(<WorkspaceSettings />);

  expect((await screen.findByText(/on for another workspace \(D:\Other\)/)).textContent).toContain(
    "moves it to this one",
  );
  expect((screen.getByRole("checkbox") as HTMLInputElement).checked).toBe(false);
});

it("shows no note when the task is off or runs here", async () => {
  vi.spyOn(api, "workspaceSettings").mockResolvedValue({ agent_files: true });
  vi.spyOn(api, "sections").mockResolvedValue(opportunities);
  vi.spyOn(api, "dailyCollection").mockResolvedValue({ enabled: true, other_workspace: null });
  render(<WorkspaceSettings />);

  expect(await screen.findByRole("checkbox", { checked: true })).toBeTruthy();
  expect(screen.queryByText(/another workspace/)).toBeNull();
});
