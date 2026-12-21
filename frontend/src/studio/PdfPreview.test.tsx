import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Preview } from "../api";
import PdfPreview from "./PdfPreview";

// pdf.js is replaced by a stand-in whose page renders finish only when the test says so.
const pending = vi.hoisted(() => [] as (() => void)[]);
vi.mock("pdfjs-dist/build/pdf.worker.min.mjs?url", () => ({ default: "worker.js" }));
vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({
    promise: Promise.resolve({
      numPages: 1,
      getPage: async () => ({
        getViewport: ({ scale }: { scale: number }) => ({ width: 612 * scale, height: 792 * scale }),
        render: () => ({ promise: new Promise<void>((resolve) => pending.push(resolve)) }),
      }),
    }),
    destroy: async () => undefined,
  }),
}));

beforeEach(() => {
  pending.length = 0;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  // A 636 px frame leaves 612 px for the page: one CSS pixel per PDF point.
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(636);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const page = { pages: 1, fill: 0.8, page_width: 612, page_height: 792, warnings: [] };
// Before: the bullet is one line and the next heading sits right under it.
const before: Preview = {
  ...page,
  pdf_base64: btoa("before"),
  boxes: { bul_1: { page: 1, x: 72, top: 100, bottom: 110 }, ent_2: { page: 1, x: 72, top: 114, bottom: 124 } },
};
// After a wording change the bullet wraps to two lines and the heading moves down.
const after: Preview = {
  ...page,
  pdf_base64: btoa("after"),
  boxes: { bul_1: { page: 1, x: 72, top: 100, bottom: 124 }, ent_2: { page: 1, x: 72, top: 128, bottom: 138 } },
};

const props = { marginIn: 0.5, selected: "bul_1", editing: null, onSelect: () => {}, onEdit: () => {}, renderEditor: () => null };
const scale = 1;
const selectedBox = (container: HTMLElement) => container.querySelector<HTMLElement>(".hit.selected");
const finishRenders = async () => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
    pending.splice(0).forEach((resolve) => resolve());
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
};

it("keeps the selected highlight on the page that is drawn and moves it once the new page is drawn", async () => {
  const { container, rerender } = render(<PdfPreview {...props} preview={before} />);
  // Nothing is highlighted on a page that isn't drawn yet.
  expect(selectedBox(container)).toBeNull();
  await finishRenders();
  const first = selectedBox(container);
  expect(first).toBeTruthy();
  expect(parseFloat(first!.style.height)).toBeCloseTo(14);

  // The wording changed: a newer preview is on its way. The old highlight is hidden meanwhile.
  rerender(<PdfPreview {...props} preview={before} stale />);
  expect(selectedBox(container)).toBeNull();

  // The new preview arrived but its page isn't drawn yet: the boxes still match the old page.
  rerender(<PdfPreview {...props} preview={after} />);
  expect(parseFloat(selectedBox(container)!.style.height)).toBeCloseTo(14);
  const heading = () => container.querySelector<HTMLElement>('[data-id="ent_2"]')!;
  expect(parseFloat(heading().style.top)).toBeCloseTo((114 - 3) * scale);

  // Once the new page is drawn, the highlight is recomputed from its boxes.
  await finishRenders();
  const moved = selectedBox(container)!;
  expect(parseFloat(moved.style.top)).toBeCloseTo((100 - 3) * scale);
  expect(parseFloat(moved.style.height)).toBeCloseTo(25 * scale);
  // The highlight ends above the heading that now follows it, so it no longer covers it.
  expect(parseFloat(moved.style.top) + parseFloat(moved.style.height)).toBeLessThanOrEqual(parseFloat(heading().style.top));
});
