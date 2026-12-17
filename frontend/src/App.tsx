import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, matchPath, Navigate, NavLink, Route, Routes, useLocation, useParams, type Location } from "react-router";
import { api, type Section } from "./api";
import Assistant, { AssistantLink, RunReview } from "./Assistant";
import { dismissReadyAssistantRun, useReadyAssistantRuns } from "./assistantStore";
import { ErrorNote, preparationLabel } from "./kit";
import { syncPreparationsFromList, useTrackedPreparations } from "./preparationStore";
import ApplicationPage from "./pages/ApplicationPage";
import Applications from "./pages/Applications";
import DocumentReview from "./pages/DocumentReview";
import Home from "./pages/Home";
import InfoPage from "./pages/InfoPage";
import Opportunities from "./pages/Opportunities";
import PersonalDetails from "./pages/PersonalDetails";
import Resumes from "./pages/Resumes";
import Studio from "./pages/Studio";
import WordingReview from "./pages/WordingReview";
import WorkspaceView from "./pages/WorkspaceView";
import { SectionVisible } from "./sectionVisibility";

const TOP_LEVEL_KEYS = ["home", "applications", "resumes", "opportunities", "workspace", "assistant"] as const;
type TopKey = (typeof TOP_LEVEL_KEYS)[number];

export default function App() {
  const [sections, setSections] = useState<Section[]>([]);
  const [error, setError] = useState<string | null>(null);
  const readyRuns = useReadyAssistantRuns();
  const trackedPreps = useTrackedPreparations();
  const location = useLocation();
  const { pathname } = location;
  // The last location of each visited top-level page. The page stays mounted and
  // reads only this location, so another page's URL never reaches it.
  const [pages, setPages] = useState<Partial<Record<TopKey, Location>>>({});

  useEffect(() => {
    api.sections().then(setSections, (e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    let active = true;
    api.applications(true).then(
      (list) => {
        if (active && Array.isArray(list?.applications)) {
          syncPreparationsFromList(list.applications);
        }
      },
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, [pathname]);

  const activePreps = trackedPreps.filter(
    (item) =>
      item.summary.status === "running" ||
      item.summary.status === "waiting_for_student" ||
      item.summary.status === "paused" ||
      item.summary.status === "failed" ||
      item.summary.status === "interrupted",
  );
  const anyPrepRunning = trackedPreps.some((item) => item.summary.status === "running");

  useEffect(() => {
    if (!anyPrepRunning) return;
    let active = true;
    const timer = window.setInterval(() => {
      api.applications(true).then(
        (list) => {
          if (active && Array.isArray(list?.applications)) {
            syncPreparationsFromList(list.applications);
          }
        },
        () => undefined,
      );
    }, 3000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [anyPrepRunning]);

  const has = (id: string) => sections.some((s) => s.id === id);
  const errorOf = (id: string) => sections.find((s) => s.id === id)?.error;

  const matched = TOP_LEVEL_KEYS.find((key) => matchPath(`/${key}`, pathname));
  const shown = matched === "opportunities" && sections.length > 0 && !has(matched) ? undefined : matched;
  if (shown && pages[shown] !== location) setPages({ ...pages, [shown]: location });
  useKeptScroll(shown, location);

  // From elsewhere, a sidebar link returns to the page as it was left, URL
  // parameters included. On the page itself it goes to the page's start.
  // A résumé picker (opened from an application) is a one-time errand: it is never returned to.
  const kept = (key: string) => {
    const search = key === shown ? undefined : pages[key as TopKey]?.search;
    return search?.includes("pick=") ? undefined : search;
  };
  const sidebarLink = (path: string, search: string | undefined) =>
    search ? { to: path + search, state: { restored: true } } : { to: path };

  const topElement = (key: TopKey) => {
    switch (key) {
      case "home":
        return <Home />;
      case "applications":
        return <Applications />;
      case "resumes":
        return <Resumes />;
      case "opportunities":
        return errorOf("opportunities") ? (
          <InfoPage title="Opportunities">
            <span role="alert">
              Opportunities could not be loaded: {errorOf("opportunities")}. The rest of the app still works.
            </span>
          </InfoPage>
        ) : (
          <Opportunities />
        );
      case "workspace":
        return <WorkspaceView />;
      case "assistant":
        return <Assistant />;
    }
  };

  return (
    <div className="layout">
      <nav className="nav" aria-label="Sections">
        <div className="nav-title">Student Workspace</div>
        {sections.map((s) => (
          <NavLink key={s.id} {...sidebarLink(s.path, kept(s.id))}>
            {s.label}
          </NavLink>
        ))}
        <AssistantLink previous={kept("assistant")} />
        {activePreps.length > 0 && (
          <div className="nav-ready" aria-label="Application preparation activity">
            {activePreps.map((item) => (
              <Link
                key={item.application_id}
                to={`/applications/${item.application_id}`}
                className="nav-ready-link"
              >
                {item.summary.status === "running"
                  ? `Preparing ${item.summary.progress.done}/${item.summary.progress.total}: ${item.title}`
                  : item.summary.status === "waiting_for_student"
                    ? `Needs input${item.summary.questions > 0 ? ` (${item.summary.questions})` : ""}: ${item.title}`
                    : `${preparationLabel(item.summary.status)}: ${item.title}`}
              </Link>
            ))}
          </div>
        )}
        {readyRuns.length > 0 && (
          <div className="nav-ready" role="status" aria-live="polite">
            {readyRuns.map((run) =>
              run.error ? (
                <div key={run.id} className="nav-ready-item">
                  <span className="small">{run.label} failed: {run.error}</span>
                  <button
                    type="button"
                    className="btn btn-ghost btn-small"
                    onClick={() => dismissReadyAssistantRun(run.id)}
                  >
                    Dismiss
                  </button>
                </div>
              ) : (
                <Link
                  key={run.id}
                  to={`/assistant/runs/${run.id}`}
                  className="nav-ready-link"
                  onClick={() => dismissReadyAssistantRun(run.id)}
                >
                  Ready: {run.label}
                </Link>
              ),
            )}
          </div>
        )}
      </nav>
      <main className="main">
        <ErrorNote error={error} />
        {TOP_LEVEL_KEYS.map((key) => {
          const at = pages[key];
          if (!at || (key === "opportunities" && !has(key))) return null;
          return (
            <div key={key} hidden={key !== shown}>
              <SectionVisible.Provider value={key === shown}>
                <Routes location={at}>
                  <Route path={`/${key}`} element={topElement(key)} />
                </Routes>
              </SectionVisible.Provider>
            </div>
          );
        })}
        <Routes>
          <Route path="/" element={<Navigate to="/home" replace />} />
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          <Route path="/applications/:applicationId/review" element={<DocumentReview />} />
          <Route path="/applications/:applicationId/drafting" element={<DraftingRedirect />} />
          <Route path="/review/wording" element={<WordingReview />} />
          <Route path="/resumes/:versionId" element={<Studio />} />
          <Route path="/workspace/personal-details" element={<PersonalDetails />} />
          <Route path="/assistant/runs/:runId" element={<RunReview />} />
          {/* Top-level pages render above, outside these routes. */}
          <Route
            path="*"
            element={shown ? null : <InfoPage title="Page not found">Choose a section from the sidebar.</InfoPage>}
          />
        </Routes>
      </main>
    </div>
  );
}

// The drafting page is part of the application page now. An old link lands on its section there.
function DraftingRedirect() {
  const { applicationId = "" } = useParams();
  const { search, hash, state } = useLocation();
  return (
    <Navigate
      to={{ pathname: `/applications/${encodeURIComponent(applicationId)}`, search, hash: hash || "#prepare" }}
      state={state}
      replace
    />
  );
}

// Each top-level page keeps its own window scroll position. It is restored when
// the student comes back to the same content; a link to something else starts at the top.
function useKeptScroll(shown: TopKey | undefined, location: Location) {
  const tops = useRef(new Map<TopKey, number>());
  const searches = useRef(new Map<TopKey, string>());
  const current = useRef<TopKey>(undefined);

  useEffect(() => {
    const record = () => {
      if (current.current) tops.current.set(current.current, window.scrollY);
    };
    window.addEventListener("scroll", record, { passive: true });
    return () => window.removeEventListener("scroll", record);
  }, []);

  useLayoutEffect(() => {
    const switched = current.current !== shown;
    current.current = shown;
    if (!shown) return;
    if (switched) {
      const same = location.state?.restored || searches.current.get(shown) === location.search;
      const top = (same && tops.current.get(shown)) || 0;
      if (window.scrollY !== top) window.scrollTo(0, top);
    }
    searches.current.set(shown, location.search);
  }, [shown, location]);
}
