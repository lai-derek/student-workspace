import { useEffect, useState } from "react";
import { Link, Navigate, NavLink, Route, Routes } from "react-router";
import { api, type Section } from "./api";
import Assistant, { AssistantLink, RunReview } from "./Assistant";
import { dismissReadyAssistantRun, useReadyAssistantRuns } from "./assistantStore";
import { ErrorNote } from "./kit";
import ApplicationPage from "./pages/ApplicationPage";
import Applications from "./pages/Applications";
import DocumentReview from "./pages/DocumentReview";
import DraftApplication from "./pages/DraftApplication";
import Home from "./pages/Home";
import InfoPage from "./pages/InfoPage";
import Opportunities from "./pages/Opportunities";
import PersonalDetails from "./pages/PersonalDetails";
import Resumes from "./pages/Resumes";
import Studio from "./pages/Studio";
import WordingReview from "./pages/WordingReview";
import WorkspaceView from "./pages/WorkspaceView";

export default function App() {
  const [sections, setSections] = useState<Section[]>([]);
  const [error, setError] = useState<string | null>(null);
  const readyRuns = useReadyAssistantRuns();

  useEffect(() => {
    api.sections().then(setSections, (e: Error) => setError(e.message));
  }, []);

  const has = (id: string) => sections.some((s) => s.id === id);
  const errorOf = (id: string) => sections.find((s) => s.id === id)?.error;

  return (
    <div className="layout">
      <nav className="nav" aria-label="Sections">
        <div className="nav-title">Student Workspace</div>
        {sections.map((s) => (
          <NavLink key={s.id} to={s.path}>
            {s.label}
          </NavLink>
        ))}
        <AssistantLink />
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
        <Routes>
          <Route path="/" element={<Navigate to="/home" replace />} />
          <Route path="/home" element={<Home />} />
          <Route path="/applications" element={<Applications />} />
          <Route path="/applications/:applicationId" element={<ApplicationPage />} />
          <Route path="/applications/:applicationId/review" element={<DocumentReview />} />
          <Route path="/applications/:applicationId/drafting" element={<DraftApplication />} />
          <Route path="/review/wording" element={<WordingReview />} />
          <Route path="/resumes" element={<Resumes />} />
          <Route path="/resumes/:versionId" element={<Studio />} />
          <Route path="/workspace" element={<WorkspaceView />} />
          <Route path="/workspace/personal-details" element={<PersonalDetails />} />
          <Route path="/assistant" element={<Assistant />} />
          <Route path="/assistant/runs/:runId" element={<RunReview />} />
          {has("opportunities") && (
            <Route
              path="/opportunities"
              element={
                errorOf("opportunities") ? (
                  <InfoPage title="Opportunities">
                    <span role="alert">
                      Opportunities could not be loaded: {errorOf("opportunities")}. The rest of the app still works.
                    </span>
                  </InfoPage>
                ) : (
                  <Opportunities />
                )
              }
            />
          )}
          {has("courses") && (
            <Route
              path="/courses"
              element={
                <InfoPage title="Courses">
                  Set up your workspace for outside AI agents in Workspace, then open the folder in your AI agent and
                  ask it to plan your next term. Academic Planning saves your planner and advising files in{" "}
                  <code>artifacts/academic-planning/</code>.
                </InfoPage>
              }
            />
          )}
          <Route path="*" element={<InfoPage title="Page not found">Choose a section from the sidebar.</InfoPage>} />
        </Routes>
      </main>
    </div>
  );
}
