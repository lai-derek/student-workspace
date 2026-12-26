import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import CommandPalette, { resetPaletteForTests } from "./CommandPalette";
import { resetPreferencesForTests } from "./prefs";

beforeEach(() => { resetPaletteForTests(); resetPreferencesForTests(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function Where() {
  const { pathname } = useLocation();
  return <p data-testid="where">{pathname}</p>;
}

it("groups records and commands, opens a record by keyboard, closes on Escape and keeps the query", async () => {
  const searched: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.startsWith("/api/applications")) {
      return Response.json({ applications: [{ application_id: "app_1", title: "Analog Intern", status: "in-progress",
        opportunity: { id: "opp_1", title: "Analog Intern", organization: "Example Chips", link: null } }] });
    }
    if (url.startsWith("/api/studio/resumes")) return Response.json([]);
    if (url.startsWith("/api/search")) { searched.push(url); return Response.json({ records: [], files: [{ path: "notes/analog.md" }] }); }
    return Response.json({});
  }));
  const close = vi.fn();
  const view = render(
    <MemoryRouter initialEntries={["/applications/app_2"]}>
      <Routes><Route path="*" element={<><Where /><CommandPalette onClose={close} /></>} /></Routes>
    </MemoryRouter>,
  );
  const box = screen.getByRole("combobox", { name: "Search" });
  fireEvent.change(box, { target: { value: "analog" } });
  expect(await screen.findByText("Analog Intern")).toBeTruthy();
  expect(await screen.findByText("analog.md")).toBeTruthy();
  expect(screen.getByText("Records")).toBeTruthy();
  expect(screen.getByText("Application · Example Chips · in progress")).toBeTruthy();
  expect(searched).toHaveLength(1); // one request after typing paused, not one per keystroke
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/applications/app_1"));
  expect(close).toHaveBeenCalled();
  view.unmount();
  // Reopened, the palette shows the same query; Escape closes it without navigating.
  const closeAgain = vi.fn();
  render(<MemoryRouter><CommandPalette onClose={closeAgain} /></MemoryRouter>);
  const again = screen.getByRole("combobox", { name: "Search" }) as HTMLInputElement;
  expect(again.value).toBe("analog");
  await act(async () => { fireEvent.keyDown(again, { key: "Escape" }); });
  expect(closeAgain).toHaveBeenCalled();
});
