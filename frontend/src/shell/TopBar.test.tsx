import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router";
import { afterEach, expect, it } from "vitest";
import TopBar from "./TopBar";

afterEach(cleanup);

function Go() {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate("/second")}>go</button>;
}

function app() {
  return (
    <MemoryRouter initialEntries={["/first"]}>
      <TopBar />
      <Routes>
        <Route path="/first" element={<p>first page<Go /></p>} />
        <Route path="/second" element={<p>second page</p>} />
      </Routes>
    </MemoryRouter>
  );
}

it("disables Back on the app's first page and holds back inputs there", () => {
  render(app());
  const back = screen.getByRole("button", { name: "Back" }) as HTMLButtonElement;
  expect(back.disabled).toBe(true);
  const alt = new KeyboardEvent("keydown", { key: "ArrowLeft", altKey: true, cancelable: true });
  window.dispatchEvent(alt);
  expect(alt.defaultPrevented).toBe(true);
  const mouse = new MouseEvent("mouseup", { button: 3, cancelable: true });
  window.dispatchEvent(mouse);
  expect(mouse.defaultPrevented).toBe(true);
  fireEvent.click(back);
  expect(screen.getByText("first page")).toBeTruthy();
});

it("enables Back after moving within the app, and goes back inside it", () => {
  render(app());
  fireEvent.click(screen.getByRole("button", { name: "go" }));
  expect(screen.getByText("second page")).toBeTruthy();
  const back = screen.getByRole("button", { name: "Back" }) as HTMLButtonElement;
  expect(back.disabled).toBe(false);
  const alt = new KeyboardEvent("keydown", { key: "ArrowLeft", altKey: true, cancelable: true });
  window.dispatchEvent(alt);
  expect(alt.defaultPrevented).toBe(false);
  fireEvent.click(back);
  expect(screen.getByText("first page")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Back" }) as HTMLButtonElement).disabled).toBe(true);
});

it("keeps the sidebar on screen with its bottom links and lets rows wrap", async () => {
  // vitest returns CSS imports empty, so the rules are read from the stylesheet itself.
  const fs = (await import(/* @vite-ignore */ "node:" + "fs")) as { readFileSync(path: string, encoding: "utf8"): string };
  const css = fs.readFileSync("src/styles.css", "utf8");
  const rule = (selector: string) => css.match(new RegExp(`(^|\\n)${selector.replace(/[.]/g, "\\.")} \\{([^}]*)\\}`))?.[2] ?? "";
  expect(rule(".shell-sidebar")).toMatch(/position: sticky; top: 0;.*height: 100vh/s);
  expect(rule(".nav")).toMatch(/min-height: 0; overflow-y: auto/);
  expect(rule(".nav-bottom")).toMatch(/flex: none/);
  expect(rule(".row")).toMatch(/flex-wrap: wrap/);
  expect(rule(".card-actions")).toMatch(/flex-wrap: wrap/);
});
