import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import AddPosting, { statedDay } from "./AddPosting";
import type { Options } from "./client";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const draft = { draft_id: "draft_1", kind: "text", text: "Synthetic Robotics, Hardware Intern", link: null, path: "opportunities/drafts/draft_1" };

function serve(run: () => Response) {
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "POST") calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url === "/api/ai/runs") return Promise.resolve(run());
    if (url.endsWith("/add/drafts")) return Promise.resolve(Response.json(method === "POST" ? draft : []));
    if (url.endsWith("/finish")) return Promise.resolve(Response.json({ status: "added", opportunity_id: "opp_1" }));
    return Promise.resolve(Response.json([]));
  }));
  return calls;
}

const options = { engagement_types: ["internship", "co_op", "full_time", "unknown"] } as unknown as Options;

async function paste(onAdded = vi.fn()) {
  render(<AddPosting options={options} onAdded={onAdded} />);
  fireEvent.click(screen.getByRole("tab", { name: "Text" }));
  fireEvent.change(screen.getByLabelText("Posting text"), { target: { value: draft.text } });
  fireEvent.click(screen.getByRole("button", { name: "Read the posting" }));
  await screen.findByLabelText("Name");
  return onAdded;
}

it("fills the details from the pasted posting, ready to add", async () => {
  const calls = serve(() => Response.json({
    status: "completed",
    output: { fields: { title: "Hardware Intern", employer: "Synthetic Robotics", location: "Los Angeles, CA", deadline: "February 1, 2027 at 11:59 PM", posting_type: "Summer Internship" } },
  }));
  const onAdded = await paste();
  await waitFor(() => expect(screen.getByLabelText("Name")).toHaveProperty("value", "Hardware Intern"));
  fireEvent.click(screen.getByRole("button", { name: "Add to your board" }));
  await waitFor(() => expect(onAdded).toHaveBeenCalledWith("opp_1"));
  expect(calls.find((call) => call.url === "/api/ai/runs")?.body).toEqual({ kind: "posting", text: draft.text });
  expect(calls.find((call) => call.url.endsWith("/finish"))?.body).toEqual({
    name: "Hardware Intern", organization: "Synthetic Robotics", location: "Los Angeles, CA", deadline: "2027-02-01", engagement_type: "internship",
  });
});

it("moves a posting pasted where its link goes to the text box", () => {
  serve(() => Response.json({}));
  render(<AddPosting options={options} onAdded={vi.fn()} />);
  fireEvent.paste(screen.getByLabelText("Link"), { clipboardData: { getData: () => "https://example.com/jobs/1" } });
  expect(screen.queryByLabelText("Posting text")).toBeNull();
  fireEvent.paste(screen.getByLabelText("Link"), { clipboardData: { getData: () => "Hardware Intern\nSynthetic Robotics" } });
  expect(screen.getByLabelText("Posting text")).toHaveProperty("value", "Hardware Intern\nSynthetic Robotics");
});

it("leaves the details to the student when AI can't read it", async () => {
  serve(() => Response.json({ detail: "Connect an AI provider first." }, { status: 409 }));
  await paste();
  expect(await screen.findByText(/Check the details/)).toBeTruthy();
  expect(screen.getByLabelText("Name")).toHaveProperty("value", "");
});

it("takes a deadline only when the posting gives the whole date", () => {
  expect(statedDay("2027-01-15T23:59")).toBe("2027-01-15");
  expect(statedDay("Closes Jan 15th, 2027")).toBe("2027-01-15");
  expect(statedDay("January 15")).toBe("");
  expect(statedDay("Rolling")).toBe("");
});
