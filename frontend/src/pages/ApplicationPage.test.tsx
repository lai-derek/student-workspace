import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { api, type FullApplication } from "../api";
import ApplicationPage from "./ApplicationPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const application: FullApplication = {
  application_id: "app_0123456789abcdef",
  title: "Example Lab",
  path: "applications/example-lab",
  opportunity_id: null,
  opportunity: null,
  link: null,
  posting: { text: "We build sensors.", kind: "excerpt", copied_at: "2026-12-01T00:00:00Z" },
  status: "in-progress",
  history: [{ status: "in-progress", on: "2026-12-01", interview_on: null, note: null }],
  interview_on: null,
  deadline: { date: "2027-01-15", time: null, time_zone: null, source: "stated" },
  effective_deadline: { date: "2027-01-20", time: null, time_zone: null, source: "verified" },
  next_action: null,
  resume: { version_id: "ver_1", label: "Hardware · resume-2026-12-01", deleted: true },
  archived: false,
  open: true,
  notes: ["The posting on the board changed after this copy was made. Your copy is unchanged."],
  updated_at: "2026-12-01T00:00:00Z",
  requests: [],
  request_problems: [],
  files: [{ path: "applications/example-lab/essay.md", source: "folder", request: null, kind: "markdown", bytes: 9 }],
  submissions: [
    {
      folder: "2026-12-02-sub_0123456789ab",
      path: "applications/example-lab/submissions/2026-12-02-sub_0123456789ab",
      submission_id: "sub_0123456789ab",
      submitted_on: "2026-12-02",
      note: null,
      corrects: null,
      resume: null,
      files: [],
      problems: [],
    },
  ],
  suggested_action: "Choose a resume",
};

function setup() {
  vi.spyOn(api, "application").mockResolvedValue(application);
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  const setStatus = vi.spyOn(api, "setStatus").mockResolvedValue({ ...application, status: "submitted" });
  render(
    <MemoryRouter initialEntries={["/applications/app_0123456789abcdef"]}>
      <Routes>
        <Route path="/applications/:applicationId" element={<ApplicationPage />} />
      </Routes>
    </MemoryRouter>,
  );
  return { setStatus };
}

it("shows the status, deadline, notes, posting and a deleted resume", async () => {
  setup();
  expect(await screen.findByText(/posting on the board changed/)).toBeTruthy();
  expect(screen.getByText(/2027-01-20/).textContent).toContain("2027-01-20");
  expect(screen.getByText("verified on the board")).toBeTruthy();
  expect(screen.getByText("We build sensors.")).toBeTruthy();
  expect(screen.getByRole("alert").textContent).toContain("was deleted");
});

it("saves a status change with its date", async () => {
  const { setStatus } = setup();
  const select = (await screen.findAllByRole("combobox"))[0];
  fireEvent.change(select, { target: { value: "submitted" } });
  fireEvent.click(screen.getByRole("button", { name: "Save status" }));
  await waitFor(() => expect(setStatus).toHaveBeenCalled());
  expect(setStatus.mock.calls[0][1].status).toBe("submitted");
  expect(setStatus.mock.calls[0][1].on).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  expect((await screen.findAllByText("submitted")).some((node) => node.className.includes("badge"))).toBe(true);
});

it("suggests a next action and records a submission with the chosen files", async () => {
  setup();
  expect(await screen.findByText("Choose a resume")).toBeTruthy();
  expect(screen.getByText(/No copy saved/)).toBeTruthy();
  const record = vi.spyOn(api, "recordSubmission").mockResolvedValue(application);
  fireEvent.click(screen.getAllByRole("button", { name: "Record submission" })[0]);
  fireEvent.click(screen.getByRole("checkbox", { name: /essay\.md/ }));
  fireEvent.click(screen.getAllByRole("button", { name: "Record submission" }).at(-1)!);
  await waitFor(() => expect(record).toHaveBeenCalled());
  const body = record.mock.calls[0][1];
  expect(body.files).toEqual(["applications/example-lab/essay.md"]);
  expect(body.version_id).toBeUndefined(); // the linked resume was deleted
  expect(screen.getByRole("link", { name: "Review" }).getAttribute("href")).toContain("/review?document=");
});
