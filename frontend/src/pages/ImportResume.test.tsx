import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { ApiError, api, type ResumeImport, type ResumeSummary } from "../api";
import { saveFile } from "../download";
import { useNotifications } from "../notifications";
import { ImportNotice } from "./ImportResume";
import Resumes from "./Resumes";

vi.mock("../download", () => ({ saveFile: vi.fn(async () => undefined) }));

beforeAll(() => {
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true; } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.open = false; } },
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const result: ResumeImport = { version_id: "ver_new", method: "local", notes: ["Read without AI."], omitted: [] };

function Opened() {
  const { state } = useLocation();
  return <p>Opened with {JSON.stringify(state)}</p>;
}

function show(connected = false, path = "/resumes") {
  vi.spyOn(api, "application").mockResolvedValue({ resume: null } as Awaited<ReturnType<typeof api.application>>);
  vi.spyOn(api, "resumes").mockResolvedValue([]);
  vi.spyOn(api, "aiSettings").mockResolvedValue({ chatgpt: connected, api_key: false });
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/resumes" element={<Resumes />} />
        <Route path="/resumes/:id" element={<Opened />} />
      </Routes>
    </MemoryRouter>,
  );
}

async function openDialog() {
  fireEvent.click(await screen.findByRole("button", { name: "Import" }));
  return screen.getByRole("dialog");
}

const pdf = () => new File(["%PDF synthetic"], "Lab Resume.pdf", { type: "application/pdf" });
const readText = (blob: Blob) =>
  new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.readAsText(blob);
  });

it("imports a chosen file with the Technical template by default and opens the new resume", async () => {
  const importing = vi.spyOn(api, "importResume").mockResolvedValue(result);
  show();
  await openDialog();
  const options = screen.getAllByRole("option").map((option) => [option.textContent, (option as HTMLOptionElement).value]);
  expect(options).toContainEqual(["Technical", "jake"]);
  expect((screen.getByRole("button", { name: "Import résumé" }) as HTMLButtonElement).disabled).toBe(true);

  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [pdf()] } });
  expect((screen.getByLabelText("Résumé name") as HTMLInputElement).value).toBe("Lab Resume");
  expect(screen.getByText(/AI mapping is better when connected/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));

  expect(await screen.findByText(/Opened with/)).toBeTruthy();
  const [options2, content] = importing.mock.calls[0];
  expect(options2).toEqual({ name: "Lab Resume", file_name: "Lab Resume.pdf", template: "jake", use_ai: false });
  expect(content).toBeInstanceOf(Blob);
  expect(screen.getByText(/Read without AI/)).toBeTruthy(); // the notice travels with the new page
});

it("accepts a file dropped on the dialog and shows its name", async () => {
  show();
  const dialog = await openDialog();
  const file = new File(["text"], "resume.docx");
  fireEvent.drop(dialog, { dataTransfer: { files: [file] } });
  expect(screen.getByText("resume.docx")).toBeTruthy();
  expect((screen.getByLabelText("Résumé name") as HTMLInputElement).value).toBe("resume");

  fireEvent.drop(dialog, { dataTransfer: { files: [file, pdf()] } });
  expect(screen.getByRole("alert").textContent).toContain("Drop one résumé file");
});

it("imports pasted text under the name the student typed", async () => {
  const importing = vi.spyOn(api, "importResume").mockResolvedValue(result);
  show();
  await openDialog();
  fireEvent.click(screen.getByRole("radio", { name: "Paste text" }));
  fireEvent.change(screen.getByLabelText("Résumé text"), { target: { value: "Alex Rivera\nEducation\nExample University" } });
  fireEvent.change(screen.getByLabelText("Résumé name"), { target: { value: "Pasted" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Template" }), { target: { value: "modern" } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));

  await waitFor(() => expect(importing).toHaveBeenCalled());
  const [options, content] = importing.mock.calls[0];
  expect(options).toMatchObject({ name: "Pasted", file_name: "pasted-resume.txt", template: "modern" });
  expect(await readText(content)).toBe("Alex Rivera\nEducation\nExample University");
});

it("shows progress, then the server's reason, and lets the student try again", async () => {
  let fail: (error: Error) => void = () => undefined;
  vi.spyOn(api, "importResume").mockReturnValue(new Promise((_resolve, reject) => (fail = reject)));
  show();
  await openDialog();
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [pdf()] } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));

  expect((await screen.findByRole("status")).textContent).toContain("Importing");
  expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  fail(new ApiError(400, "This PDF is password-protected. Save a copy without a password and try again."));

  expect((await screen.findByRole("alert")).textContent).toContain("password-protected");
  expect((screen.getByRole("button", { name: "Import résumé" }) as HTMLButtonElement).disabled).toBe(false);
  expect(screen.queryByRole("status")).toBeNull();
});

it("finishes an import whose dialog was closed and offers to open it", async () => {
  let finish: (value: ResumeImport) => void = () => undefined;
  vi.spyOn(api, "importResume").mockReturnValue(new Promise((resolve) => (finish = resolve)));
  show();
  await openDialog();
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [pdf()] } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  fireEvent.click(await screen.findByRole("button", { name: "Continue in the background" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  finish(result);

  const { result: shown } = renderHook(() => useNotifications());
  await waitFor(() => expect(shown.current.toasts.at(-1)?.text).toBe("Your résumé is imported."));
  expect(screen.queryByText(/Opened with/)).toBeNull();
  act(() => shown.current.toasts.at(-1)!.action!.run());
  expect((await screen.findByText(/Opened with/)).textContent).toContain("ver_new");
});

it("tells a scanned file or picture to paste, using the server's words", async () => {
  vi.spyOn(api, "importResume").mockRejectedValue(
    new ApiError(400, "Scanned résumés and images aren't supported yet. Paste the résumé's text instead."),
  );
  show();
  await openDialog();
  expect(screen.getByText("Scanned pages and pictures aren't supported yet.")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [new File(["x"], "scan.png")] } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Paste the résumé's text instead");
});

it("refuses a file over the size limit without sending it", async () => {
  const importing = vi.spyOn(api, "importResume").mockResolvedValue(result);
  show();
  await openDialog();
  const big = new File(["x"], "big.pdf");
  Object.defineProperty(big, "size", { value: 26_000_000 });
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [big] } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  expect((await screen.findByRole("alert")).textContent).toContain("too large");
  expect(importing).not.toHaveBeenCalled();
});

it("offers AI when it is connected, says what is sent, and lets the student turn it off", async () => {
  const importing = vi.spyOn(api, "importResume").mockResolvedValue(result);
  show(true);
  await openDialog();
  const box = await screen.findByRole("checkbox", { name: /Sort into sections with AI/ });
  expect((box as HTMLInputElement).checked).toBe(true);
  expect(screen.getByText(/name and contact lines are read on this computer/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [pdf()] } });
  fireEvent.click(box);
  expect(screen.getByText(/Nothing is sent/)).toBeTruthy();
  fireEvent.click(box);
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  await waitFor(() => expect(importing).toHaveBeenCalled());
  expect(importing.mock.calls[0][0].use_ai).toBe(true);
});

it("reads a LaTeX file on this computer even when AI is connected", async () => {
  show(true);
  await openDialog();
  await screen.findByRole("checkbox", { name: /Sort into sections with AI/ });
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [new File(["x"], "cv.tex")] } });
  expect(screen.queryByRole("checkbox", { name: /Sort into sections with AI/ })).toBeNull();
  expect(screen.getByText("LaTeX files are read on this computer.")).toBeTruthy();
});

it("imports a PDF from Start from with the application, chosen template and AI connection", async () => {
  const importing = vi.spyOn(api, "importResume").mockResolvedValue(result);
  const link = vi.spyOn(api, "linkResume").mockResolvedValue({} as Awaited<ReturnType<typeof api.linkResume>>);
  show(true, "/resumes?application=app_1&name=Research");
  fireEvent.change(await screen.findByRole("combobox", { name: "Template" }), { target: { value: "modern" } });
  fireEvent.change(screen.getByRole("combobox", { name: "Start from" }), { target: { value: "import" } });
  await screen.findByRole("checkbox", { name: /Sort into sections with AI/ });
  const file = pdf();
  const picker = screen.getByLabelText<HTMLInputElement>("Résumé file");
  expect(picker.accept.split(",")).toEqual(expect.arrayContaining([".pdf", ".docx", ".txt", ".md", ".tex"]));
  fireEvent.change(picker, { target: { files: [file] } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  await screen.findByText(/Opened with/);
  expect(importing).toHaveBeenCalledWith(
    { name: "Research", file_name: file.name, template: "modern", use_ai: true }, file,
  );
  expect(link).toHaveBeenCalledWith("app_1", "ver_new", null);
});

it("links an import made for an application and keeps the resume if linking fails", async () => {
  vi.spyOn(api, "importResume").mockResolvedValue(result);
  const link = vi.spyOn(api, "linkResume").mockRejectedValue(new Error("That application is archived."));
  show(false, "/resumes?application=app_1&name=Research");
  fireEvent.click(await screen.findByRole("button", { name: "Import" }));
  expect((screen.getByLabelText("Résumé name") as HTMLInputElement).value).toBe("Research");
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [pdf()] } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  expect(await screen.findByText(/couldn't be linked to the application: That application is archived/)).toBeTruthy();
  expect(link).toHaveBeenCalledWith("app_1", "ver_new", null);
});

it("forgets the application after Cancel, including for a later standalone import", async () => {
  vi.spyOn(api, "importResume").mockResolvedValue(result);
  const link = vi.spyOn(api, "linkResume");
  show(false, "/resumes?application=app_1&name=Research");
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  await openDialog();
  fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [pdf()] } });
  fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  await screen.findByText(/Opened with/);
  expect(link).not.toHaveBeenCalled();
  expect(api.application).not.toHaveBeenCalled();
});

it("keeps both imports but only links the newer selection when the first finishes late", async () => {
  let finish!: (value: ResumeImport) => void;
  vi.spyOn(api, "importResume").mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }))
    .mockResolvedValueOnce(result);
  const link = vi.spyOn(api, "linkResume").mockResolvedValue({} as Awaited<ReturnType<typeof api.linkResume>>);
  show(false, "/resumes?application=app_1&name=Research");
  vi.mocked(api.application).mockResolvedValue({ resume: { version_id: "original" } } as Awaited<ReturnType<typeof api.application>>);
  const start = async () => {
    await openDialog();
    fireEvent.change(screen.getByLabelText("Résumé file"), { target: { files: [pdf()] } });
    fireEvent.click(screen.getByRole("button", { name: "Import résumé" }));
  };
  await start();
  fireEvent.click(await screen.findByRole("button", { name: "Continue in the background" }));
  await start();
  await screen.findByText(/Opened with/);
  await act(async () => { finish({ ...result, version_id: "older" }); });
  expect(link.mock.calls).toEqual([["app_1", "ver_new", "original"]]);
  const { result: shown } = renderHook(() => useNotifications());
  expect(shown.current.toasts.at(-1)?.text).toMatch(/without changing the application/);
});

it("lists an imported resume's original file for download", async () => {
  const version = { id: "v", name: "Version", template: "jake", updated_at: "", pinned: false, used_by: [] };
  const imported: ResumeSummary = {
    id: "res_1", name: "Lab", archived: false, created_at: "", updated_at: "", source_name: "Lab Resume.pdf", versions: [version],
  };
  vi.spyOn(api, "resumes").mockResolvedValue([imported, { ...imported, id: "res_2", name: "Blank", source_name: null }]);
  vi.spyOn(api, "aiSettings").mockResolvedValue({ chatgpt: false, api_key: false });
  render(<MemoryRouter><Resumes /></MemoryRouter>);

  fireEvent.click(await screen.findByRole("button", { name: "Download the original file" }));
  expect(screen.getAllByRole("button", { name: "Download the original file" })).toHaveLength(1);
  expect(saveFile).toHaveBeenCalledWith("/api/studio/resumes/res_1/source", "Lab Resume.pdf");
});

it("sends a file's bytes as they are with the request headers every write needs", async () => {
  const fetching = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(result)));
  const file = pdf();
  await api.importResume({ name: "A B", file_name: "Lab Resume.pdf", template: "jake", use_ai: false }, file);
  const [url, init] = fetching.mock.calls[0];
  expect(url).toBe("/api/studio/resumes/import?name=A+B&file_name=Lab+Resume.pdf&template=jake&use_ai=false");
  expect(init?.body).toBe(file);
  expect(init?.headers).toMatchObject({ "X-Student-Workspace": "1", "Content-Type": "application/octet-stream" });
});

it("shows what an import left out in a compact notice", () => {
  const onClose = vi.fn();
  render(
    <ImportNotice
      result={{ ...result, notes: ["Left out because the file doesn't say it: Led 9 engineers"], omitted: ["Hobbies: chess"] }}
      onClose={onClose}
    />,
  );
  expect(screen.getByText(/Left out because the file doesn't say it/)).toBeTruthy();
  expect(screen.getByText("1 line wasn't placed")).toBeTruthy();
  expect(screen.getByText("Hobbies: chess")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Dismiss import notice" }));
  expect(onClose).toHaveBeenCalled();
});
