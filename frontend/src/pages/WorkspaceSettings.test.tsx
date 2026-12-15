import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  vi.spyOn(api, "diagnostics").mockResolvedValue({
    enabled: false, retention_days: 7, cap_mb: 100, total_bytes: 0, application_count: 0,
  });
  vi.spyOn(api, "sections").mockResolvedValue(opportunities);
  vi.spyOn(api, "dailyCollection").mockResolvedValue({ enabled: false, other_workspace: "D:\\Other" });
  vi.spyOn(home, "settings").mockResolvedValue({ auto_evaluate: true, daily_cap: 15, shortlist_count: 8, freshness: "3d" });
  render(<MemoryRouter><WorkspaceSettings /></MemoryRouter>);

  expect((await screen.findByText(/on for another workspace \(D:\\Other\)/)).textContent).toContain(
    "moves it to this one",
  );
  expect((screen.getByRole("checkbox", { name: /collect new opportunities daily/i }) as HTMLInputElement).checked).toBe(false);
});

it("shows no note when the task is off or runs here", async () => {
  vi.spyOn(api, "workspaceSettings").mockResolvedValue({ agent_files: true });
  vi.spyOn(api, "diagnostics").mockResolvedValue({
    enabled: false, retention_days: 7, cap_mb: 100, total_bytes: 0, application_count: 0,
  });
  vi.spyOn(api, "sections").mockResolvedValue(opportunities);
  vi.spyOn(api, "dailyCollection").mockResolvedValue({ enabled: true, other_workspace: null });
  vi.spyOn(home, "settings").mockResolvedValue({ auto_evaluate: true, daily_cap: 15, shortlist_count: 8, freshness: "3d" });
  render(<MemoryRouter><WorkspaceSettings /></MemoryRouter>);

  expect(await screen.findByRole("checkbox", { name: /collect new opportunities daily/i, checked: true })).toBeTruthy();
  expect(screen.queryByText(/another workspace/)).toBeNull();
});

it("toggles opt-in local diagnostics and clears diagnostics now", async () => {
  vi.spyOn(api, "workspaceSettings").mockResolvedValue({ agent_files: true });
  vi.spyOn(api, "diagnostics").mockResolvedValue({
    enabled: false, retention_days: 7, cap_mb: 100, total_bytes: 2048, application_count: 2,
  });
  const setDiag = vi.spyOn(api, "setDiagnostics").mockResolvedValue({
    enabled: true, retention_days: 7, cap_mb: 100, total_bytes: 2048, application_count: 2,
  });
  const clearDiag = vi.spyOn(api, "clearDiagnostics").mockResolvedValue({
    enabled: true, retention_days: 7, cap_mb: 100, total_bytes: 0, application_count: 0,
    cleared_apps: 2, cleared_bytes: 2048,
  });
  vi.spyOn(api, "sections").mockResolvedValue([]);
  render(<MemoryRouter><WorkspaceSettings /></MemoryRouter>);

  const toggle = (await screen.findByRole("checkbox", { name: /enable local application diagnostics/i })) as HTMLInputElement;
  expect(toggle.checked).toBe(false);
  expect(screen.getByText(/7 days/)).toBeTruthy();
  expect(screen.getByText(/2\.0 KB used across 2 application\(s\)/)).toBeTruthy();

  fireEvent.click(toggle);
  await waitFor(() => expect(setDiag).toHaveBeenCalledWith(true));
  expect(await screen.findByText("Local diagnostics enabled.")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Clear diagnostics now" }));
  await waitFor(() => expect(clearDiag).toHaveBeenCalled());
  expect(await screen.findByText("Cleared diagnostics for 2 application(s).")).toBeTruthy();
  expect(screen.getByText(/0 B used across 0 application\(s\)/)).toBeTruthy();
});
