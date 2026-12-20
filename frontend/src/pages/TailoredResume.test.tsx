import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import TailoredResume from "./TailoredResume";

vi.mock("../PdfView", () => ({
  default: ({ url }: { url: string }) => <div data-testid="pdf-view">{url}</div>,
}));

const ENDPOINT = "/api/applications/example/drafting/tailoring";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("tolerates missing highlights and warnings on existing proposals", async () => {
  const fetch = vi.fn(async (_path: string, _init?: RequestInit) =>
    Response.json({
      starting_points: [{ id: "ver_1", label: "General · Pinned" }],
      binding: "bind_legacy",
      proposal: {
        starting_point: "ver_1",
        preview: true,
        reader_rounds: 1,
        stop: "Readers raised no consequential findings",
        plan: { questions: ["Confirm whether the lab archive is public."] },
        checks: { errors: [], pages: 1, coverage: { covered: 6, missing: 2 } },
        findings: [{ id: "f1", reader: "audience", quote: "Built an archive", comment: "Clarify scope." }],
      },
    }),
  );
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter>
      <TailoredResume endpoint={ENDPOINT} model="gpt-5" />
    </MemoryRouter>,
  );

  expect(await screen.findByText("Starting point General · Pinned")).toBeTruthy();
  expect(screen.getByText("Confirm whether the lab archive is public.")).toBeTruthy();
  expect(screen.getByText("Clarify scope.")).toBeTruthy();
  expect(screen.queryByRole("region", { name: "Key changes" })).toBeNull();
  expect(screen.queryByRole("region", { name: "Advisory warnings" })).toBeNull();
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Save structure as a new version" }).disabled).toBe(false);
});

it("allows preview inspection when blocking errors exist, while disabling save", async () => {
  const fetch = vi.fn(async (_path: string, _init?: RequestInit) =>
    Response.json({
      starting_points: [{ id: "ver_1", label: "Systems · Pinned" }],
      binding: "bind_blocked",
      proposal: {
        starting_point: "ver_1",
        preview: true,
        reader_rounds: 2,
        stop: "Code checks still need review",
        plan: {
          questions: [],
          highlights: ["Moved Lecture Archive ahead of coursework."],
        },
        checks: {
          errors: ["The résumé must fit on one page."],
          warnings: ["Excess whitespace below skills."],
          pages: 2,
          coverage: { covered: 5, missing: 1 },
        },
        findings: [],
      },
    }),
  );
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter>
      <TailoredResume endpoint={ENDPOINT} model="gpt-5" />
    </MemoryRouter>,
  );

  expect(await screen.findByText("The résumé must fit on one page.")).toBeTruthy();
  expect(screen.getByText("Blocked")).toBeTruthy();
  expect(screen.getByText("Warnings")).toBeTruthy();
  expect(screen.queryByText(/save still allowed/i)).toBeNull();
  expect(screen.getByText("Excess whitespace below skills.")).toBeTruthy();
  expect(screen.getByText("Moved Lecture Archive ahead of coursework.")).toBeTruthy();

  const save = screen.getByRole<HTMLButtonElement>("button", { name: "Save structure as a new version" });
  expect(save.disabled).toBe(true);
  fireEvent.click(save);
  expect(fetch.mock.calls.some(([path]) => path.endsWith("/save"))).toBe(false);

  fireEvent.click(screen.getByRole("button", { name: "Show proposed PDF" }));
  expect((await screen.findByTestId("pdf-view")).textContent).toBe(`${ENDPOINT}/preview?bind_blocked`);
  expect(screen.getByRole("button", { name: "Hide PDF" })).toBeTruthy();
});

it("allows saving with advisory warnings only and preserves wording review links", async () => {
  const initial = {
    starting_points: [{ id: "ver_1", label: "ML · Pinned" }],
    binding: null,
    proposal: null,
  };
  const proposed = {
    starting_points: initial.starting_points,
    binding: "bind_ready",
    proposal: {
      starting_point: "ver_1",
      preview: true,
      reader_rounds: 1,
      stop: "Readers raised no consequential findings",
      plan: {
        questions: [],
        highlights: [
          "Highlighted 5.1% WER comparison on noisy classroom audio.",
          "Tailored grouped skills and relevant coursework.",
        ],
      },
      checks: {
        errors: [],
        warnings: ["Weak overlap on container orchestration."],
        pages: 1,
        coverage: { covered: 7, missing: 1 },
      },
      findings: [],
    },
  };
  const saved = {
    ...proposed,
    proposal: {
      ...proposed.proposal,
      saved: {
        version: "ver_2",
        wording_reviews: [
          "/review/wording?request=requests/req_1&version=ver_2",
          "/review/wording?request=requests/req_2&version=ver_2",
        ],
      },
    },
  };

  let state: Record<string, unknown> = initial;
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "POST" && path.endsWith("/tailoring")) {
      state = proposed;
      return Response.json(state);
    }
    if (init?.method === "POST" && path.endsWith("/save")) {
      state = saved;
      return Response.json({ version: "ver_2", wording_reviews: saved.proposal.saved.wording_reviews });
    }
    return Response.json(state);
  });
  vi.stubGlobal("fetch", fetch);

  const onSaved = vi.fn();
  render(
    <MemoryRouter>
      <TailoredResume endpoint={ENDPOINT} model="gpt-5" onSaved={onSaved} />
    </MemoryRouter>,
  );

  fireEvent.change(await screen.findByRole("combobox", { name: "Pinned starting point" }), { target: { value: "ver_1" } });
  fireEvent.click(screen.getByRole("button", { name: "Build résumé proposal" }));

  expect(await screen.findByText("Highlighted 5.1% WER comparison on noisy classroom audio.")).toBeTruthy();
  expect(screen.getByText("Warnings (save still allowed)")).toBeTruthy();
  expect(screen.getByText("Weak overlap on container orchestration.")).toBeTruthy();
  const save = screen.getByRole<HTMLButtonElement>("button", { name: "Save structure as a new version" });
  expect(save.disabled).toBe(false);
  fireEvent.click(save);

  await waitFor(() => expect(fetch.mock.calls.some(([path]) => path.endsWith("/save"))).toBe(true));
  const saveCall = fetch.mock.calls.find(([path]) => path.endsWith("/save"))!;
  expect(JSON.parse(saveCall[1]?.body as string)).toEqual({ binding: "bind_ready" });

  expect((await screen.findByRole("link", { name: "Open the new version" })).getAttribute("href")).toBe("/resumes/ver_2");
  expect(onSaved).toHaveBeenCalledTimes(1);
  expect(screen.getByText("Wording reviews")).toBeTruthy();
  expect(screen.getByText(/Review or revisit suggested wording created with this version/)).toBeTruthy();
  expect(screen.queryByText(/Pending wording review/i)).toBeNull();
  expect(screen.queryByText(/waiting for your decision/i)).toBeNull();
  expect(screen.getByRole("link", { name: "Review suggested wording 1" }).getAttribute("href")).toBe(
    "/review/wording?request=requests/req_1&version=ver_2",
  );
  expect(screen.getByRole("link", { name: "Review suggested wording 2" }).getAttribute("href")).toBe(
    "/review/wording?request=requests/req_2&version=ver_2",
  );
});

it("keeps save disabled without a binding and handles empty wording reviews", async () => {
  const fetch = vi.fn(async (_path: string, _init?: RequestInit) =>
    Response.json({
      starting_points: [{ id: "ver_1", label: "General · Pinned" }],
      binding: null,
      proposal: {
        starting_point: "ver_1",
        preview: true,
        reader_rounds: 1,
        stop: "Readers raised no consequential findings",
        plan: { questions: [] },
        checks: { errors: [], warnings: [], pages: 1, coverage: { covered: 4, missing: 0 } },
        findings: [],
      },
    }),
  );
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter>
      <TailoredResume endpoint={ENDPOINT} model="gpt-5" />
    </MemoryRouter>,
  );

  const save = await screen.findByRole<HTMLButtonElement>("button", { name: "Save structure as a new version" });
  expect(save.disabled).toBe(true);
});

it("notes when a saved tailored version has no pending wording reviews", async () => {
  const fetch = vi.fn(async (_path: string, _init?: RequestInit) =>
    Response.json({
      starting_points: [{ id: "ver_1", label: "General · Pinned" }],
      binding: "bind_saved",
      proposal: {
        starting_point: "ver_1",
        preview: true,
        reader_rounds: 1,
        stop: "Readers raised no consequential findings",
        plan: { questions: [] },
        checks: { errors: [], warnings: [], pages: 1, coverage: { covered: 4, missing: 0 } },
        findings: [],
        saved: { version: "ver_3", wording_reviews: [] },
      },
    }),
  );
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter>
      <TailoredResume endpoint={ENDPOINT} model="gpt-5" />
    </MemoryRouter>,
  );

  expect((await screen.findByRole("link", { name: "Open the new version" })).getAttribute("href")).toBe("/resumes/ver_3");
  expect(screen.getByText("No wording reviews were created.")).toBeTruthy();
});

it("keeps review links available on return without claiming every link is still pending", async () => {
  const fetch = vi.fn(async (_path: string, _init?: RequestInit) =>
    Response.json({
      starting_points: [{ id: "ver_1", label: "General · Pinned" }],
      binding: "bind_saved",
      proposal: {
        starting_point: "ver_1",
        preview: true,
        reader_rounds: 1,
        stop: "Readers raised no consequential findings",
        plan: { questions: [] },
        checks: { errors: [], pages: 1, coverage: { covered: 4, missing: 0 } },
        findings: [],
        saved: {
          version: "ver_4",
          wording_reviews: ["/review/wording?request=requests/req_1&version=ver_4"],
        },
      },
    }),
  );
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter>
      <TailoredResume endpoint={ENDPOINT} model="gpt-5" />
    </MemoryRouter>,
  );

  expect((await screen.findByRole("link", { name: "Review suggested wording 1" })).getAttribute("href")).toBe(
    "/review/wording?request=requests/req_1&version=ver_4",
  );
  expect(screen.queryByText(/Pending/i)).toBeNull();
  expect(screen.queryByText(/waiting for your decision/i)).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("reports save failures without notifying the parent", async () => {
  const onSaved = vi.fn();
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "POST" && path.endsWith("/save")) {
      return Response.json({ detail: "The résumé proposal changed." }, { status: 400 });
    }
    return Response.json({
      starting_points: [{ id: "ver_1", label: "General · Pinned" }],
      binding: "bind_ready",
      proposal: {
        starting_point: "ver_1",
        preview: true,
        reader_rounds: 1,
        stop: "Readers raised no consequential findings",
        plan: { questions: [] },
        checks: { errors: [], pages: 1, coverage: { covered: 4, missing: 0 } },
        findings: [],
      },
    });
  });
  vi.stubGlobal("fetch", fetch);

  render(
    <MemoryRouter>
      <TailoredResume endpoint={ENDPOINT} model="gpt-5" onSaved={onSaved} />
    </MemoryRouter>,
  );

  fireEvent.click(await screen.findByRole("button", { name: "Save structure as a new version" }));
  expect((await screen.findByRole("alert")).textContent).toContain("The résumé proposal changed.");
  expect(onSaved).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Save structure as a new version" })).toBeTruthy();
});

it("sends a student with no pinned starting point to pick one, then back to this application", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ starting_points: [], binding: null, proposal: null })));
  render(
    <MemoryRouter>
      <TailoredResume applicationId="example" endpoint={ENDPOINT} model="gpt-5" />
    </MemoryRouter>,
  );
  const link = await screen.findByRole("link", { name: "Resumes" });
  expect(link.getAttribute("href")).toBe("/resumes?pick=example");
});

it("opens the wording review of a saved version on the application page", async () => {
  const review = "/review/wording?request=requests%2Fr1&version=ver_2";
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        starting_points: [{ id: "ver_1", label: "General · Pinned" }],
        binding: "bind",
        proposal: {
          starting_point: "ver_1", preview: true, reader_rounds: 1, stop: "Done", plan: {},
          checks: { errors: [], pages: 1, coverage: { covered: 1, missing: 0 } }, findings: [],
          saved: { version: "ver_2", wording_reviews: [review] },
        },
      }),
    ),
  );
  render(
    <MemoryRouter>
      <TailoredResume applicationId="example" endpoint={ENDPOINT} model="gpt-5" />
    </MemoryRouter>,
  );
  const link = await screen.findByRole("link", { name: "Review suggested wording 1" });
  expect(link.getAttribute("href")).toBe(`/applications/example?wording=${encodeURIComponent(review)}#wording`);
});

it("shows the evidence behind each bullet, cited apart from inferred, with later changes flagged", async () => {
  vi.stubGlobal("fetch", vi.fn(async () =>
    Response.json({
      starting_points: [{ id: "ver_1", label: "General · Pinned" }],
      binding: "bind_1",
      proposal: {
        starting_point: "ver_1", preview: true, reader_rounds: 1, stop: "Readers raised no consequential findings",
        plan: {}, checks: { errors: [], pages: 1, coverage: { covered: 6, missing: 2 } }, findings: [],
      },
      bullet_evidence: [
        {
          bullet_id: "b1",
          text: "Built a Python parser that handles a file in 12 ms.",
          claims: [
            {
              claim_id: "c1", how: "cited", project: "Synthetic parser", text: "Python parser: 12 ms per file", caveats: "Linux only", scope: "Results",
              source: "https://github.com/synthetic-owner/synth-engine/blob/aaaaaaa/PARSER.md#L5", commit: "a".repeat(40),
              changed: ["You rejected this claim since."], notes: { implementation: "I wrote the tokenizer." },
            },
            {
              claim_id: "c2", how: "inferred", project: "Synthetic parser", text: "Lexer: 12 ms warm", caveats: "unknown", scope: "Results",
              source: null, commit: null, changed: [], notes: {},
            },
          ],
        },
      ],
    }),
  ));
  render(<MemoryRouter><TailoredResume endpoint={ENDPOINT} model="gpt-5" /></MemoryRouter>);
  expect(await screen.findByText("Evidence behind the bullets")).toBeTruthy();
  expect(screen.getByText("Cited")).toBeTruthy();
  expect(screen.getByText("Inferred match")).toBeTruthy();
  expect(screen.getByText(/caveat: Linux only/)).toBeTruthy();
  expect(screen.getByText(`source at ${"a".repeat(7)}`).getAttribute("href")).toContain("/blob/");
  expect(screen.getByText(/You rejected this claim since\. The saved draft wasn't changed\./)).toBeTruthy();
  expect(screen.getByText("What you built yourself: I wrote the tokenizer.")).toBeTruthy();
});
