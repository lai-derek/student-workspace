import { afterEach, expect, it, vi } from "vitest";
import { recordOpened, resetPreferencesForTests } from "./prefs";

afterEach(() => { resetPreferencesForTests(); vi.unstubAllGlobals(); });

it("keeps the other applications' times when the app starts on an application's page", async () => {
  const saved: Record<string, string>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options?: RequestInit) => {
    if (options?.method !== "POST") return Response.json({ tracker_opened: { app_one: "2026-12-18T10:00:00Z" }, revision: 3 });
    const changes = (JSON.parse(String(options.body)) as { changes: { tracker_opened: Record<string, string> } }).changes;
    saved.push(changes.tracker_opened);
    return Response.json({ ...changes, revision: 4 });
  }));
  await recordOpened("app_two");
  expect(Object.keys(saved[0])).toEqual(["app_one", "app_two"]);
});
