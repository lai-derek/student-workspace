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

it("opens the application whose posting matches, and hides the app's own files", async () => {
  const app = (id: string, title: string) => ({ application_id: id, title, status: "in-progress", opportunity: null, path: `applications/${id}` });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.startsWith("/api/applications")) return Response.json({ applications: [app("app_1", "Oscilloscope Intern"), app("app_2", "Lab Role")] });
    if (url.startsWith("/api/studio/resumes")) return Response.json([]);
    if (url.startsWith("/api/search")) {
      return Response.json({ records: [], files: [
        { path: "applications/app_1/application.json" }, { path: "applications/app_2/application.json" },
        { path: "sources/resumes/1f657d63ac281be2-sample.pdf" },
      ] });
    }
    return Response.json({});
  }));
  render(
    <MemoryRouter initialEntries={["/home"]}>
      <Routes><Route path="*" element={<><Where /><CommandPalette onClose={() => undefined} /></>} /></Routes>
    </MemoryRouter>,
  );
  fireEvent.change(screen.getByRole("combobox", { name: "Search" }), { target: { value: "oscilloscope" } });
  expect(await screen.findByText("sample.pdf")).toBeTruthy();
  expect(screen.queryByText("application.json")).toBeNull();
  expect(screen.getAllByText("Oscilloscope Intern")).toHaveLength(1);
  fireEvent.click(screen.getByText("Lab Role"));
  await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/applications/app_2"));
});

it("finds an accented page typed without accents, and always offers the roles and the Assistant", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({})));
  render(
    <MemoryRouter initialEntries={["/home"]}>
      <Routes><Route path="*" element={<><Where /><CommandPalette onClose={() => undefined} /></>} /></Routes>
    </MemoryRouter>,
  );
  const box = screen.getByRole("combobox", { name: "Search" });
  fireEvent.change(box, { target: { value: "resume" } });
  expect(screen.getByText("Go to Résumés")).toBeTruthy();
  fireEvent.change(box, { target: { value: "example chips" } });
  expect(screen.getByText("Ask the Assistant “example chips”")).toBeTruthy();
  fireEvent.click(screen.getByText("Search all roles for “example chips”"));
  await waitFor(() => expect(screen.getByTestId("where").textContent).toBe("/opportunities"));
});

it("names a résumé version by its date and says when files are still being searched", async () => {
  let answer: (value: Response) => void = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.startsWith("/api/studio/resumes")) return Response.json([{ id: "r1", name: "Main", versions: [
      { id: "v2", name: "resume-2026-12-20" }, { id: "v1", name: "resume-2026-12-06" },
    ] }]);
    if (url.startsWith("/api/search")) return new Promise<Response>((resolve) => { answer = resolve; });
    return Response.json({});
  }));
  render(<MemoryRouter><CommandPalette onClose={() => undefined} /></MemoryRouter>);
  fireEvent.change(screen.getByRole("combobox", { name: "Search" }), { target: { value: "main" } });
  expect(await screen.findByText("Résumé · Dec 20, 2026")).toBeTruthy();
  expect(screen.getAllByText("Main")).toHaveLength(1); // one line, not one per version
  expect(screen.getByText("Searching your files…")).toBeTruthy();
  await new Promise((resolve) => setTimeout(resolve, 300));
  answer(Response.json({ records: [], files: [] }));
  await waitFor(() => expect(screen.queryByText("Searching your files…")).toBeNull());
});
