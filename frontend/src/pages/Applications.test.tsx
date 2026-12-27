import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api, type Application, type ApplicationList, type FullApplication } from "../api";
import { today } from "../kit";
import Applications from "./Applications";
import { resetPreferencesForTests, seedPreferencesForTests } from "../shell/prefs";

// These tests check the table layout; the board (the default) has its own tests.
beforeEach(() => seedPreferencesForTests({ tracker_view: "table" }));

afterEach(() => {
  resetPreferencesForTests();
  cleanup();
  vi.restoreAllMocks();
});

const baseApp: Application = {
  application_id: "app_1111111111111111",
  title: "Hardware Intern",
  path: "applications/acme-hardware-intern",
  opportunity_id: "opp_1",
  opportunity: { id: "opp_1", title: "Hardware Intern", organization: "Acme Robotics", link: "https://acme.example/hw" },
  link: "https://acme.example/hw",
  posting: { text: "Board design", kind: "full", copied_at: "2026-12-01T00:00:00Z" },
  status: "in-progress",
  history: [{ status: "in-progress", on: "2026-12-01", interview_on: null, note: null }],
  interview_on: null,
  deadline: null,
  effective_deadline: { date: "2027-01-20", time: null, time_zone: null, source: "verified" },
  next_action: null,
  resume: { version_id: "ver_1", label: "Hardware · v1", deleted: false },
  archived: false,
  open: true,
  notes: [],
  updated_at: "2026-12-01T00:00:00Z",
};

const sampleList: ApplicationList = {
  applications: [
    baseApp,
    {
      ...baseApp,
      application_id: "app_2222222222222222",
      title: "Firmware Engineer",
      path: "applications/beta-firmware",
      opportunity: { id: "opp_2", title: "Firmware Engineer", organization: "Beta Labs", link: "https://beta.example/fw" },
      status: "submitted",
      history: [{ status: "submitted", on: "2026-12-05", interview_on: null, note: null }],
      effective_deadline: null,
      next_action: { text: "Send follow-up email", date: "2027-01-12" },
    },
    {
      ...baseApp,
      application_id: "app_3333333333333333",
      title: "Systems Intern",
      path: "applications/gamma-systems",
      opportunity: { id: "opp_3", title: "Systems Intern", organization: "Gamma Corp", link: "https://gamma.example/sys" },
      status: "rejected",
      history: [{ status: "rejected", on: "2026-11-20", interview_on: null, note: null }],
      effective_deadline: null,
      next_action: null,
      open: false,
    },
  ],
  problems: [],
  duplicates: [],
  folders: ["applications/existing-notes"],
  statuses: ["not-started", "in-progress", "submitted", "interview", "offered", "rejected", "withdrawn"],
};

function renderPage(list = sampleList) {
  vi.spyOn(api, "applications").mockResolvedValue(list);
  return render(
    <MemoryRouter initialEntries={["/applications"]}>
      <Routes>
        <Route path="/applications" element={<Applications />} />
        <Route path="/applications/:applicationId" element={<div>Application Detail</div>} />
        <Route path="/opportunities" element={<div>Opportunities Board</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

it("shows tracker columns, search, open/history filter, and follow-up view", async () => {
  renderPage();

  const table = await screen.findByRole("table");
  const headers = within(table).getAllByRole("columnheader").map((th) => th.textContent);
  expect(headers).toEqual(["Company", "Role", "Status", "Next action", "Date"]);

  // Open tab shows open apps only (Hardware Intern & Firmware Engineer), not rejected Systems Intern.
  expect(within(table).getByText("Acme Robotics")).toBeTruthy();
  expect(within(table).getByRole("link", { name: "Hardware Intern" })).toBeTruthy();
  expect(within(table).getByText("Prepare application")).toBeTruthy();
  expect(within(table).getByText("Due Jan 20, 2027")).toBeTruthy();
  expect(within(table).getByText("Beta Labs")).toBeTruthy();
  expect(within(table).getByText("Send follow-up email")).toBeTruthy();
  expect(within(table).getByText("By Jan 12, 2027")).toBeTruthy();
  expect(within(table).queryByText("Gamma Corp")).toBeNull();

  // Search narrows rows across company, role, and next action.
  const search = screen.getByRole("searchbox", { name: "Search applications" });
  fireEvent.change(search, { target: { value: "follow-up" } });
  expect(within(table).getByText("Beta Labs")).toBeTruthy();
  expect(within(table).queryByText("Acme Robotics")).toBeNull();
  fireEvent.change(search, { target: { value: "" } });

  // Follow-up tab shows submitted/interview/offered/dated-follow-up open apps.
  fireEvent.click(screen.getByRole("tab", { name: /Follow-up/ }));
  expect(within(table).getByText("Beta Labs")).toBeTruthy();
  expect(within(table).queryByText("Acme Robotics")).toBeNull();

  // History tab shows closed/archived apps.
  fireEvent.click(screen.getByRole("tab", { name: /History/ }));
  expect(within(table).getByText("Gamma Corp")).toBeTruthy();
  expect(within(table).getByRole("link", { name: "Systems Intern" })).toBeTruthy();
  expect(within(table).queryByText("Acme Robotics")).toBeNull();
});

it("puts New application in one place, links to Opportunities, and starts from a valid role link without naming or picking a folder", async () => {
  const started: FullApplication = {
    ...baseApp,
    application_id: "app_4444444444444444",
    title: "firmware intern (synthetic.example)",
    requests: [],
    request_problems: [],
    files: [],
    submissions: [],
    suggested_action: "Paste the posting",
  };
  const startSpy = vi.spyOn(api, "startApplication").mockResolvedValue(started);

  renderPage({ ...sampleList, applications: [] });

  await screen.findByText("No open applications");
  expect(screen.getAllByRole("button", { name: "New application" })).toHaveLength(1);
  expect(screen.queryByText(/Start application on the board/)).toBeNull();

  // New application opens a link-only form without title or folder inputs.
  fireEvent.click(screen.getByRole("button", { name: "New application" }));
  const linkInput = screen.getByRole("textbox", { name: /^Link to the role/ });
  // The form follows the theme: no fixed light background (5.2).
  const form = linkInput.closest("form")!;
  expect(form.className).toContain("card-inset");
  expect(form.getAttribute("style") ?? "").not.toContain("#fafbfc");
  expect(screen.queryByRole("textbox", { name: /^Title/ })).toBeNull();
  expect(screen.queryByRole("combobox", { name: /Folder/ })).toBeNull();

  const submit = screen.getByRole("button", { name: "Start application" }) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.change(linkInput, { target: { value: "https://synthetic.example/roles/firmware-intern" } });
  expect(submit.disabled).toBe(false);
  fireEvent.click(submit);

  await waitFor(() =>
    expect(startSpy).toHaveBeenCalledWith({
      link: "https://synthetic.example/roles/firmware-intern",
      folder: undefined,
    }),
  );
  expect(await screen.findByText("Application Detail")).toBeTruthy();
});

it("routes Choose from Opportunities to the Opportunities page and keeps folder import and manual records under More", async () => {
  renderPage();
  await screen.findByRole("table");

  const more = screen.getByRole("group", { name: "More ways to add an application" });
  expect(within(more).getByRole("button", { name: "Record one I already applied to" })).toBeTruthy();
  expect(within(more).getByRole("button", { name: "Add an existing folder" })).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "New application" }));
  fireEvent.click(screen.getByRole("link", { name: "Choose from Opportunities instead" }));
  expect(await screen.findByText("Opportunities Board")).toBeTruthy();
});

it("records a past application as sent today unless another date is picked", async () => {
  const start = vi.spyOn(api, "startApplication").mockRejectedValue(new Error("stop here"));
  renderPage();
  await screen.findByRole("table");
  fireEvent.click(screen.getByRole("button", { name: "Record one I already applied to" }));
  fireEvent.change(screen.getByRole("textbox", { name: /^Title/ }), { target: { value: "Example Role" } });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(start).toHaveBeenCalled());
  // Without a date it would count as unsent, and the AI would start preparing it.
  expect(start.mock.calls[0][0].applied_on).toBe(today());
});
