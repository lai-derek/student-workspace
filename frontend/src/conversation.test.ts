import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  conversationState, draftOf, newChat, openChat, remove, resetConversationForTests, retry, send, setDraft, settle, type Chat,
} from "./conversation";
import { resetNotificationsForTests } from "./notifications";

const chat = (id: string, messages: Chat["messages"], live: Chat["live"] = null): Chat =>
  ({ id, title: id, updated_at: "2026-12-24", messages, live });
const said = (text: string) => ({ role: "user" as const, text });
const replied = (text: string, extra = {}) => ({ role: "assistant" as const, text, ...extra });

beforeEach(() => { vi.useFakeTimers(); resetConversationForTests(); resetNotificationsForTests(); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it("shows a reply as it arrives and keeps the page asked from", async () => {
  const states = [
    chat("a", [said("Hi")], { text: "Hel", steps: ["Reading your notes"] }),
    chat("a", [said("Hi"), replied("Hello")]),
  ];
  const fetcher = vi.fn((url: string, options?: RequestInit) => Promise.resolve(Response.json(
    options?.method === "POST" ? chat("a", [said("Hi")], { text: "", steps: [] })
      : url.endsWith("/a") ? states.shift() : [{ id: "a", title: "a", updated_at: "" }],
  )));
  vi.stubGlobal("fetch", fetcher);
  setDraft("Hi");
  await send("Hi", [], { page: "/applications/app_1", application: "app_1" });
  expect(JSON.parse(String(fetcher.mock.calls[0][1]?.body))).toEqual(
    { focus: { page: "/applications/app_1", application: "app_1" }, text: "Hi", files: [], conversation: null },
  );
  expect(conversationState().selected).toBe("a");
  expect(draftOf(conversationState())).toBe("");
  await vi.advanceTimersByTimeAsync(360);
  expect(conversationState().chats.a.live?.text).toBe("Hel");
  await vi.advanceTimersByTimeAsync(360);
  expect(conversationState().chats.a.messages.map((message) => message.text)).toEqual(["Hi", "Hello"]);
  // Nothing is asked for once it's finished.
  const calls = fetcher.mock.calls.length;
  await vi.advanceTimersByTimeAsync(3000);
  expect(fetcher.mock.calls.length).toBe(calls);
});

it("a message sent from one chat lands there after the student opened another", async () => {
  let release!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn((url: string, options?: RequestInit) => {
    if (options?.method === "POST") return new Promise<Response>((resolve) => { release = resolve; });
    return Promise.resolve(Response.json(url.endsWith("/b") ? chat("b", [said("Older")]) : []));
  }));
  const pending = send("For a new chat", [], {});
  await openChat("b");
  release(Response.json(chat("a", [said("For a new chat"), replied("Done")])));
  await pending;
  expect(conversationState().selected).toBe("b");
  expect(conversationState().chats.a.messages).toHaveLength(2);
});

it("a message that couldn't be sent goes back in the box, and drafts stay with their chat", async () => {
  vi.stubGlobal("fetch", vi.fn((_url: string, options?: RequestInit) => Promise.resolve(
    options?.method === "POST" ? Response.json({ detail: "Connect AI first." }, { status: 400 }) : Response.json(chat("b", [])),
  )));
  setDraft("Please keep me");
  expect(await send("Please keep me", [], {})).toBe(false);
  expect(draftOf(conversationState())).toBe("Please keep me");
  expect(conversationState().error).toBe("Connect AI first.");
  await openChat("b");
  expect(draftOf(conversationState())).toBe("");
  newChat();
  expect(draftOf(conversationState())).toBe("Please keep me");
});

it("tries again, settles a question, and forgets a deleted chat", async () => {
  const bodies: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, options?: RequestInit) => {
    if (options?.method === "POST") bodies.push([url, JSON.parse(String(options.body))]);
    if (url.endsWith("/delete")) return Promise.resolve(Response.json([]));
    if (url.includes("/runs/")) return Promise.resolve(Response.json({ skipped: ["PROFILE.md"] }));
    return Promise.resolve(Response.json(chat("a", [said("Hi"), replied("", { error: "Interrupted" })])));
  }));
  await openChat("a");
  await retry();
  expect(bodies[0]).toEqual(["/api/ai/conversations", { retry: true, text: "", files: [], conversation: "a" }]);
  const changed = vi.fn();
  window.addEventListener("student-workspace:changed", changed);
  await settle("a", "airun_1/undo");
  expect(changed).toHaveBeenCalled(); // the page behind shows it
  expect(conversationState().error).toContain("PROFILE.md");
  await remove("a");
  expect(conversationState()).toMatchObject({ selected: null, chats: {}, list: [] });
});
