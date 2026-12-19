import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "../App";
import { resetPreferencesForTests } from "./prefs";
import { resetModelChoiceForTests } from "../modelChoice";

vi.mock("../pages/Studio", () => ({ default: () => null }));

beforeEach(() => { resetPreferencesForTests(); resetModelChoiceForTests(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function stub(saved: unknown[]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url === "/api/sections") {
      return Response.json([
        { id: "home", label: "Home", path: "/home", error: null },
        { id: "applications", label: "Applications", path: "/applications", error: null },
        { id: "workspace", label: "Workspace", path: "/workspace", error: null },
      ]);
    }
    if (url === "/api/ui-preferences" && options?.method === "POST") {
      const body = JSON.parse(String(options.body));
      saved.push(body.changes);
      return Response.json({ theme: "system", sidebar: "expanded", ...body.changes, revision: saved.length });
    }
    if (url === "/api/ui-preferences") return Response.json({ theme: "system", sidebar: "expanded", revision: 0 });
    if (url.startsWith("/api/applications")) return Response.json({ applications: [], problems: [], duplicates: [], folders: [], statuses: [] });
    return Response.json({});
  }));
}

it("collapses and expands the sidebar, keeps the order, and switches theme", async () => {
  const saved: unknown[] = [];
  stub(saved);
  const { container } = render(<MemoryRouter initialEntries={["/settings"]}><App /></MemoryRouter>);
  const nav = await screen.findByRole("navigation", { name: "Sections" });
  await waitFor(() => expect(nav.querySelectorAll("a").length).toBe(4));
  expect([...nav.querySelectorAll("a")].map((a) => a.textContent)).toEqual(["Home", "Applications", "Assistant", "Workspace"]);
  fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
  expect(container.querySelector(".shell")!.className).toContain("shell-collapsed");
  // Collapsed, each icon keeps its name.
  expect(screen.getByRole("link", { name: "Applications" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Expand sidebar" }));
  expect(container.querySelector(".shell")!.className).not.toContain("shell-collapsed");
  fireEvent.click(screen.getByRole("radio", { name: "Dark" }));
  await waitFor(() => expect(document.documentElement.dataset.theme).toBe("dark"));
  expect(saved).toEqual([{ sidebar: "collapsed" }, { sidebar: "expanded" }, { theme: "dark" }]);
  expect(screen.getByRole("link", { name: "Profile" }).getAttribute("href")).toBe("/profile");
});
