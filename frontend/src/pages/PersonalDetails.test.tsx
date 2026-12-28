import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import PersonalDetails, { resetUnsavedForTests } from "./PersonalDetails";

vi.mock("../unsaved", () => ({ setUnsaved: vi.fn() })); // tested on its own

afterEach(() => { cleanup(); resetUnsavedForTests(); vi.unstubAllGlobals(); });

const field = (id: string, label: string, extra = {}) => ({
  id, label, kind: "text", value: "", present: false, may_include: false, choices: [], hint: "", ...extra,
});

function show(fields: object[]) {
  const posts: { url: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith("/profile/facts")) return Response.json({ facts: [] });
    if (options?.method === "POST") posts.push({ url, body: JSON.parse(String(options.body)) });
    return Response.json({ revision: "r1", error: null, fields });
  }));
  render(<MemoryRouter><PersonalDetails /></MemoryRouter>);
  return posts;
}

it("offers answers a form can use for work status, included in applications unless the student says no", async () => {
  const posts = show([field("sponsorship", "Sponsorship status", { choices: ["No sponsorship needed, now or later", "Sponsorship needed now"], hint: "About a work visa." })]);
  const select = await screen.findByLabelText(/^Sponsorship status/);
  expect(select.tagName).toBe("SELECT");
  fireEvent.change(select, { target: { value: "No sponsorship needed, now or later" } });
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].body).toMatchObject({ value: "No sponsorship needed, now or later", may_include: true });
});

it("keeps an answer in the student's own words, and a saved choice to leave a detail out", async () => {
  show([field("citizenship", "Citizenship", { choices: ["U.S. citizen"], value: "Canada", present: true, may_include: false })]);
  expect((await screen.findByLabelText(/in your words/) as HTMLInputElement).value).toBe("Canada");
  expect(screen.getByText(/Citizenship is saved but not used in applications/)).toBeTruthy();
});

it("keeps an unsaved edit when the student leaves Profile and comes back", async () => {
  const fields = [field("phone", "Phone")];
  show(fields);
  fireEvent.change(await screen.findByLabelText("Phone"), { target: { value: "555 0100" } });
  cleanup();
  show(fields);
  expect(await screen.findByLabelText("Phone")).toHaveProperty("value", "555 0100");
  expect(screen.getByRole("button", { name: "Save changes" })).toHaveProperty("disabled", false);
});
