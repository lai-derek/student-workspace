import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { saveFile } from "./download";
import { resetNotificationsForTests } from "./notifications";
import StatusBar from "./shell/StatusBar";

afterEach(() => { vi.unstubAllGlobals(); resetNotificationsForTests(); });

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

it("saves to Downloads, says so and shows the file", async () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    if (url === "/file") return new Response("%PDF");
    return json(url.startsWith("/api/downloads?") ? { name: "Lab (1).pdf" } : {});
  }));
  render(<MemoryRouter><StatusBar /></MemoryRouter>);
  await saveFile("/file", "Lab.pdf");
  expect(calls).toContain("/api/downloads?name=Lab.pdf");
  expect(await screen.findByText(/Saved to Downloads: Lab \(1\)\.pdf/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Show in folder" }));
  await waitFor(() => expect(calls).toContain("/api/downloads/show?name=Lab%20(1).pdf"));
});

it("says why instead of saving an error page", async () => {
  const fetched = vi.fn(async () => json({ detail: "That version is gone." }, 404));
  vi.stubGlobal("fetch", fetched);
  await expect(saveFile("/file", "Lab.pdf")).rejects.toThrow("That version is gone.");
  expect(fetched).toHaveBeenCalledTimes(1);
});
