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
  expect((screen.getByRole("checkbox", { name: /look for new opportunities every day/i }) as HTMLInputElement).checked).toBe(false);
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

  expect(await screen.findByRole("checkbox", { name: /look for new opportunities every day/i, checked: true })).toBeTruthy();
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

  const toggle = (await screen.findByRole("checkbox", { name: /keep a log/i })) as HTMLInputElement;
  expect(toggle.checked).toBe(false);
  expect(screen.getByText(/7 days/)).toBeTruthy();
  expect(screen.getByText(/2\.0 KB so far/)).toBeTruthy();

  fireEvent.click(toggle);
  await waitFor(() => expect(setDiag).toHaveBeenCalledWith(true));

  fireEvent.click(screen.getByRole("button", { name: "Clear log" }));
  await waitFor(() => expect(clearDiag).toHaveBeenCalled());
  expect(await screen.findByText("Log cleared.")).toBeTruthy();
  expect(screen.queryByText(/so far/)).toBeNull();
});

it("loads and toggles automatic application preparation via mocked fetch", async () => {
  let autoPrepare = true;
  const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/workspace/settings") return Response.json({ agent_files: true });
    if (url === "/api/workspace/diagnostics") {
      return Response.json({ enabled: false, retention_days: 7, cap_mb: 100, total_bytes: 0, application_count: 0 });
    }
    if (url === "/api/sections") return Response.json([]);
    if (url === "/api/preparation/settings") {
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { auto_prepare: boolean };
        autoPrepare = body.auto_prepare;
      }
      return Response.json({ auto_prepare: autoPrepare });
    }
    return Response.json({});
  });
  vi.stubGlobal("fetch", fetchSpy);

  render(<MemoryRouter><WorkspaceSettings /></MemoryRouter>);

  const toggle = (await screen.findByRole("checkbox", {
    name: /prepare each new application with AI/i,
  })) as HTMLInputElement;
  await waitFor(() => expect(toggle.disabled).toBe(false));
  expect(toggle.checked).toBe(true);

  fireEvent.click(toggle);
  await waitFor(() => expect(toggle.checked).toBe(false));

  const postCall = fetchSpy.mock.calls.find(
    ([url, init]) => url === "/api/preparation/settings" && init?.method === "POST",
  );
  expect(postCall).toBeTruthy();
  expect(JSON.parse(String(postCall![1]!.body))).toEqual({ auto_prepare: false });
  expect((postCall![1]!.headers as Record<string, string>)["X-Student-Workspace"]).toBe("1");

  vi.unstubAllGlobals();
});

it("brings a limit into range when it's left, and puts back an emptied one", async () => {
  vi.spyOn(api, "workspaceSettings").mockResolvedValue({ agent_files: true });
  vi.spyOn(api, "diagnostics").mockResolvedValue({
    enabled: false, retention_days: 7, cap_mb: 100, total_bytes: 0, application_count: 0,
  });
  vi.spyOn(api, "sections").mockResolvedValue([{ id: "opportunities", title: "Opportunities" }] as never);
  vi.spyOn(api, "dailyCollection").mockResolvedValue({ enabled: false } as never);
  vi.spyOn(home, "settings").mockResolvedValue({ auto_evaluate: true, daily_cap: 15, shortlist_count: 8, freshness: "3d" });
  const save = vi.spyOn(home, "saveSettings").mockImplementation(async (value) => value);
  render(<MemoryRouter><WorkspaceSettings /></MemoryRouter>);

  const cap = await screen.findByRole("spinbutton", { name: /AI checks per day/ }) as HTMLInputElement;
  fireEvent.change(cap, { target: { value: "100" } });
  fireEvent.blur(cap);
  await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({ daily_cap: 50 })));
  await waitFor(() => expect(cap.value).toBe("50"));
  fireEvent.change(cap, { target: { value: "" } });
  fireEvent.blur(cap);
  await waitFor(() => expect(cap.value).toBe("50"));
  expect(save).toHaveBeenCalledTimes(1);
});
