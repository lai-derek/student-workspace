import { expect, it, vi } from "vitest";
import { setUnsaved } from "./unsaved";

it("tells the server where text is unsaved, once per change", () => {
  const fetch = vi.fn(async (_url: string, _init?: RequestInit) => Response.json({ noted: true }));
  vi.stubGlobal("fetch", fetch);
  setUnsaved("a", "your résumé", false);
  setUnsaved("a", "your résumé", true);
  setUnsaved("b", "your résumé", true);
  setUnsaved("c", "your profile", true);
  setUnsaved("a", "your résumé", false);
  setUnsaved("b", "your résumé", false);
  setUnsaved("c", "your profile", false);
  expect(fetch.mock.calls.map(([, init]) => JSON.parse(String(init?.body)).where)).toEqual([
    "your résumé", "your résumé and your profile", "your profile", "",
  ]);
  vi.unstubAllGlobals();
});
