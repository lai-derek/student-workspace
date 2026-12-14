import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import Opportunities from "../pages/Opportunities";
import { discovery } from "./client";
import { outreach, type Company, type Contact, type RecordLink } from "./outreachClient";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("hands off an encoded draft and requires separate action to record a sent message", async () => {
  const contact: Contact = {
    id: "synthetic-contact", name: "Sam Example", email: "sam+test@example.invalid",
    role: "Engineer", source: "Synthetic event", draft: { subject: "", body: "" },
  };
  const company: Company = {
    id: "synthetic-company", name: "Example Labs", website: "", location: "",
    status: "not-contacted", follow_up_on: null, contacts: [contact], history: [], links: [],
  };
  const collect = vi.spyOn(discovery, "collectionProgress");
  vi.spyOn(outreach, "companies").mockResolvedValue({ companies: [company], native_mail_client: false });
  vi.spyOn(outreach, "company").mockResolvedValue(company);
  vi.spyOn(outreach, "linkOptions").mockResolvedValue({ items: [], next_offset: null });
  const draft = { subject: "Follow-up & résumé?", body: "Hello Sam,\n\nCould we speak next week?" };
  const handoff = vi.spyOn(outreach, "openDraft")
    .mockRejectedValueOnce(new ApiError(400, "Couldn't open Gmail. Use Copy draft to paste it."))
    .mockResolvedValue({ requested: true });
  const saved = { ...company, contacts: [{ ...contact, draft }] };
  const save = vi.spyOn(outreach, "draft").mockResolvedValue(saved);
  const record = vi.spyOn(outreach, "message").mockResolvedValue({
    ...saved,
    status: "waiting",
    follow_up_on: "2027-01-15",
    history: [{
      id: "synthetic-message", subject: draft.subject, text: draft.body,
      contact_id: contact.id, direction: "sent", on: "2027-01-01", outcome: "",
    }],
  });
  const clipboard = { writeText: vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error()) };
  vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { clipboard }));

  render(
    <MemoryRouter initialEntries={["/opportunities?view=outreach"]}>
      <Opportunities />
    </MemoryRouter>,
  );
  expect(screen.getByRole("tab", { name: "Outreach", selected: true })).toBeTruthy();
  const subject = await screen.findByLabelText("Draft subject");
  fireEvent.change(subject, { target: { value: draft.subject } });
  fireEvent.change(screen.getByLabelText("Draft message"), { target: { value: draft.body } });
  const compose = screen.getByRole("button", { name: "Open in Gmail" });
  expect(compose.classList.contains("btn-primary")).toBe(true);
  expect(screen.getByText(/browser URL that may stay in your browser history/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: /Open in (Gmail|mail client)/ })).toBeNull();
  expect(handoff).not.toHaveBeenCalled();
  fireEvent.click(compose);
  await screen.findByText(/Couldn't open Gmail/);
  expect(handoff).toHaveBeenCalledWith(company.id, contact.id, { ...draft, recipient: contact.email, destination: "gmail" });
  expect(save).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  await screen.findByText("Draft saved.");
  expect(save).toHaveBeenCalledWith(company.id, contact.id, draft);
  fireEvent.click(screen.getByRole("button", { name: "Copy draft" }));
  await screen.findByText("Draft copied.");
  expect(clipboard.writeText).toHaveBeenCalledWith(
    ["To: sam+test@example.invalid", "Subject: Follow-up & résumé?", "", draft.body].join("\n"),
  );
  fireEvent.click(screen.getByRole("button", { name: "Copy draft" }));
  expect(await screen.findByLabelText("Select and copy this draft")).toBeTruthy();
  expect(record).not.toHaveBeenCalled();
  expect(collect).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Record as sent…" }));
  expect(record).not.toHaveBeenCalled();
  expect((screen.getByLabelText("Direction") as HTMLSelectElement).value).toBe("sent");
  expect((screen.getByLabelText("Message text") as HTMLTextAreaElement).value).toBe(draft.body);
  fireEvent.change(screen.getByLabelText("Message date"), { target: { value: "2027-01-01" } });
  fireEvent.click(screen.getByRole("button", { name: "Record message" }));
  await screen.findByRole("heading", { name: "Sent to Sam Example · 2027-01-01" });
  expect(record).toHaveBeenCalledWith(company.id, {
    contact_id: contact.id, on: "2027-01-01", direction: "sent",
    subject: draft.subject, text: draft.body, outcome: "", follow_up_on: null,
  });
  expect((screen.getByLabelText("Next follow-up date") as HTMLInputElement).value).toBe("2027-01-15");
});


const alice: Contact = {
  id: "alice", name: "Alice Example", email: "alice@example.invalid",
  role: "", source: "", draft: { subject: "Saved Alice subject", body: "Saved Alice draft" },
};
const bob: Contact = {
  ...alice, id: "bob", name: "Bob Example", email: "bob@example.invalid",
  draft: { subject: "Saved Bob subject", body: "Saved Bob draft" },
};
const lab: Company = {
  id: "lab", name: "Example Labs", website: "", location: "",
  status: "replied", follow_up_on: "2027-01-30", contacts: [alice, bob], history: [], links: [],
};

function showOutreach(company: Company, native = false) {
  vi.spyOn(outreach, "companies").mockResolvedValue({ companies: [company], native_mail_client: native });
  const load = vi.spyOn(outreach, "company").mockResolvedValue(company);
  const options = vi.spyOn(outreach, "linkOptions").mockResolvedValue({ items: [], next_offset: null });
  render(<MemoryRouter initialEntries={["/opportunities?view=outreach"]}><Opportunities /></MemoryRouter>);
  return { load, options };
}

function input(label: string) {
  return screen.getByLabelText<HTMLInputElement>(label);
}

it("keeps unsaved draft edits per recipient and saves only the selected draft", async () => {
  showOutreach(lab);
  const savedBob = { subject: "Bob subject edit", body: "Bob body edit" };
  const save = vi.spyOn(outreach, "draft").mockResolvedValue({ ...lab, contacts: [alice, { ...bob, draft: savedBob }] });
  await screen.findByLabelText("Draft subject");
  fireEvent.change(input("Draft subject"), { target: { value: "Alice subject edit" } });
  fireEvent.change(input("Draft message"), { target: { value: "Alice body edit" } });

  const recipient = screen.getByLabelText("Draft recipient");
  fireEvent.change(recipient, { target: { value: bob.id } });
  expect(input("Draft message").value).toBe("Saved Bob draft");
  fireEvent.change(input("Draft subject"), { target: { value: savedBob.subject } });
  fireEvent.change(input("Draft message"), { target: { value: savedBob.body } });
  fireEvent.change(recipient, { target: { value: alice.id } });
  expect(input("Draft subject").value).toBe("Alice subject edit");
  expect(input("Draft message").value).toBe("Alice body edit");
  expect(save).not.toHaveBeenCalled();

  fireEvent.change(recipient, { target: { value: bob.id } });
  expect(input("Draft message").value).toBe(savedBob.body);
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  await screen.findByText("Draft saved.");
  expect(save).toHaveBeenCalledExactlyOnceWith(lab.id, bob.id, savedBob);
  fireEvent.change(recipient, { target: { value: alice.id } });
  expect(input("Draft message").value).toBe("Alice body edit");
  fireEvent.change(recipient, { target: { value: bob.id } });
  expect(input("Draft message").value).toBe(savedBob.body);
});

it("refreshes a stale Gmail recipient in place and keeps the unsaved text", async () => {
  const { load } = showOutreach(lab, true);
  const email = "updated@example.invalid";
  load.mockResolvedValueOnce(lab).mockResolvedValue({
    ...lab, contacts: [{ ...alice, email, draft: { ...alice.draft, body: "Draft from another session" } }, bob],
  });
  const open = vi.spyOn(outreach, "openDraft")
    .mockRejectedValueOnce(new ApiError(409, "The saved email address changed. Refresh the recipient."))
    .mockResolvedValue({ requested: true });
  const save = vi.spyOn(outreach, "draft").mockResolvedValue(lab);
  await screen.findByLabelText("Draft message");
  fireEvent.change(input("Draft message"), { target: { value: "Unsent text" } });
  const compose = screen.getByRole<HTMLButtonElement>("button", { name: "Open in Gmail" });
  fireEvent.click(compose);
  await screen.findByText(/The saved email address changed/);
  expect(open).toHaveBeenNthCalledWith(1, lab.id, alice.id, { ...alice.draft, body: "Unsent text", recipient: alice.email, destination: "gmail" });
  expect(compose.disabled).toBe(true);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Open in mail client" }).disabled).toBe(true);
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Copy draft" }).disabled).toBe(true);

  fireEvent.click(screen.getByRole("button", { name: "Refresh recipient" }));
  await screen.findByRole("option", { name: "Alice Example (updated@example.invalid)" });
  expect(input("Draft message").value).toBe("Unsent text");
  expect(open).toHaveBeenCalledTimes(1);
  fireEvent.click(compose);
  expect(open).toHaveBeenNthCalledWith(2, lab.id, alice.id, { ...alice.draft, body: "Unsent text", recipient: email, destination: "gmail" });
  expect(save).not.toHaveBeenCalled();
});

it("explains the history-only effect of a backfill and omits the disabled follow-up", async () => {
  const latest = {
    id: "latest", contact_id: alice.id, on: "2026-12-10", direction: "received" as const,
    subject: "Latest reply", text: "", outcome: "",
  };
  const company = { ...lab, history: [latest] };
  showOutreach(company);
  const older = {
    ...latest, id: "older", on: "2026-11-01", direction: "sent" as const, subject: "Older message",
  };
  const record = vi.spyOn(outreach, "message").mockResolvedValue({ ...company, history: [latest, older] });
  await screen.findByLabelText("Message date");
  const next = screen.getByLabelText<HTMLInputElement>(/^Follow-up after this message/);
  fireEvent.change(input("Message date"), { target: { value: latest.on } });
  expect(next.disabled).toBe(false);
  fireEvent.change(next, { target: { value: "2027-01-10" } });
  fireEvent.change(input("Message date"), { target: { value: older.on } });
  expect(screen.getByText(/Older messages leave the current status and follow-up/)).toBeTruthy();
  expect(next.disabled).toBe(true);
  fireEvent.change(input("Message subject"), { target: { value: older.subject } });
  fireEvent.change(input("Direction"), { target: { value: "sent" } });
  fireEvent.click(screen.getByRole("button", { name: "Record message" }));
  await screen.findByRole("heading", { name: "Sent to Alice Example · 2026-11-01" });
  expect(record).toHaveBeenCalledWith(lab.id, expect.objectContaining({ on: older.on, follow_up_on: null }));
  expect(input("Next follow-up date").value).toBe(lab.follow_up_on);
  expect(input("Follow-up status").value).toBe(lab.status);
});

it("corrects history text without recording a new message or changing the follow-up", async () => {
  const previous = {
    id: "synthetic-message", contact_id: alice.id, on: "2026-12-10", direction: "received" as const,
    subject: "Latest reply", text: "Password: <synthetic fixture>", outcome: "",
  };
  const company = { ...lab, history: [previous] };
  showOutreach(company);
  const edit = vi.spyOn(outreach, "editMessage").mockResolvedValue({
    ...company, history: [{ ...previous, text: "" }],
  });
  const record = vi.spyOn(outreach, "message");
  fireEvent.click(await screen.findByRole("button", { name: "Edit history entry" }));
  const form = within(screen.getByRole("form", { name: "Edit history entry" }));
  const body = form.getByLabelText<HTMLTextAreaElement>("Message text");
  expect(body.value).toBe(previous.text);
  fireEvent.change(body, { target: { value: "" } });
  fireEvent.click(form.getByRole("button", { name: "Save history entry" }));
  await screen.findByText("History entry saved.");
  expect(edit).toHaveBeenCalledExactlyOnceWith(lab.id, previous.id, {
    subject: "Latest reply", text: "", outcome: "",
  });
  expect(record).not.toHaveBeenCalled();
  expect(screen.queryByText(previous.text)).toBeNull();
  expect(input("Next follow-up date").value).toBe(lab.follow_up_on);
});

it("shows the sanitized website error without closing the company editor", async () => {
  showOutreach(lab);
  const edit = vi.spyOn(outreach, "edit").mockRejectedValue(
    new ApiError(400, "Remove credentials from the company website URL."),
  );
  fireEvent.click(await screen.findByText("Edit company"));
  const website = "https://synthetic:fixture@example.invalid";
  fireEvent.change(input("Website"), { target: { value: website } });
  fireEvent.click(screen.getByRole("button", { name: "Save company" }));
  const error = await screen.findByText("Remove credentials from the company website URL.");
  expect(error.textContent).not.toContain("synthetic:fixture");
  expect(edit).toHaveBeenCalledWith(lab.id, expect.objectContaining({ website }));
  expect(input("Website").value).toBe(website);
});

it("selects same-title owner records by their distinct labels and navigates using their IDs", async () => {
  const { options } = showOutreach(lab);
  const rejected: RecordLink = { kind: "application", id: "app_first", label: "Firmware Intern · Rejected · applications/first" };
  const active: RecordLink = { kind: "application", id: "app_second", label: "Firmware Intern · In progress · applications/second" };
  const posting: RecordLink = { kind: "opportunity", id: "opp_first", label: "Firmware Intern · Pasadena · Req SYN-01 · opp_first" };
  const duplicate: RecordLink = { ...posting, id: "opp_second", label: "Firmware Intern · Pasadena · Req SYN-01 · opp_second" };
  options.mockImplementation(async (kind) => ({
    items: kind === "application" ? [rejected, active] : [posting, duplicate], next_offset: null,
  }));
  const link = vi.spyOn(outreach, "link").mockResolvedValue({ ...lab, links: [posting, active] });
  const picker = await screen.findByLabelText("Record to link");
  await within(picker).findByRole("option", { name: duplicate.label! });
  expect(within(picker).getByRole("option", { name: posting.label! })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Record type"), { target: { value: "application" } });
  await within(picker).findByRole("option", { name: active.label! });
  expect(within(picker).getByRole("option", { name: rejected.label! })).toBeTruthy();
  fireEvent.change(picker, { target: { value: active.id } });
  fireEvent.click(screen.getByRole("button", { name: "Link record" }));
  const linked = await screen.findByRole("link", { name: active.label! });
  expect(link).toHaveBeenCalledWith(lab.id, active, true);
  expect(linked.getAttribute("href")).toBe("/applications/app_second");
  expect(screen.getByRole("link", { name: posting.label! }).getAttribute("href")).toBe("/opportunities?view=all&item=opp_first");
});
