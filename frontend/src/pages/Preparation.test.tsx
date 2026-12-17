import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import type { Failure, FullApplication, PreparationJob, PreparationStep, PreparationView } from "../api";
import { resetAssistantStore } from "../assistantStore";
import { resetDraftStore } from "../draftStore";
import { setPreparationRecord } from "../preparationStore";
import ApplicationPage from "./ApplicationPage";
import Applications from "./Applications";
import Home from "./Home";

vi.mock("./Studio", () => ({ default: () => null }));

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  resetDraftStore();
  resetAssistantStore();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const APP_ID = "app_prep_111111111111";

function makeStep(overrides: Partial<PreparationStep> & { id: string; title: string }): PreparationStep {
  return {
    ai: false,
    status: "pending",
    message: "",
    needs_review: false,
    produced: {},
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

function makeSteps(overrides: Record<string, Partial<PreparationStep>> = {}): PreparationStep[] {
  const base: [string, string, boolean][] = [
    ["posting", "Use the posting", false],
    ["form_scan", "Scan the application form", false],
    ["resume_choice", "Choose a starting résumé", false],
    ["tailor", "Tailor a new résumé version", true],
    ["documents", "Draft requested documents", true],
    ["answers", "Draft answers", true],
    ["attach", "Attach the résumé PDF", false],
    ["package", "Save the package for review", false],
  ];
  return base.map(([id, title, ai]) => makeStep({ id, title, ai, ...(overrides[id] ?? {}) }));
}

function makeJob(overrides: Partial<PreparationJob> = {}): PreparationJob {
  const steps = overrides.steps ?? makeSteps({
    posting: { status: "done", message: "Using saved posting." },
    form_scan: { status: "done", message: "Scanned 4 fields." },
    resume_choice: { status: "done", message: "Using pinned résumé." },
    tailor: { status: "running" },
  });
  const done = steps.filter((s) => s.status === "done" || s.status === "skipped").length;
  return {
    job_id: "prep_0123456789abcdef",
    application_id: APP_ID,
    status: "running",
    active: true,
    cancel_requested: false,
    trigger: "automatic",
    created_at: "2026-12-15T10:00:00Z",
    updated_at: "2026-12-15T10:00:05Z",
    based_on: {
      application_updated_at: "2026-12-15T10:00:00Z",
      posting_sha256: "abc",
      package_hash: null,
    },
    ai: { source: "chatgpt", model: "gpt-5.2" },
    paused: null,
    error: null,
    progress: { done, total: steps.length },
    steps,
    blockers: [],
    questions: [],
    links: {
      resume_version: null,
      resume_pdf: null,
      document: null,
      package_hash: null,
      answers: 0,
      unscanned: false,
    },
    ...overrides,
  };
}

function makeApp(overrides: Partial<FullApplication> = {}): FullApplication {
  return {
    application_id: APP_ID,
    title: "Sensor Systems Intern",
    path: "applications/acme-sensor-intern",
    opportunity_id: "opp_1",
    opportunity: { id: "opp_1", title: "Sensor Systems Intern", organization: "Acme Labs", link: "https://acme.example/apply" },
    link: "https://acme.example/apply",
    posting: { text: "Build sensor firmware.", kind: "full", copied_at: "2026-12-15T10:00:00Z" },
    status: "in-progress",
    history: [{ status: "in-progress", on: "2026-12-15", interview_on: null, note: null }],
    interview_on: null,
    deadline: null,
    effective_deadline: null,
    next_action: null,
    resume: null,
    archived: false,
    open: true,
    notes: [],
    updated_at: "2026-12-15T10:00:00Z",
    requests: [],
    request_problems: [],
    files: [],
    submissions: [],
    suggested_action: "Prepare application",
    preparation: null,
    ...overrides,
  };
}

const wordingReview = { version_id: "ver_tailored", resume_name: "Hardware", version: "Tailored", section: null, pages_now: 1, rows: [] };

describe("one-click application preparation", () => {
  it("starts from a role on Home, navigates straight to ApplicationPage, and shows preparation without a second start call", async () => {
    const runningJob = makeJob();
    const createdApp = makeApp({
      preparation: {
        job_id: runningJob.job_id,
        status: "running",
        progress: runningJob.progress,
        questions: 0,
        updated_at: runningJob.updated_at,
      },
    });
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes/recent") return Response.json([]);
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url.startsWith("/api/applications?for_home=true")) {
        return Response.json({ applications: [], problems: [], duplicates: [], folders: [], statuses: [] });
      }
      if (url === "/api/tools/opportunity-discovery/collection-progress") return Response.json({ status: "idle" });
      if (url.startsWith("/api/tools/opportunity-discovery/home")) {
        return Response.json({
          items: [
            {
              opportunity_id: "opp_1",
              title: "Sensor Systems Intern",
              organization: "Acme Labs",
              location_text: "Remote",
              compensation_text: "$35/hr",
              canonical_url: "https://acme.example/apply",
              why: "Good fit.",
              deadline: null,
              urgent: false,
              posted_on: null,
              found_at: "2026-12-15T09:00:00Z",
              changed_at: null,
              company_id: null,
              contact_count: 0,
              watched: false,
              assessment: null,
              assessment_state: null,
            },
          ],
          window: "3d",
          baseline: null,
          as_of: "2026-12-15T10:00:00Z",
          collection: {},
          evaluation: null,
          auto_evaluate: true,
          errors: {},
          follow_ups: [],
          drafts: [],
        });
      }
      if (url === "/api/tools/opportunity-discovery/add/collected" && init?.method === "POST") {
        return Response.json({ status: "added", opportunity_id: "opp_1", reason: null });
      }
      if (url === "/api/applications" && init?.method === "POST") {
        return Response.json(createdApp);
      }
      if (url === `/api/applications/${APP_ID}`) return Response.json(createdApp);
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: runningJob, auto_prepare: true, ai_connected: true } satisfies PreparationView);
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={["/home"]}>
        <Routes>
          <Route path="/home" element={<Home />} />
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const startBtn = await screen.findByRole("button", { name: "Start application" });
    fireEvent.click(startBtn);

    expect(await screen.findByRole("heading", { name: "Application preparation" })).toBeTruthy();
    expect(await screen.findByText("3/8 steps")).toBeTruthy();
    expect(screen.getByText("Tailor a new résumé version")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();

    // Must never send a second POST .../preparation/start automatically.
    expect(fetchSpy.mock.calls.some(([u]) => String(u).endsWith("/preparation/start"))).toBe(false);
  });

  it("keeps polling after failures and opens the working résumé as soon as it exists", async () => {
    vi.useFakeTimers();
    const running = makeJob();
    const tailored = makeJob({
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done", produced: { version_id: "ver_working" } },
        documents: { status: "running" },
      }),
      links: { ...running.links, resume_version: { version_id: "ver_working", label: "Working copy" } },
    });
    const recovered = makeJob({ ...tailored, progress: { done: 5, total: 8 } });
    const responses = [running, null, tailored, null, null, null, recovered];
    let calls = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        const job = responses[calls++];
        return job
          ? Response.json({ job, auto_prepare: true, ai_connected: true } satisfies PreparationView)
          : Response.json({ detail: "Preparation file is in use." }, { status: 500 });
      }
      return Response.json([]);
    }));
    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const advance = () => act(() => vi.advanceTimersByTimeAsync(1500));
    await act(async () => {});
    expect(screen.getByText("Working résumé is being prepared…")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Open working résumé in Studio" })).toBeNull();
    await advance();
    expect(calls).toBe(2);
    expect(screen.queryByText("Preparation file is in use.")).toBeNull();
    expect(screen.getByText("3/8 steps")).toBeTruthy();

    await advance();
    expect(screen.getByText("4/8 steps")).toBeTruthy();
    expect(screen.queryByText("Working résumé is being prepared…")).toBeNull();
    const link = screen.getByRole("link", { name: "Open working résumé in Studio" });
    expect(link.getAttribute("href")).toBe("/resumes/ver_working");

    await advance();
    await advance();
    expect(calls).toBe(5);
    expect(screen.queryByText("Preparation file is in use.")).toBeNull();
    await advance();
    expect(screen.getByRole("alert").textContent).toContain("Preparation file is in use.");
    await advance();
    expect(calls).toBe(7);
    expect(screen.queryByText("Preparation file is in use.")).toBeNull();
    expect(screen.getByText("5/8 steps")).toBeTruthy();
  });

  it("polls every 1.5s while running, stops when finished, and aborts/clears on unmount", async () => {
    vi.useFakeTimers();
    const runningJob = makeJob();
    const doneJob = makeJob({
      status: "ready_for_review",
      active: false,
      updated_at: "2026-12-15T10:00:10Z",
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done" },
        documents: { status: "skipped" },
        answers: { status: "done" },
        attach: { status: "done" },
        package: { status: "done" },
      }),
      progress: { done: 8, total: 8 },
    });

    let pollCount = 0;
    const signals: AbortSignal[] = [];
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        if (init?.signal) signals.push(init.signal);
        pollCount += 1;
        return Response.json({
          job: pollCount >= 2 ? doneJob : runningJob,
          auto_prepare: true,
          ai_connected: true,
        } satisfies PreparationView);
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(pollCount).toBe(1);
    expect(screen.getByText("3/8 steps")).toBeTruthy();

    // Advance 1500ms -> second poll returns ready_for_review.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(pollCount).toBe(2);
    expect(screen.getByText("8/8 steps")).toBeTruthy();

    // Advance further -> polling has stopped.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(pollCount).toBe(2);

    // Unmount while running aborts signal and stops polling.
    cleanup();
    pollCount = 0;
    signals.length = 0;
    const fetchRunning = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        if (init?.signal) signals.push(init.signal);
        pollCount += 1;
        return Response.json({ job: runningJob, auto_prepare: true, ai_connected: true });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchRunning);

    const mounted = render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(pollCount).toBe(1);
    mounted.unmount();
    expect(signals[0]?.aborted).toBe(true);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(pollCount).toBe(1);
  });

  it("navigating away and back shows the same job without calling POST start", async () => {
    const waitingJob = makeJob({ status: "waiting_for_student", active: false });
    const fetchSpy = vi.fn(async (url: string) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: waitingJob, auto_prepare: true, ai_connected: true });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <nav>
          <Link to="/other">Leave</Link>
          <Link to={`/applications/${APP_ID}`}>Return</Link>
        </nav>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          <Route path="/other" element={<div>Other screen</div>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("3/8 steps")).toBeTruthy();
    fireEvent.click(screen.getByRole("link", { name: "Leave" }));
    expect(await screen.findByText("Other screen")).toBeTruthy();

    fireEvent.click(screen.getByRole("link", { name: "Return" }));
    expect(await screen.findByText("3/8 steps")).toBeTruthy();

    expect(fetchSpy.mock.calls.some(([u]) => String(u).endsWith("/preparation/start"))).toBe(false);
  });

  it("renders all unresolved blockers together, submits answer and do-myself without wiping other inputs", async () => {
    const q1 = {
      id: "field:q_work_auth",
      kind: "question" as const,
      field_id: "q_work_auth",
      label: "Work authorization",
      message: "Required by employer.",
      resolved: false,
      resolution: null,
    };
    const q2 = {
      id: "field:q_start_date",
      kind: "question" as const,
      field_id: "q_start_date",
      label: "Earliest start date",
      message: "Required question.",
      resolved: false,
      resolution: null,
    };
    let currentView: PreparationView = {
      job: makeJob({
        status: "waiting_for_student",
        active: false,
        blockers: [q1, q2],
        questions: [q1, q2],
      }),
      auto_prepare: true,
      ai_connected: true,
    };
    const answerBodies: unknown[] = [];

    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) return Response.json(currentView);
      if (url === `/api/applications/${APP_ID}/preparation/answer` && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { blocker_id: string; value?: string; do_myself?: boolean };
        answerBodies.push(body);
        const remaining = currentView.job!.questions.filter((q) => q.id !== body.blocker_id);
        currentView = {
          ...currentView,
          job: makeJob({
            status: remaining.length ? "waiting_for_student" : "running",
            active: remaining.length === 0,
            blockers: [q1, q2].map((q) =>
              remaining.some((r) => r.id === q.id)
                ? q
                : { ...q, resolved: true, resolution: body.do_myself ? "do_myself" : "answered" },
            ),
            questions: remaining,
          }),
        };
        return Response.json(currentView);
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const authInput = (await screen.findByRole("textbox", { name: /Work authorization/ })) as HTMLInputElement;
    const dateInput = screen.getByRole("textbox", { name: /Earliest start date/ }) as HTMLInputElement;

    fireEvent.change(authInput, { target: { value: "Authorized to work" } });
    fireEvent.change(dateInput, { target: { value: "May 2027" } });

    const submitButtons = screen.getAllByRole("button", { name: "Submit answer" });
    fireEvent.click(submitButtons[0]);

    await waitFor(() => expect(answerBodies).toHaveLength(1));
    expect(answerBodies[0]).toEqual({
      blocker_id: "field:q_work_auth",
      value: "Authorized to work",
      job_id: "prep_0123456789abcdef",
    });

    // Remaining question still holds what the student typed.
    expect((screen.getByRole("textbox", { name: /Earliest start date/ }) as HTMLInputElement).value).toBe("May 2027");
    expect(screen.queryByRole("textbox", { name: /Work authorization/ })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Do this myself" }));
    await waitFor(() => expect(answerBodies).toHaveLength(2));
    expect(answerBodies[1]).toEqual({
      blocker_id: "field:q_start_date",
      do_myself: true,
      job_id: "prep_0123456789abcdef",
    });
  });

  it("shows no-AI notice with Connect/Open Workspace/Dismiss, paused reason and stopped steps, and Retry", async () => {
    let retried = false;
    const pausedJob = makeJob({
      status: "paused",
      active: false,
      paused: {
        reason: "disconnected",
        message: "AI isn't connected. Connect ChatGPT or an API key, then select Retry.",
        actions: ["reconnect", "open_workspace"],
        retry_after: null,
        steps: ["tailor", "documents"],
      },
      resume: {
        available: true,
        steps: ["tailor", "documents"],
        count: 2,
        paid_calls_expected: 1,
        reason: "disconnected",
      },
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "paused", message: "AI isn't connected." },
        documents: { status: "paused", message: "AI isn't connected." },
      }),
    });
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: pausedJob, auto_prepare: true, ai_connected: false });
      }
      if (url === `/api/applications/${APP_ID}/preparation/retry` && init?.method === "POST") {
        retried = true;
        return Response.json({
          job: makeJob({ status: "running", active: true, paused: null }),
          auto_prepare: true,
          ai_connected: true,
        });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("No AI agent connected. Automatic drafts are paused.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Reconnect AI" }).getAttribute("href")).toBe("/assistant");
    expect(screen.getByRole("link", { name: "Open Workspace" }).getAttribute("href")).toBe("/workspace");
    expect(screen.getByText(/Paused \(AI not connected\)/)).toBeTruthy();
    expect(screen.getByText(/Stopped steps: Tailor a new résumé version, Draft requested documents/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(retried).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("No AI agent connected. Automatic drafts are paused.")).toBeNull();
    expect(retried).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Resume unfinished work (2 steps)" }));
    await waitFor(() => expect(retried).toBe(true));
  });

  it("shows single Prepare action and no-AI notice when job is null and AI disconnected", async () => {
    const startCalls: string[] = [];
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: null, auto_prepare: false, ai_connected: false });
      }
      if (url === `/api/applications/${APP_ID}/preparation/start` && init?.method === "POST") {
        startCalls.push(url);
        return Response.json({ job: makeJob(), auto_prepare: false, ai_connected: false });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("No AI agent connected. Automatic drafts are paused.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Connect AI" }).getAttribute("href")).toBe("/assistant");
    expect(screen.getByRole("link", { name: "Open Workspace" }).getAttribute("href")).toBe("/workspace");
    const prepBtn = screen.getByRole("button", { name: "Prepare application" });
    fireEvent.click(prepBtn);
    await waitFor(() => expect(startCalls).toHaveLength(1));
  });

  it("renders ready_for_review links, needs_review note, starting résumé choice, and never auto-confirms or submits", async () => {
    const readyJob = makeJob({
      status: "ready_for_review",
      active: false,
      progress: { done: 8, total: 8 },
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done", needs_review: true, produced: { version_id: "ver_tailored" } },
        documents: { status: "done", needs_review: true },
        answers: { status: "done" },
        attach: { status: "done" },
        package: { status: "done" },
      }),
      links: {
        resume_version: { version_id: "ver_tailored", label: "Hardware · Tailored" },
        resume_pdf: "applications/acme/Hardware Tailored.pdf",
        document: { title: "Cover letter", origin: "ai" },
        package_hash: "f".repeat(64),
        answers: 5,
        unscanned: false,
      },
    });
    const resumeChoices: string[] = [];
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") {
        return Response.json([
          {
            id: "res_1",
            name: "Hardware",
            archived: false,
            created_at: "2026-12-01",
            updated_at: "2026-12-01",
            versions: [
              { id: "ver_pin_1", name: "Base v1", template: "classic", updated_at: "2026-12-01", pinned: true, used_by: [] },
              { id: "ver_pin_2", name: "Firmware v2", template: "classic", updated_at: "2026-12-02", pinned: true, used_by: [] },
            ],
          },
        ]);
      }
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: readyJob, auto_prepare: true, ai_connected: true });
      }
      if (url === `/api/applications/${APP_ID}/preparation/resume-choice` && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { version_id: string };
        resumeChoices.push(body.version_id);
        return Response.json({ job: makeJob({ status: "running", active: true }), auto_prepare: true, ai_connected: true });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    // The tailored version ended needing review, and its link is there all the same.
    const studioLink = await screen.findByRole("link", { name: "Open working résumé in Studio" });
    expect(studioLink.getAttribute("href")).toBe("/resumes/ver_tailored");
    expect(screen.getByText(/Hardware · Tailored/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Hardware Tailored.pdf" }).getAttribute("href")).toContain(
      encodeURIComponent("applications/acme/Hardware Tailored.pdf"),
    );
    expect(screen.getByRole("link", { name: "Open document draft" }).getAttribute("href")).toBe(
      `/applications/${APP_ID}#documents`,
    );
    expect(screen.getByRole("link", { name: "Review answers" }).getAttribute("href")).toBe(
      `/applications/${APP_ID}#answers`,
    );
    expect(screen.getByText(/5 answers/)).toBeTruthy();
    expect(screen.getAllByText("Needs review")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Use a different starting résumé" }));
    const select = screen.getByRole("combobox", { name: "Starting résumé" });
    fireEvent.change(select, { target: { value: "ver_pin_2" } });
    fireEvent.click(screen.getByRole("button", { name: "Tailor from this résumé" }));

    await waitFor(() => expect(resumeChoices).toEqual(["ver_pin_2"]));
    expect(fetchSpy.mock.calls.some(([u]) => String(u).includes("/confirm") || String(u).includes("/submit"))).toBe(false);
  });

  it("cancels a running job via POST cancel", async () => {
    let cancelled = false;
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
      }
      if (url === `/api/applications/${APP_ID}/preparation/cancel` && init?.method === "POST") {
        cancelled = true;
        return Response.json({
          job: makeJob({ status: "cancelled", active: false }),
          auto_prepare: true,
          ai_connected: true,
        });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const cancelBtn = await screen.findByRole("button", { name: "Cancel" });
    fireEvent.click(cancelBtn);

    await waitFor(() => expect(cancelled).toBe(true));
    expect(screen.getAllByText("Cancelled").length).toBeGreaterThan(0);
  });

  it("ignores out-of-order poll responses", async () => {
    vi.useFakeTimers();
    let resolveSlowPoll!: (resp: Response) => void;
    let pollIdx = 0;
    const initialRunning = makeJob({
      steps: makeSteps({ posting: { status: "done" }, form_scan: { status: "running" } }),
    });
    const stalePollJob = makeJob({
      steps: makeSteps({ posting: { status: "done" }, form_scan: { status: "running" } }),
    });
    const newerCancelJob = makeJob({
      status: "cancelled",
      active: false,
      steps: makeSteps({ posting: { status: "done" }, form_scan: { status: "done" }, resume_choice: { status: "done" } }),
    });

    const fetchSpy = vi.fn((url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Promise.resolve(Response.json([]));
      if (url === `/api/applications/${APP_ID}`) return Promise.resolve(Response.json(makeApp()));
      if (url === `/api/applications/${APP_ID}/preparation/cancel` && init?.method === "POST") {
        return Promise.resolve(Response.json({ job: newerCancelJob, auto_prepare: true, ai_connected: true }));
      }
      if (url === `/api/applications/${APP_ID}/preparation`) {
        pollIdx += 1;
        if (pollIdx === 1) {
          return Promise.resolve(Response.json({ job: initialRunning, auto_prepare: true, ai_connected: true }));
        }
        return new Promise<Response>((resolve) => {
          resolveSlowPoll = resolve;
        });
      }
      return Promise.resolve(Response.json({}));
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("1/8 steps")).toBeTruthy();

    // Trigger poll #2 (slow, stays pending).
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    expect(pollIdx).toBe(2);

    // Click Cancel while slow poll #2 is in flight -> newer response shows cancelled (3/8 steps).
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("3/8 steps")).toBeTruthy();
    expect(screen.getAllByText("Cancelled").length).toBeGreaterThan(0);

    // Now resolve the older slow poll #2 with 1/8 running -> must be ignored!
    await act(async () => {
      resolveSlowPoll(Response.json({ job: stalePollJob, auto_prepare: true, ai_connected: true }));
      await Promise.resolve();
    });
    expect(screen.getByText("3/8 steps")).toBeTruthy();
    expect(screen.getAllByText("Cancelled").length).toBeGreaterThan(0);
  });

  it("shows running and waiting preparation indicators in App shell and Applications list", async () => {
    const apps = [
      makeApp({
        application_id: "app_run",
        title: "Running Role",
        path: "applications/running-role",
        preparation: {
          job_id: "prep_1111111111111111",
          status: "running",
          progress: { done: 4, total: 8 },
          questions: 0,
          updated_at: "2026-12-15T10:00:00Z",
        },
      }),
      makeApp({
        application_id: "app_wait",
        title: "Waiting Role",
        path: "applications/waiting-role",
        preparation: {
          job_id: "prep_2222222222222222",
          status: "waiting_for_student",
          progress: { done: 5, total: 8 },
          questions: 2,
          updated_at: "2026-12-15T10:00:00Z",
        },
      }),
    ];

    const fetchSpy = vi.fn(async (url: string) => {
      if (url === "/api/sections") {
        return Response.json([{ id: "applications", label: "Applications", path: "/applications", error: null }]);
      }
      if (url.startsWith("/api/applications")) {
        return Response.json({
          applications: apps,
          problems: [],
          duplicates: [],
          folders: [],
          statuses: ["not-started", "in-progress"],
        });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={["/applications"]}>
        <App />
      </MemoryRouter>,
    );

    const nav = screen.getByRole("navigation", { name: "Sections" });
    expect(await within(nav).findByRole("link", { name: "Preparing 4/8: Running Role" })).toBeTruthy();
    expect(within(nav).getByRole("link", { name: "Needs input (2): Waiting Role" })).toBeTruthy();

    const banner = screen.getByLabelText("Active preparation");
    expect(within(banner).getByRole("link", { name: "Running Role" }).getAttribute("href")).toBe("/applications/app_run");
    expect(within(banner).getByRole("link", { name: "Waiting Role" }).getAttribute("href")).toBe("/applications/app_wait");

    cleanup();
    resetDraftStore();

    render(
      <MemoryRouter initialEntries={["/applications"]}>
        <Routes>
          <Route path="/applications" element={<Applications />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText("Preparing 4/8")).toBeTruthy();
    expect(screen.getByText("Needs input (2)")).toBeTruthy();
  });

  it("refreshes the drafting part of the application page when preparation advances without clobbering unsaved typing", async () => {
    vi.useFakeTimers();
    const url = "https://company.example/apply";
    const fieldBase = {
      kind: "text",
      multiple: false,
      required: true,
      options: [],
      disabled: false,
      hidden: false,
      offscreen: false,
      voluntary: false,
      never_held: false,
      private: null,
      action: url,
      attestation: false,
      max_length: null,
    };

    const draftInitial = {
      saved_url: url,
      hash: "1".repeat(64),
      confirmed: false,
      valid: true,
      selectable_files: [],
      package: {
        url,
        files: [],
        warnings: [],
        answers: { q_why: "", q_exp: "" },
        resume: null,
        fields: [
          { ...fieldBase, id: "q_why", identity: "id_why", label: "Why this company?" },
          { ...fieldBase, id: "q_exp", identity: "id_exp", label: "Relevant experience" },
        ],
      },
    };
    const draftUpdated = {
      ...draftInitial,
      hash: "2".repeat(64),
      selectable_files: [{ path: "applications/acme/Tailored.pdf" }],
      package: {
        ...draftInitial.package,
        files: [{ path: "applications/acme/Tailored.pdf", name: "Tailored.pdf", sha256: "b".repeat(64) }],
        answers: { q_why: "Student typed value?", q_exp: "AI drafted experience." },
      },
    };

    const jobRunning = makeJob({
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done" },
        documents: { status: "skipped" },
        answers: { status: "running" },
      }),
    });
    const jobAnswersDone = makeJob({
      status: "ready_for_review",
      active: false,
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done" },
        documents: { status: "skipped" },
        answers: { status: "done" },
        attach: { status: "done" },
        package: { status: "done" },
      }),
      progress: { done: 8, total: 8 },
    });

    setPreparationRecord(APP_ID, "Sensor Systems Intern", jobRunning);

    let prepPoll = 0;
    let draftAdvanced = false;
    const fetchSpy = vi.fn(async (path: string) => {
      if (path === "/api/studio/resumes") return Response.json([]);
      if (path === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (path.endsWith("/ai/settings")) return Response.json({ chatgpt: false, api_key: false });
      if (path.endsWith("/tailoring")) return Response.json({ starting_points: [], proposal: null });
      if (path.endsWith("/document")) return Response.json({ document: null, files: [] });
      if (path.endsWith("/form-map")) return Response.json({ map: null });
      if (path.endsWith("/preparation")) {
        prepPoll += 1;
        if (prepPoll >= 2) {
          draftAdvanced = true;
          return Response.json({ job: jobAnswersDone, auto_prepare: true, ai_connected: true });
        }
        return Response.json({ job: jobRunning, auto_prepare: true, ai_connected: true });
      }
      return Response.json(draftAdvanced ? draftUpdated : draftInitial);
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    for (let i = 0; i < 10; i += 1) {
      await act(async () => {
        await Promise.resolve();
      });
    }

    const whyBox = screen.getByRole<HTMLTextAreaElement>("textbox", { name: /Why this company\?/ });
    const expBox = screen.getByRole<HTMLTextAreaElement>("textbox", { name: /Relevant experience/ });
    fireEvent.change(whyBox, { target: { value: "My unsaved answer" } });

    // Advance 1.5s so preparation finishes answers + attach and DraftApplication refreshes.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    for (let i = 0; i < 6; i += 1) {
      await act(async () => {
        await Promise.resolve();
      });
    }

    expect(whyBox.value).toBe("My unsaved answer");
    expect(expBox.value).toBe("AI drafted experience.");
  });

  it("shows failed and interrupted reasons with stopped steps and Retry, and never auto-retries", async () => {
    const failedJob = makeJob({
      status: "failed",
      active: false,
      error: {
        reason: "workspace_error",
        message: "Form parser encountered an unexpected error.",
        actions: ["open_workspace", "retry"],
        retry_after: null,
        step: "form_scan",
      },
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "failed", message: "Form parser encountered an unexpected error." },
      }),
    });
    const interruptedJob = makeJob({
      status: "interrupted",
      active: false,
      error: null,
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "failed", message: "Stopped when Student Workspace closed. Retry to continue." },
      }),
    });

    let currentJob = failedJob;
    let retryCount = 0;
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: currentJob, auto_prepare: true, ai_connected: true });
      }
      if (url === `/api/applications/${APP_ID}/preparation/retry` && init?.method === "POST") {
        retryCount += 1;
        return Response.json({ job: makeJob({ status: "running", active: true }), auto_prepare: true, ai_connected: true });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    const first = render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect((await screen.findAllByText("Failed")).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Form parser encountered an unexpected error\./).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Stopped steps: Scan the application form/)).toBeTruthy();
    expect(retryCount).toBe(0);

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retryCount).toBe(1));

    first.unmount();
    resetDraftStore();
    currentJob = interruptedJob;
    retryCount = 0;

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect((await screen.findAllByText("Interrupted")).length).toBeGreaterThan(0);
    expect(screen.getByText(/Stopped steps: Tailor a new résumé version/)).toBeTruthy();
    expect(retryCount).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retryCount).toBe(1));
  });

  it("saves a role without creating an application, and starts from a link into preparation", async () => {
    const runningJob = makeJob();
    const createdApp = makeApp({
      preparation: {
        job_id: runningJob.job_id,
        status: "running",
        progress: runningJob.progress,
        questions: 0,
        updated_at: runningJob.updated_at,
      },
    });
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes/recent") return Response.json([]);
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === "/api/applications" && init?.method === "POST") return Response.json(createdApp);
      if (url.startsWith("/api/applications?for_home=true") || url === "/api/applications") {
        return Response.json({ applications: [], problems: [], duplicates: [], folders: [], statuses: [] });
      }
      if (url === "/api/tools/opportunity-discovery/collection-progress") return Response.json({ status: "idle" });
      if (url.startsWith("/api/tools/opportunity-discovery/home")) {
        return Response.json({
          items: [
            {
              opportunity_id: "opp_save",
              title: "Save Only Role",
              organization: "Beta Labs",
              location_text: "Remote",
              compensation_text: null,
              canonical_url: "https://beta.example/role",
              why: "Matches.",
              deadline: null,
              urgent: false,
              posted_on: null,
              found_at: "2026-12-15T09:00:00Z",
              changed_at: null,
              company_id: null,
              contact_count: 0,
              watched: false,
              assessment: null,
              assessment_state: null,
            },
          ],
          window: "3d",
          baseline: null,
          as_of: "2026-12-15T10:00:00Z",
          collection: {},
          evaluation: null,
          auto_evaluate: true,
          errors: {},
          follow_ups: [],
          drafts: [],
        });
      }
      if (url === "/api/tools/opportunity-discovery/add/collected" && init?.method === "POST") {
        return Response.json({ status: "added", opportunity_id: "opp_save", reason: null });
      }
      if (url === `/api/applications/${APP_ID}`) return Response.json(createdApp);
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: runningJob, auto_prepare: true, ai_connected: true });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    const homeRender = render(
      <MemoryRouter initialEntries={["/home"]}>
        <Routes>
          <Route path="/home" element={<Home />} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Save" }));
    await screen.findByText(/Opportunity saved\./);
    expect(fetchSpy.mock.calls.some(([u, init]) => u === "/api/applications" && init?.method === "POST")).toBe(false);

    homeRender.unmount();
    resetDraftStore();

    render(
      <MemoryRouter initialEntries={["/applications"]}>
        <Routes>
          <Route path="/applications" element={<Applications />} />
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "New application" }));
    fireEvent.change(screen.getByRole("textbox", { name: /^Role link/ }), {
      target: { value: "https://acme.example/apply" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start application" }));

    expect(await screen.findByRole("heading", { name: "Application preparation" })).toBeTruthy();
    expect(await screen.findByText("3/8 steps")).toBeTruthy();
    expect(fetchSpy.mock.calls.some(([u]) => String(u).endsWith("/preparation/start"))).toBe(false);
  });

  it("notes a kept student résumé proposal under the tailor step when a tailor suggestion exists, and not otherwise", async () => {
    const steps = makeSteps({
      posting: { status: "done" },
      form_scan: { status: "done" },
      resume_choice: { status: "done" },
      tailor: { status: "done", needs_review: true },
      documents: { status: "skipped" },
      answers: { status: "done" },
      attach: { status: "skipped" },
      package: { status: "done" },
    });
    const withSuggestion = makeJob({
      status: "ready_for_review",
      active: false,
      steps,
      suggestions: [{ step: "tailor", title: "AI résumé proposal", proposal: { starting_point: "ver_1" } }],
    });
    const emptySuggestions = makeJob({
      status: "ready_for_review",
      active: false,
      steps,
      suggestions: [],
    });
    const absentSuggestions = makeJob({
      status: "ready_for_review",
      active: false,
      steps,
    });
    delete absentSuggestions.suggestions;

    let currentJob: PreparationJob = withSuggestion;
    const fetchSpy = vi.fn(async (url: string) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: currentJob, auto_prepare: true, ai_connected: true });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    const renderPage = () =>
      render(
        <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
          <Routes>
            <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          </Routes>
        </MemoryRouter>,
      );

    const first = renderPage();
    expect(
      await screen.findByText(/You changed the résumé while preparation ran, so your version was kept\. An AI version is saved\./),
    ).toBeTruthy();
    const tailorItem = screen.getByText("Tailor a new résumé version").closest("li");
    expect(tailorItem).toBeTruthy();
    expect(
      within(tailorItem as HTMLElement).getByText(
        /You changed the résumé while preparation ran, so your version was kept\. An AI version is saved\./,
      ),
    ).toBeTruthy();
    expect(
      within(tailorItem as HTMLElement).getByRole("link", { name: "Review your résumé tailoring" }).getAttribute("href"),
    ).toBe(`/applications/${APP_ID}#tailoring`);
    first.unmount();
    resetDraftStore();

    currentJob = emptySuggestions;
    const second = renderPage();
    expect(await screen.findByText("8/8 steps")).toBeTruthy();
    expect(
      screen.queryByText(/You changed the résumé while preparation ran, so your version was kept\./),
    ).toBeNull();
    expect(screen.queryByRole("link", { name: "Review your résumé tailoring" })).toBeNull();
    second.unmount();
    resetDraftStore();

    currentJob = absentSuggestions;
    renderPage();
    expect(await screen.findByText("8/8 steps")).toBeTruthy();
    expect(
      screen.queryByText(/You changed the résumé while preparation ran, so your version was kept\./),
    ).toBeNull();
    expect(screen.queryByRole("link", { name: "Review your résumé tailoring" })).toBeNull();
  });

  it("sends job_id with the answer, cancel, retry and resume-choice actions", async () => {
    const jobId = "prep_0123456789abcdef";
    const renderPage = () =>
      render(
        <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
          <Routes>
            <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          </Routes>
        </MemoryRouter>,
      );

    // Answer
    const question = {
      id: "field:q_work_auth",
      kind: "question" as const,
      field_id: "q_work_auth",
      label: "Work authorization",
      message: "Required by employer.",
      resolved: false,
      resolution: null,
    };
    const answerBodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({
            job: makeJob({ status: "waiting_for_student", active: false, blockers: [question], questions: [question] }),
            auto_prepare: true,
            ai_connected: true,
          });
        }
        if (url === `/api/applications/${APP_ID}/preparation/answer` && init?.method === "POST") {
          answerBodies.push(JSON.parse(String(init.body)));
          return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
        }
        return Response.json({});
      }),
    );
    const first = renderPage();
    const authInput = await screen.findByRole("textbox", { name: /Work authorization/ });
    fireEvent.change(authInput, { target: { value: "Authorized to work" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit answer" }));
    await waitFor(() => expect(answerBodies).toHaveLength(1));
    expect(answerBodies[0]).toEqual({ blocker_id: "field:q_work_auth", value: "Authorized to work", job_id: jobId });
    first.unmount();
    resetDraftStore();

    // Cancel
    const cancelBodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
        }
        if (url === `/api/applications/${APP_ID}/preparation/cancel` && init?.method === "POST") {
          cancelBodies.push(JSON.parse(String(init.body)));
          return Response.json({
            job: makeJob({ status: "cancelled", active: false }),
            auto_prepare: true,
            ai_connected: true,
          });
        }
        return Response.json({});
      }),
    );
    const second = renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(cancelBodies).toHaveLength(1));
    expect(cancelBodies[0]).toEqual({ job_id: jobId });
    second.unmount();
    resetDraftStore();

    // Retry
    const retryBodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({
            job: makeJob({
              status: "failed",
              active: false,
              error: { reason: "workspace_error", message: "A step failed.", actions: ["retry"], retry_after: null },
            }),
            auto_prepare: true,
            ai_connected: true,
          });
        }
        if (url === `/api/applications/${APP_ID}/preparation/retry` && init?.method === "POST") {
          retryBodies.push(JSON.parse(String(init.body)));
          return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
        }
        return Response.json({});
      }),
    );
    const third = renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retryBodies).toHaveLength(1));
    expect(retryBodies[0]).toEqual({ job_id: jobId });
    third.unmount();
    resetDraftStore();

    // Resume-choice
    const resumeChoiceBodies: unknown[] = [];
    const readyJob = makeJob({
      status: "ready_for_review",
      active: false,
      progress: { done: 8, total: 8 },
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done" },
        documents: { status: "skipped" },
        answers: { status: "done" },
        attach: { status: "done" },
        package: { status: "done" },
      }),
      links: {
        resume_version: { version_id: "ver_tailored", label: "Hardware · Tailored" },
        resume_pdf: null,
        document: null,
        package_hash: null,
        answers: 0,
        unscanned: false,
      },
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/studio/resumes") {
          return Response.json([
            {
              id: "res_1",
              name: "Hardware",
              archived: false,
              created_at: "2026-12-01",
              updated_at: "2026-12-01",
              versions: [
                { id: "ver_pin_1", name: "Base v1", template: "classic", updated_at: "2026-12-01", pinned: true, used_by: [] },
              ],
            },
          ]);
        }
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({ job: readyJob, auto_prepare: true, ai_connected: true });
        }
        if (url === `/api/applications/${APP_ID}/preparation/resume-choice` && init?.method === "POST") {
          resumeChoiceBodies.push(JSON.parse(String(init.body)));
          return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
        }
        return Response.json({});
      }),
    );
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Use a different starting résumé" }));
    fireEvent.click(await screen.findByRole("button", { name: "Tailor from this résumé" }));
    await waitFor(() => expect(resumeChoiceBodies).toHaveLength(1));
    expect(resumeChoiceBodies[0]).toEqual({ version_id: "ver_pin_1", job_id: jobId });
  });

  it("on a 409 answer shows the stale notice, reloads preparation and does not re-POST", async () => {
    const question = {
      id: "field:q_work_auth",
      kind: "question" as const,
      field_id: "q_work_auth",
      label: "Work authorization",
      message: "Required by employer.",
      resolved: false,
      resolution: null,
    };
    const initialJob = makeJob({
      status: "waiting_for_student",
      active: false,
      blockers: [question],
      questions: [question],
    });
    const latestJob = makeJob({
      status: "running",
      active: true,
      steps: makeSteps({ posting: { status: "done" }, form_scan: { status: "running" } }),
    });
    let preparationGets = 0;
    let answerPosts = 0;
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        preparationGets += 1;
        return Response.json({
          job: preparationGets === 1 ? initialJob : latestJob,
          auto_prepare: true,
          ai_connected: true,
        });
      }
      if (url === `/api/applications/${APP_ID}/preparation/answer` && init?.method === "POST") {
        answerPosts += 1;
        return Response.json({ detail: "This preparation changed; reload" }, { status: 409 });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const authInput = (await screen.findByRole("textbox", { name: /Work authorization/ })) as HTMLInputElement;
    fireEvent.change(authInput, { target: { value: "Authorized to work" } });
    fireEvent.click(screen.getByRole("button", { name: "Submit answer" }));

    expect(await screen.findByText("This preparation changed. Showing the latest.")).toBeTruthy();
    await waitFor(() => expect(preparationGets).toBe(2));
    expect(await screen.findByText("1/8 steps")).toBeTruthy();
    expect(answerPosts).toBe(1);
    expect(fetchSpy.mock.calls.filter(([u]) => String(u).endsWith("/preparation/answer"))).toHaveLength(1);
  });

  it("notes a kept student document draft under the documents step with a Show AI draft disclosure, and not otherwise", async () => {
    const steps = makeSteps({
      posting: { status: "done" },
      form_scan: { status: "done" },
      resume_choice: { status: "done" },
      tailor: { status: "done" },
      documents: { status: "done", needs_review: true },
      answers: { status: "done" },
      attach: { status: "skipped" },
      package: { status: "done" },
    });
    const aiTitle = "AI cover letter draft";
    const aiText = "Dear hiring team, this is the AI draft text.";
    const withSuggestion = makeJob({
      status: "ready_for_review",
      active: false,
      steps,
      suggestions: [{ step: "documents", title: aiTitle, text: aiText }],
    });
    const emptySuggestions = makeJob({
      status: "ready_for_review",
      active: false,
      steps,
      suggestions: [],
    });
    const absentSuggestions = makeJob({
      status: "ready_for_review",
      active: false,
      steps,
    });
    delete absentSuggestions.suggestions;

    let currentJob: PreparationJob = withSuggestion;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({ job: currentJob, auto_prepare: true, ai_connected: true });
        }
        return Response.json({});
      }),
    );

    const renderPage = () =>
      render(
        <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
          <Routes>
            <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          </Routes>
        </MemoryRouter>,
      );

    const first = renderPage();
    expect(
      await screen.findByText(
        /You were editing the document while preparation ran, so your draft was kept\. An AI draft is saved\./,
      ),
    ).toBeTruthy();
    const documentsItem = screen.getByText("Draft requested documents").closest("li");
    expect(documentsItem).toBeTruthy();
    expect(
      within(documentsItem as HTMLElement).getByText(
        /You were editing the document while preparation ran, so your draft was kept\. An AI draft is saved\./,
      ),
    ).toBeTruthy();
    expect(within(documentsItem as HTMLElement).queryByText(aiTitle)).toBeNull();
    expect(within(documentsItem as HTMLElement).queryByText(aiText)).toBeNull();

    fireEvent.click(within(documentsItem as HTMLElement).getByRole("button", { name: "Show AI draft" }));
    expect(within(documentsItem as HTMLElement).getByText(aiTitle)).toBeTruthy();
    expect(within(documentsItem as HTMLElement).getByText(aiText)).toBeTruthy();
    expect(within(documentsItem as HTMLElement).queryByRole("button", { name: /overwrite|use this draft|replace/i })).toBeNull();
    first.unmount();
    resetDraftStore();

    currentJob = emptySuggestions;
    const second = renderPage();
    expect(await screen.findByText("8/8 steps")).toBeTruthy();
    expect(
      screen.queryByText(/You were editing the document while preparation ran, so your draft was kept\./),
    ).toBeNull();
    expect(screen.queryByRole("button", { name: "Show AI draft" })).toBeNull();
    expect(screen.queryByText(aiTitle)).toBeNull();
    second.unmount();
    resetDraftStore();

    currentJob = absentSuggestions;
    renderPage();
    expect(await screen.findByText("8/8 steps")).toBeTruthy();
    expect(
      screen.queryByText(/You were editing the document while preparation ran, so your draft was kept\./),
    ).toBeNull();
    expect(screen.queryByRole("button", { name: "Show AI draft" })).toBeNull();
    expect(screen.queryByText(aiTitle)).toBeNull();
  });

  it("renders a select for a choice blocker and submits the chosen label, leaving free-text blockers unchanged", async () => {
    const choice = {
      id: "field:q_work_auth",
      kind: "question" as const,
      field_id: "q_work_auth",
      label: "Work authorization",
      message: "Required by employer.",
      resolved: false,
      resolution: null,
      options: [{ label: "Yes, authorized" }, { label: "No" }],
    };
    const freeText = {
      id: "field:q_start_date",
      kind: "question" as const,
      field_id: "q_start_date",
      label: "Earliest start date",
      message: "Required question.",
      resolved: false,
      resolution: null,
    };
    let remaining = [choice, freeText];
    const answerBodies: unknown[] = [];
    const jobForRemaining = () =>
      makeJob({
        status: remaining.length ? "waiting_for_student" : "running",
        active: remaining.length === 0,
        blockers: remaining,
        questions: remaining,
      });
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({ job: jobForRemaining(), auto_prepare: true, ai_connected: true } satisfies PreparationView);
      }
      if (url === `/api/applications/${APP_ID}/preparation/answer` && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { blocker_id: string; value?: string; do_myself?: boolean };
        answerBodies.push(body);
        remaining = remaining.filter((q) => q.id !== body.blocker_id);
        return Response.json({ job: jobForRemaining(), auto_prepare: true, ai_connected: true });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const choiceSelect = (await screen.findByRole("combobox", { name: /Work authorization/ })) as HTMLSelectElement;
    const freeTextInput = screen.getByRole("textbox", { name: /Earliest start date/ }) as HTMLInputElement;
    expect(screen.queryByRole("textbox", { name: /Work authorization/ })).toBeNull();
    expect(screen.queryByRole("combobox", { name: /Earliest start date/ })).toBeNull();
    expect(Array.from(choiceSelect.options).map((option) => option.textContent)).toEqual([
      "Choose…",
      "Yes, authorized",
      "No",
    ]);
    expect(Array.from(choiceSelect.options).map((option) => option.value)).toEqual(["", "Yes, authorized", "No"]);
    expect(choiceSelect.value).toBe("");
    expect((screen.getAllByRole("button", { name: "Submit answer" })[0] as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getAllByRole("button", { name: "Do this myself" })).toHaveLength(2);

    fireEvent.change(freeTextInput, { target: { value: "May 2027" } });
    fireEvent.change(choiceSelect, { target: { value: "Yes, authorized" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Submit answer" })[0]);

    await waitFor(() => expect(answerBodies).toHaveLength(1));
    expect(answerBodies[0]).toEqual({
      blocker_id: "field:q_work_auth",
      value: "Yes, authorized",
      job_id: "prep_0123456789abcdef",
    });

    await waitFor(() => expect(screen.queryByRole("combobox", { name: /Work authorization/ })).toBeNull());
    expect((screen.getByRole("textbox", { name: /Earliest start date/ }) as HTMLInputElement).value).toBe("May 2027");

    fireEvent.click(screen.getByRole("button", { name: "Submit answer" }));
    await waitFor(() => expect(answerBodies).toHaveLength(2));
    expect(answerBodies[1]).toEqual({
      blocker_id: "field:q_start_date",
      value: "May 2027",
      job_id: "prep_0123456789abcdef",
    });
  });

  it("shows a 400 answer message inline and keeps the other inputs when a choice answer is rejected", async () => {
    const choice = {
      id: "field:q_work_auth",
      kind: "question" as const,
      field_id: "q_work_auth",
      label: "Work authorization",
      message: "Required by employer.",
      resolved: false,
      resolution: null,
      options: [{ label: "Yes, authorized" }, { label: "No" }],
    };
    const freeText = {
      id: "field:q_start_date",
      kind: "question" as const,
      field_id: "q_start_date",
      label: "Earliest start date",
      message: "Required question.",
      resolved: false,
      resolution: null,
    };
    const detail = "Choose one of: Yes, authorized, No.";
    const answerBodies: unknown[] = [];
    const fetchSpy = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/studio/resumes") return Response.json([]);
      if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
      if (url === `/api/applications/${APP_ID}/preparation`) {
        return Response.json({
          job: makeJob({
            status: "waiting_for_student",
            active: false,
            blockers: [choice, freeText],
            questions: [choice, freeText],
          }),
          auto_prepare: true,
          ai_connected: true,
        });
      }
      if (url === `/api/applications/${APP_ID}/preparation/answer` && init?.method === "POST") {
        answerBodies.push(JSON.parse(String(init.body)));
        return Response.json({ detail }, { status: 400 });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchSpy);

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const choiceSelect = (await screen.findByRole("combobox", { name: /Work authorization/ })) as HTMLSelectElement;
    const freeTextInput = screen.getByRole("textbox", { name: /Earliest start date/ }) as HTMLInputElement;
    fireEvent.change(freeTextInput, { target: { value: "May 2027" } });
    fireEvent.change(choiceSelect, { target: { value: "Yes, authorized" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Submit answer" })[0]);

    expect(await screen.findByText(detail)).toBeTruthy();
    expect(screen.getAllByText(detail)).toHaveLength(1);
    await waitFor(() => expect(answerBodies).toHaveLength(1));
    expect(answerBodies[0]).toEqual({
      blocker_id: "field:q_work_auth",
      value: "Yes, authorized",
      job_id: "prep_0123456789abcdef",
    });
    expect((screen.getByRole("combobox", { name: /Work authorization/ }) as HTMLSelectElement).value).toBe(
      "Yes, authorized",
    );
    expect((screen.getByRole("textbox", { name: /Earliest start date/ }) as HTMLInputElement).value).toBe("May 2027");
  });

  it("renders each failure reason with its backend message and only its action buttons", async () => {
    const cases: { status: "paused" | "failed"; failure: Failure }[] = [
      {
        status: "paused",
        failure: {
          reason: "provider_error",
          message: "Synthetic provider_error message.",
          actions: ["retry", "open_workspace"],
          retry_after: null,
        },
      },
      {
        status: "paused",
        failure: {
          reason: "usage_limit",
          message: "Synthetic usage_limit message.",
          actions: ["retry", "open_workspace"],
          retry_after: null,
        },
      },
      {
        status: "paused",
        failure: {
          reason: "sign_in_expired",
          message: "Synthetic sign_in_expired message.",
          actions: ["reconnect", "open_workspace"],
          retry_after: null,
        },
      },
      {
        status: "paused",
        failure: {
          reason: "disconnected",
          message: "Synthetic disconnected message.",
          actions: ["reconnect", "open_workspace"],
          retry_after: null,
        },
      },
      {
        status: "paused",
        failure: {
          reason: "needs_sign_in",
          message: "Synthetic needs_sign_in message.",
          actions: ["continue", "fill_myself"],
          retry_after: null,
        },
      },
      {
        status: "failed",
        failure: {
          reason: "bad_source",
          message: "Synthetic bad_source message.",
          actions: ["edit_source", "fill_myself", "retry"],
          retry_after: null,
        },
      },
      {
        status: "failed",
        failure: {
          reason: "empty_result",
          message: "Synthetic empty_result message.",
          actions: ["edit_source", "retry"],
          retry_after: null,
        },
      },
      {
        status: "failed",
        failure: {
          reason: "workspace_error",
          message: "Synthetic workspace_error message.",
          actions: ["open_workspace", "retry"],
          retry_after: null,
        },
      },
    ];

    for (const testCase of cases) {
      const job =
        testCase.status === "paused"
          ? makeJob({
              status: "paused",
              active: false,
              paused: { ...testCase.failure, steps: ["tailor"] },
              steps: makeSteps({
                posting: { status: "done" },
                form_scan: { status: "done" },
                resume_choice: { status: "done" },
                tailor: { status: "paused" },
              }),
            })
          : makeJob({
              status: "failed",
              active: false,
              error: { ...testCase.failure, step: "posting" },
              steps: makeSteps({ posting: { status: "failed" } }),
            });
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          if (url === "/api/studio/resumes") return Response.json([]);
          if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
          if (url === `/api/applications/${APP_ID}/preparation`) {
            return Response.json({ job, auto_prepare: true, ai_connected: true });
          }
          return Response.json({});
        }),
      );
      const view = render(
        <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
          <Routes>
            <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          </Routes>
        </MemoryRouter>,
      );

      expect(await screen.findByText(new RegExp(testCase.failure.message.replace(".", "\\.")))).toBeTruthy();
      const actions = testCase.failure.actions;
      if (actions.includes("retry")) {
        expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
      } else {
        expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
      }
      if (actions.includes("continue")) {
        expect(screen.getByRole("button", { name: "Continue" })).toBeTruthy();
        expect(screen.getByText("Paused (Needs you to sign in)", { exact: false })).toBeTruthy();
      } else {
        expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
      }
      if (actions.includes("reconnect")) {
        expect(screen.getByRole("link", { name: "Reconnect AI" }).getAttribute("href")).toBe("/assistant");
      } else {
        expect(screen.queryByRole("link", { name: "Reconnect AI" })).toBeNull();
      }
      if (actions.includes("open_workspace")) {
        expect(screen.getByRole("link", { name: "Open Workspace" }).getAttribute("href")).toBe("/workspace");
      } else {
        expect(screen.queryByRole("link", { name: "Open Workspace" })).toBeNull();
      }
      if (actions.includes("fill_myself")) {
        expect(screen.getByRole("link", { name: "Fill myself" }).getAttribute("href")).toBe(
          `/applications/${APP_ID}#prepare`,
        );
      } else {
        expect(screen.queryByRole("link", { name: "Fill myself" })).toBeNull();
      }
      if (actions.includes("edit_source")) {
        expect(screen.getByRole("link", { name: "Edit source" }).getAttribute("href")).toBe(
          `/applications/${APP_ID}`,
        );
      } else {
        expect(screen.queryByRole("link", { name: "Edit source" })).toBeNull();
      }

      view.unmount();
      resetDraftStore();
    }
  });

  it("shows the form the scout mapped, with each step's required and optional fields", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({ job: null, auto_prepare: true, ai_connected: true });
        }
        if (url === `/api/applications/${APP_ID}/drafting/form-map`) {
          return Response.json({
            map: {
              map_id: "map_1",
              status: "complete",
              stopped: null,
              listing_url: "https://jobs.example/acme/1",
              form_url: "https://jobs.example/acme/1/application",
              route: [],
              saves_each_step: false,
              final_submit: { label: "Submit Application", step: 2 },
              autofill: { offered: true, uploaded: true, fields: ["Name", "Email"] },
              listing: {},
              model_calls: 0,
              updated_at: "2026-12-16T10:00:00Z",
              steps: [
                {
                  index: 1,
                  title: "Your details",
                  reached_by: { action: "open", label: "" },
                  fields: [
                    { label: "Name", type: "text", required: true, options: [], description: "", max_length: null, max_words: null, upload: null, consent: false },
                    { label: "Resume", type: "file", required: false, options: [], description: "", max_length: null, max_words: null, upload: "resume", consent: false },
                  ],
                },
                {
                  index: 2,
                  title: null,
                  reached_by: { action: "next", label: "Next" },
                  fields: [
                    { label: "I agree to the privacy policy", type: "checkbox", required: true, options: [], description: "", max_length: null, max_words: null, upload: null, consent: true },
                  ],
                },
              ],
            },
          });
        }
        return Response.json({});
      }),
    );
    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByText("Application form")).toBeTruthy();
    expect(screen.getByText("2 steps read")).toBeTruthy();
    expect(screen.getByText(/Read from .* · 2 steps/)).toBeTruthy();
    expect(screen.getByText("Step 1: Your details")).toBeTruthy();
    expect(screen.getByText("Step 2")).toBeTruthy();
    expect(screen.getByText("Reached with “Next”.")).toBeTruthy();
    expect(screen.getAllByText("Required")).toHaveLength(2);
    expect(screen.getByText("Optional")).toBeTruthy();
    expect(screen.getByText("Upload: résumé")).toBeTruthy();
    expect(screen.getByText("Consent")).toBeTruthy();
    expect(screen.getByText(/The scout never presses it/)).toBeTruthy();
  });

  it("disables Retry during retry_after, counts down without auto-retrying, then enables it", async () => {
    vi.useFakeTimers();
    let retryPosts = 0;
    const pausedJob = makeJob({
      status: "paused",
      active: false,
      paused: {
        reason: "usage_limit",
        message: "Synthetic usage limit message.",
        actions: ["retry", "open_workspace"],
        retry_after: 30,
        steps: ["tailor"],
      },
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "paused" },
      }),
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({ job: pausedJob, auto_prepare: true, ai_connected: true });
        }
        if (url === `/api/applications/${APP_ID}/preparation/retry` && init?.method === "POST") {
          retryPosts += 1;
          return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
        }
        return Response.json({});
      }),
    );

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await act(async () => {
      for (let i = 0; i < 5; i += 1) await Promise.resolve();
    });
    expect(screen.getByText(/Synthetic usage limit message\./)).toBeTruthy();
    expect(screen.getByText("Try again in 30 s")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement).disabled).toBe(true);
    expect(retryPosts).toBe(0);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(screen.getByText("Try again in 29 s")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement).disabled).toBe(true);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(29000);
    });
    expect(screen.queryByText(/Try again in/)).toBeNull();
    expect((screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement).disabled).toBe(false);
    expect(retryPosts).toBe(0);
  });

  it("shows Resume unfinished work with its AI scope and POSTs retry with job_id only on click", async () => {
    const retryBodies: unknown[] = [];
    const pausedJob = makeJob({
      status: "paused",
      active: false,
      paused: {
        reason: "provider_error",
        message: "Synthetic provider message.",
        actions: ["retry", "open_workspace"],
        retry_after: null,
        steps: ["answers", "package"],
      },
      resume: {
        available: true,
        steps: ["answers", "package"],
        count: 2,
        paid_calls_expected: 1,
        reason: "provider_error",
      },
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done" },
        documents: { status: "skipped" },
        answers: { status: "paused" },
        attach: { status: "done" },
        package: { status: "pending" },
      }),
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({ job: pausedJob, auto_prepare: true, ai_connected: true });
        }
        if (url === `/api/applications/${APP_ID}/preparation/retry` && init?.method === "POST") {
          retryBodies.push(JSON.parse(String(init.body)));
          return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
        }
        return Response.json({});
      }),
    );

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const resumeButton = await screen.findByRole("button", { name: "Resume unfinished work (2 steps)" });
    expect(screen.getByText("Uses AI for 1 step")).toBeTruthy();
    expect(retryBodies).toHaveLength(0);

    fireEvent.click(resumeButton);
    await waitFor(() => expect(retryBodies).toHaveLength(1));
    expect(retryBodies[0]).toEqual({ job_id: "prep_0123456789abcdef" });
  });

  it("labels stale steps as needing updating after an edit and offers resume with no AI needed", async () => {
    const retryBodies: unknown[] = [];
    const readyJob = makeJob({
      status: "ready_for_review",
      active: false,
      progress: { done: 6, total: 8 },
      steps: makeSteps({
        posting: { status: "done" },
        form_scan: { status: "done" },
        resume_choice: { status: "done" },
        tailor: { status: "done" },
        documents: { status: "skipped" },
        answers: { status: "stale", input_revision: { package_hash: "abc" } },
        attach: { status: "done" },
        package: { status: "stale", input_revision: { answers: 2 } },
      }),
      resume: {
        available: true,
        steps: ["answers", "package"],
        count: 2,
        paid_calls_expected: 0,
        reason: null,
      },
      links: {
        resume_version: null,
        resume_pdf: null,
        document: null,
        package_hash: "f".repeat(64),
        answers: 2,
        unscanned: false,
      },
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/studio/resumes") return Response.json([]);
        if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
        if (url === `/api/applications/${APP_ID}/preparation`) {
          return Response.json({ job: readyJob, auto_prepare: true, ai_connected: true });
        }
        if (url === `/api/applications/${APP_ID}/preparation/retry` && init?.method === "POST") {
          retryBodies.push(JSON.parse(String(init.body)));
          return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
        }
        return Response.json({});
      }),
    );

    render(
      <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
        <Routes>
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("button", { name: "Resume unfinished work (2 steps)" })).toBeTruthy();
    expect(screen.getByText("No AI needed")).toBeTruthy();
    expect(retryBodies).toHaveLength(0);

    const answersItem = screen.getByText("Draft answers").closest("li") as HTMLElement;
    expect(within(answersItem).getByText("stale")).toBeTruthy();
    expect(within(answersItem).getByText("Needs updating after your edit.")).toBeTruthy();
    expect(screen.getAllByText("Needs updating after your edit.")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Resume unfinished work (2 steps)" }));
    await waitFor(() => expect(retryBodies).toHaveLength(1));
    expect(retryBodies[0]).toEqual({ job_id: "prep_0123456789abcdef" });
  });

  describe("choosing the starting résumé", () => {
    const JOB_ID = "prep_0123456789abcdef";
    const resumeBlocker = {
      id: "resume",
      kind: "resume" as const,
      field_id: null,
      label: "Choose a starting résumé",
      message: "Pin a résumé version in Résumés, then choose it here, or prepare the résumé yourself.",
      resolved: false,
      resolution: null,
    };
    const waiting = () =>
      makeJob({
        status: "waiting_for_student",
        active: false,
        steps: makeSteps({
          posting: { status: "done" },
          form_scan: { status: "done" },
          resume_choice: { status: "blocked" },
        }),
        blockers: [resumeBlocker],
        questions: [resumeBlocker],
      });
    const version = (id: string, pinned: boolean) => ({
      id,
      name: "Base v1",
      template: "classic",
      updated_at: "2026-12-01",
      pinned,
      used_by: [],
    });
    const library = (pinned: boolean) => [
      { id: "res_1", name: "Hardware", archived: false, created_at: "2026-12-01", updated_at: "2026-12-01", versions: [version("ver_1", pinned)] },
    ];
    const renderPage = (pinned: boolean, chosen: { version_id: string; job_id?: string }[] = []) => {
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string, init?: RequestInit) => {
          if (url === "/api/studio/resumes") return Response.json(library(pinned));
          if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
          if (url === `/api/applications/${APP_ID}/preparation`) {
            return Response.json({ job: waiting(), auto_prepare: true, ai_connected: true });
          }
          if (url === `/api/applications/${APP_ID}/preparation/resume-choice` && init?.method === "POST") {
            chosen.push(JSON.parse(String(init.body)));
            return Response.json({ job: makeJob(), auto_prepare: true, ai_connected: true });
          }
          return Response.json({});
        }),
      );
      render(
        <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
          <Routes>
            <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          </Routes>
        </MemoryRouter>,
      );
    };

    it("sends a student with no pinned résumé to a list where a click selects, not opens", async () => {
      renderPage(false);
      const choose = await screen.findByRole("link", { name: "Choose a résumé" });
      expect(choose.getAttribute("href")).toBe(`/resumes?pick=${APP_ID}&job=${JOB_ID}`);
      expect(choose.className).not.toContain("btn-small");
      expect(screen.queryByRole("link", { name: /Pin a résumé in Résumés/ })).toBeNull();
    });

    it("offers a normal-size Use this résumé for a pinned one, and the full list as another way", async () => {
      const chosen: { version_id: string; job_id?: string }[] = [];
      renderPage(true, chosen);
      const use = await screen.findByRole("button", { name: "Use this résumé" });
      expect(use.className).toContain("btn-normal");
      expect(use.className).not.toContain("btn-small");
      expect(screen.getByRole("link", { name: "Choose from all résumés" }).getAttribute("href")).toBe(
        `/resumes?pick=${APP_ID}&job=${JOB_ID}`,
      );
      fireEvent.click(use);
      await waitFor(() => expect(chosen).toEqual([{ version_id: "ver_1", job_id: JOB_ID }]));
    });
  });

  describe("the working résumé link", () => {
    const tailored = {
      status: "done" as const,
      needs_review: true,
      message: "Saved a new tailored résumé version. Your original is unchanged. 2 wording change(s) are waiting for your review.",
      produced: { version_id: "ver_tailored", label: "Hardware · Tailored", wording_reviews: ["/review/wording?request=r1&version=ver_tailored"] },
    };
    const link = { version_id: "ver_tailored", label: "Hardware · Tailored" };
    const serveJob = (job: PreparationJob) => {
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          if (url === "/api/studio/resumes") return Response.json([]);
          if (url.startsWith("/api/studio/review")) return Response.json(wordingReview);
          if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
          if (url === `/api/applications/${APP_ID}/preparation`) {
            return Response.json({ job, auto_prepare: true, ai_connected: true });
          }
          return Response.json({});
        }),
      );
      render(
        <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
          <Routes>
            <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          </Routes>
        </MemoryRouter>,
      );
    };
    const steps = makeSteps({
      posting: { status: "done" },
      form_scan: { status: "done" },
      resume_choice: { status: "done" },
      tailor: tailored,
      documents: { status: "running" },
    });

    it.each(["running", "waiting_for_student", "ready_for_review", "paused"] as const)(
      "is there when the tailor step is done and needs review, while the job is %s",
      async (status) => {
        serveJob(makeJob({ status, active: status === "running", steps, links: { ...makeJob().links, resume_version: link } }));
        const open = await screen.findByRole("link", { name: "Open working résumé in Studio" });
        expect(open.getAttribute("href")).toBe("/resumes/ver_tailored");
        expect(screen.queryByText("Working résumé is being prepared…")).toBeNull();
      },
    );

    it("comes from the finished tailor step even if the job's links lack it", async () => {
      serveJob(makeJob({ steps }));
      expect((await screen.findByRole("link", { name: "Open working résumé in Studio" })).getAttribute("href")).toBe(
        "/resumes/ver_tailored",
      );
      expect(screen.queryByText("Working résumé is being prepared…")).toBeNull();
    });

    it("says it is being prepared only while the tailor step has not produced one", async () => {
      serveJob(
        makeJob({
          steps: makeSteps({
            posting: { status: "done" },
            form_scan: { status: "done" },
            resume_choice: { status: "done" },
            tailor: { status: "running" },
          }),
        }),
      );
      expect(await screen.findByText("Working résumé is being prepared…")).toBeTruthy();
      expect(screen.queryByRole("link", { name: "Open working résumé in Studio" })).toBeNull();
    });

    it("keeps polling after an action cuts a poll short, so the link appears when the tailor step finishes", async () => {
      vi.useFakeTimers();
      const running = makeJob();
      const finished = makeJob({ steps, links: { ...running.links, resume_version: link }, updated_at: "2026-12-15T10:00:30Z" });
      let reads = 0;
      let cancels = 0;
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string, init?: RequestInit) => {
          if (url === "/api/studio/resumes") return Response.json([]);
          if (url.startsWith("/api/studio/review")) return Response.json(wordingReview);
          if (url === `/api/applications/${APP_ID}`) return Response.json(makeApp());
          if (url === `/api/applications/${APP_ID}/preparation/cancel` && init?.method === "POST") {
            cancels += 1;
            // Same job, same time stamp: nothing in it makes the page above load again.
            return Response.json({ job: { ...running, cancel_requested: true }, auto_prepare: true, ai_connected: true });
          }
          if (url === `/api/applications/${APP_ID}/preparation`) {
            reads += 1;
            if (reads === 2) return new Promise<Response>(() => undefined); // a poll still out when Cancel is clicked
            return Response.json({ job: reads === 1 ? running : finished, auto_prepare: true, ai_connected: true });
          }
          return Response.json({});
        }),
      );
      render(
        <MemoryRouter initialEntries={[`/applications/${APP_ID}`]}>
          <Routes>
            <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          </Routes>
        </MemoryRouter>,
      );
      const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
      await act(async () => {});
      expect(screen.getByText("Working résumé is being prepared…")).toBeTruthy();
      await advance(1500);
      expect(reads).toBe(2);
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      await advance(0);
      expect(cancels).toBe(1);
      await advance(1500);
      await advance(1500);
      expect(reads).toBeGreaterThanOrEqual(3);
      expect(screen.getByRole("link", { name: "Open working résumé in Studio" }).getAttribute("href")).toBe(
        "/resumes/ver_tailored",
      );
      expect(screen.queryByText("Working résumé is being prepared…")).toBeNull();
    });
  });
});
