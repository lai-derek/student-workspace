import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, type Application, type ResumeSummary } from "../api";
import { Card, EmptyState, ErrorNote, StatusBadge } from "../kit";

export default function Home() {
  const [resumes, setResumes] = useState<ResumeSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [applications, setApplications] = useState<Application[] | null>(null);
  const [applicationError, setApplicationError] = useState<string | null>(null);

  useEffect(() => {
    api.resumes().then(setResumes, (e: Error) => setError(e.message));
    api.applications().then(
      (list) => setApplications(list.applications.filter((a) => a.open)),
      (e: Error) => setApplicationError(e.message),
    );
  }, []);

  return (
    <>
      <h1>Home</h1>
      <Card title="Recent resumes" actions={<Link to="/resumes">All resumes</Link>}>
        {error ? (
          <ErrorNote error={`Could not load resumes. ${error}`} />
        ) : resumes === null ? (
          <p className="muted">Loading resumes…</p>
        ) : resumes.length === 0 ? (
          <EmptyState title="No resumes yet">
            <p>
              Create a resume in <Link to="/resumes">Resumes</Link>.
            </p>
          </EmptyState>
        ) : (
          <ul>
            {resumes.filter((r) => !r.archived).slice(0, 5).map((r) => (
              <li key={r.id}>
                <Link to={`/resumes/${r.versions[0].id}`}>{r.name}</Link>{" "}
                <span className="muted small">{r.versions[0].name}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Open applications" actions={<Link to="/applications">All applications</Link>}>
        {applicationError ? (
          <ErrorNote error={`Could not load applications. ${applicationError}`} />
        ) : applications === null ? (
          <p className="muted">Loading applications…</p>
        ) : applications.length === 0 ? (
          <p className="muted">No open applications.</p>
        ) : (
          <ul>
            {applications.slice(0, 8).map((a) => (
              <li key={a.path}>
                <Link to={`/applications/${a.application_id}`}>{a.title}</Link> <StatusBadge status={a.status} />{" "}
                <span className="muted small">
                  {a.effective_deadline ? `due ${a.effective_deadline.date} ` : ""}
                  {a.next_action ? `· ${a.next_action.text}` : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Your workspace">
        <p>
          Your files stay in your workspace folder. In <Link to="/workspace">Workspace</Link> you can check that every
          tool is set up and set the folder up for your own AI agent, such as Claude Code or Codex.
        </p>
      </Card>
    </>
  );
}
