import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { conversationState, newConversation, resetConversationForTests, selectConversation, send } from "./conversation";
import { resetNotificationsForTests } from "./notifications";

beforeEach(() => { resetConversationForTests(); resetNotificationsForTests(); });
afterEach(() => vi.unstubAllGlobals());

it("a delayed reply lands in its own conversation with its original target, and context never crosses", async () => {
  let release!: (value: Response) => void;
  const bodies: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", vi.fn((_url: string, options?: RequestInit) => {
    bodies.push(JSON.parse(String(options?.body)));
    if (bodies.length === 1) return new Promise<Response>((resolve) => { release = resolve; });
    return Promise.resolve(Response.json({ id: "airun_b", status: "completed", output: "Reply for B." }));
  }));
  const a = newConversation({ path: "/applications/app_a", label: "this application", application: "app_a" });
  const pending = send("What is due for A?", { path: "/home", label: "Home" });
  // The student moves on and starts another conversation while A is still waiting.
  const b = newConversation(null);
  selectConversation(b);
  release(Response.json({ id: "airun_a", status: "completed", output: "A is due Friday." }));
  await pending;
  await send("Anything for B?", null);
  expect(bodies[0]).toMatchObject({ focus: { focus: "/applications/app_a", application: "app_a" }, history: [] });
  expect(bodies[1]).toMatchObject({ focus: {}, history: [] }); // B carries none of A's turns
  const { conversations, selected } = conversationState();
  expect(selected).toBe(b);
  expect(conversations.find((item) => item.id === a)!.messages.map((m) => m.text)).toEqual(["What is due for A?", "A is due Friday."]);
  expect(conversations.find((item) => item.id === b)!.messages.map((m) => m.text)).toEqual(["Anything for B?", "Reply for B."]);
});

