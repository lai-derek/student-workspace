import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, matchPath, Navigate, Route, Routes, useLocation, useParams, type Location } from "react-router";
import { api, type Section } from "./api";
import Assistant, { assistantHref, RunReview } from "./Assistant";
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
import SettingsPage from "./pages/SettingsPage";
import Sidebar, { orderedItems } from "./shell/Sidebar";
import { setPreferences, useAppliedTheme, usePreferences } from "./shell/prefs";
import TopBar from "./shell/TopBar";
import StatusBar from "./shell/StatusBar";
import CommandPalette from "./shell/CommandPalette";
import AssistantOverlay from "./shell/AssistantOverlay";

// Focused work (an application, a résumé, a review) collapses the sidebar once; leaving it
// restores the browsing layout.
const FOCUSED = /^\/(?:applications\/[^/]+|resumes\/[^/]+|review\/)/;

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
  const { prefs } = usePreferences();
  useAppliedTheme(prefs.theme);
  // A manual expand or collapse during focused work lasts until the student leaves it.
  const [focusOverride, setFocusOverride] = useState<boolean | null>(null);
  const [palette, setPalette] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);
  // Ctrl+K (Cmd+K on a Mac keyboard) opens search from anywhere, mid-edit included.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPalette(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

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

  const focused = FOCUSED.test(pathname) && !TOP_LEVEL_KEYS.some((key) => matchPath(`/${key}`, pathname));
  const [wasFocused, setWasFocused] = useState(focused);
  if (wasFocused !== focused) {
    setWasFocused(focused);
    setFocusOverride(null);
  }
  const collapsed = focused ? (focusOverride ?? true) : prefs.sidebar === "collapsed";
  const toggleSidebar = () => {
    if (focused) setFocusOverride(!collapsed);
    else void setPreferences({ sidebar: collapsed ? "expanded" : "collapsed" });
  };

  // Opening an application on purpose (from the tracker, Home or search) orders the board.
  const openedApplication = pathname.match(/^\/applications\/([^/]+)$/)?.[1];
  useEffect(() => {
    if (!openedApplication) return;
    const id = decodeURIComponent(openedApplication);
    void setPreferences({ tracker_opened: { ...prefs.tracker_opened, [id]: new Date().toISOString() } });
  }, [openedApplication]); // eslint-disable-line react-hooks/exhaustive-deps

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

  const navItems = orderedItems(
    sections,
    { id: "assistant", label: "Assistant", ...assistantLinkTarget(kept("assistant"), location.pathname + location.search) },
    (s) => ({ id: s.id, label: s.label, ...sidebarLink(s.path, kept(s.id)) }),
  );

  return (
    <div className={"shell" + (collapsed ? " shell-collapsed" : "")}>
      <Sidebar items={navItems} collapsed={collapsed} onToggle={toggleSidebar}>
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
      </Sidebar>
      <TopBar onSearch={() => setPalette(true)} />
      <main className="main" id="main">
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
          <Route path="/profile" element={<PersonalDetails />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/assistant/runs/:runId" element={<RunReview />} />
          {/* Top-level pages render above, outside these routes. */}
          <Route
            path="*"
            element={shown ? null : <InfoPage title="Page not found">Choose a section from the sidebar.</InfoPage>}
          />
        </Routes>
      </main>
      <StatusBar assistantOpen={assistantOpen} onAssistant={() => setAssistantOpen(!assistantOpen)} />
      {assistantOpen && <AssistantOverlay onClose={() => setAssistantOpen(false)} />}
      {palette && <CommandPalette onClose={() => setPalette(false)} />}
    </div>
  );
}

function assistantLinkTarget(previous: string | undefined, here: string): { to: string; state?: unknown } {
  return { to: assistantHref(previous, here), state: previous ? { restored: true } : undefined };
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
