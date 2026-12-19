// Application tracker: every application, whether or not it has a resume or an opportunity.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError, type Application, type ApplicationList, type FolderTaken, type FullApplication } from "../api";
import { Badge, Button, Card, EmptyState, ErrorNote, Field, StatusBadge, preparationLabel, words } from "../kit";
import { setPreparationRecord, syncPreparationsFromList } from "../preparationStore";
import { useOnSectionReturn } from "../sectionVisibility";
import { setPreferences, usePreferences } from "../shell/prefs";
import TrackerBoard from "./TrackerBoard";

type TrackerView = "open" | "follow-up" | "history";
type MoreForm = "manual" | "folder" | null;

/** Runs a start; if its folder exists, asks which folder to use instead of choosing one. */
export function useFolderChoice(onStarted: (application: FullApplication) => void) {
  const [taken, setTaken] = useState<FolderTaken | null>(null);
  const [retry, setRetry] = useState<((folder?: string) => Promise<FullApplication>) | null>(null);
  const [error, setError] = useState<string | null>(null);

  const start = async (action: (folder?: string) => Promise<FullApplication>, folder?: string) => {
    setError(null);
    try {
      const application = await action(folder);
      setTaken(null);
      if (application.preparation !== undefined) {
        setPreparationRecord(application.application_id, application.title, application.preparation);
      }
      onStarted(application);
    } catch (e) {
      const choice = e instanceof ApiError ? e.data.folder_taken : undefined;
      if (!choice) return setError((e as Error).message);
      setTaken(choice);
      setRetry(() => action);
    }
  };

  const dialog = taken && retry && (
    <div className="card" role="alert">
      <p>
        <code>{taken.folder}</code> already exists{taken.usable ? "." : " and is another application."} Which folder
        should this application use?
      </p>
      <div className="row">
        {taken.usable && (
          <Button size="small" variant="primary" onClick={() => start(retry, taken.folder)}>
            Use that folder
          </Button>
        )}
        <Button size="small" onClick={() => start(retry, taken.alternative)}>
          Create {taken.alternative}
        </Button>
        <Button size="small" variant="ghost" onClick={() => setTaken(null)}>
          Cancel
        </Button>
      </div>
    </div>
  );
  return { start, dialog, error, setError };
}

function isValidRoleLink(value: string): boolean {
  const trimmed = value.trim();
  if (!/^https?:\/\/\S+$/i.test(trimmed)) return false;
  try {
    const parsed = new URL(trimmed);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

function isFollowUp(a: Application): boolean {
  return a.open && (a.status === "submitted" || a.status === "interview" || a.status === "offered" || Boolean(a.next_action?.date));
}

function trackerNextAction(a: Application): string {
  if (a.next_action?.text) return a.next_action.text;
  if (a.archived) return "Archived";
  if (a.preparation) {
    const { status, progress, questions } = a.preparation;
    if (status === "running") return `Preparing (${progress.done}/${progress.total})`;
    if (status === "waiting_for_student") {
      return questions > 0 ? `Answer ${questions} question${questions === 1 ? "" : "s"}` : "Needs your input";
    }
    if (status === "ready_for_review") return "Review prepared package";
    if (status === "paused" || status === "interrupted" || status === "failed") return "Retry preparation";
  }
  if (a.resume?.deleted) return "Choose a resume";
  if (a.status === "not-started" || a.status === "in-progress") {
    if (!a.posting) return "Add posting";
    if (!a.resume) return "Choose a resume";
    return "Prepare application";
  }
  if (a.status === "submitted") return a.has_recorded_submission ? "Follow up" : "Record submission copy";
  if (a.status === "interview") return a.interview_on ? "Prepare for interview" : "Schedule or prepare";
  if (a.status === "offered") return "Review offer";
  return "Closed";
}

function preparationSummaryLabel(prep: NonNullable<Application["preparation"]>): { text: string; tone: "ok" | "warning" | "error" | "neutral" } {
  const label = preparationLabel(prep.status);
  if (prep.status === "running") return { text: `${label} ${prep.progress.done}/${prep.progress.total}`, tone: "neutral" };
  if (prep.status === "waiting_for_student") {
    return { text: prep.questions > 0 ? `${label} (${prep.questions})` : label, tone: "warning" };
  }
  if (prep.status === "ready_for_review") return { text: label, tone: "ok" };
  if (prep.status === "failed") return { text: label, tone: "error" };
  if (prep.status === "paused" || prep.status === "interrupted") return { text: label, tone: "warning" };
  return { text: label, tone: "neutral" };
}

function trackerDate(a: Application): { label: string; unverified?: boolean } {
  if (a.status === "interview" && a.interview_on) return { label: `Interview ${a.interview_on}` };
  if (a.next_action?.date) return { label: `By ${a.next_action.date}` };
  if (a.effective_deadline?.date) {
    return { label: `Due ${a.effective_deadline.date}`, unverified: a.effective_deadline.source === "stated" };
  }
  const latest = a.history[a.history.length - 1]?.on ?? a.updated_at.slice(0, 10);
  const prefix = a.status === "submitted" ? "Sent" : !a.open ? "Closed" : "Updated";
  return { label: `${prefix} ${latest}` };
}

function matchesSearch(a: Application, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const fields = [
    a.opportunity?.organization ?? "",
    a.title,
    words(a.status),
    trackerNextAction(a),
    trackerDate(a).label,
  ];
  return fields.some((field) => field.toLowerCase().includes(q));
}

function Rows({ items }: { items: Application[] }) {
  return (
    <table className="terms">
      <thead>
        <tr>
          <th>Company</th>
          <th>Role</th>
          <th>Status</th>
          <th>Next action</th>
          <th>Date</th>
        </tr>
      </thead>
      <tbody>
        {items.map((a) => {
          const date = trackerDate(a);
          return (
            <tr key={a.path}>
              <td className="small">{a.opportunity?.organization ?? "—"}</td>
              <td>
                <Link to={`/applications/${a.application_id}`}>{a.title}</Link>
              </td>
              <td>
                <StatusBadge status={a.status} archived={a.archived} />
                {a.preparation && (() => {
                  const badge = preparationSummaryLabel(a.preparation);
                  return (
                    <>
                      {" "}
                      <Badge tone={badge.tone}>{badge.text}</Badge>
                    </>
                  );
                })()}
              </td>
              <td className="small">{trackerNextAction(a)}</td>
              <td className="small">
                {date.label}
                {date.unverified && <span className="muted"> (unverified)</span>}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export default function Applications() {
  const navigate = useNavigate();
  const [list, setList] = useState<ApplicationList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(false);
  const [roleLink, setRoleLink] = useState("");
  const [moreOpen, setMoreOpen] = useState(false);
  const [moreForm, setMoreForm] = useState<MoreForm>(null);
  const [title, setTitle] = useState("");
  const [link, setLink] = useState("");
  const [appliedOn, setAppliedOn] = useState("");
  const [folder, setFolder] = useState("");
  const [view, setView] = useState<TrackerView>("open");
  const [search, setSearch] = useState("");
  const { prefs } = usePreferences();
  const layout = prefs.tracker_view;

  const load = useCallback(
    () =>
      api.applications().then(
        (next) => {
          setList(next);
          setLoadError(null);
          syncPreparationsFromList(next.applications);
        },
        (e: Error) => setLoadError(e.message),
      ),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);
  useOnSectionReturn(() => void load());

  const { start, dialog, error, setError } = useFolderChoice((a) => {
    // The page stays mounted: don't leave a sent form to be sent again.
    setShowNew(false);
    setRoleLink("");
    setMoreForm(null);
    setTitle("");
    setLink("");
    setAppliedOn("");
    setFolder("");
    navigate(`/applications/${a.application_id}`);
  });

  function submitRoleLink(event: FormEvent) {
    event.preventDefault();
    if (!isValidRoleLink(roleLink)) return;
    void start((chosen) =>
      api.startApplication({
        link: roleLink.trim(),
        folder: chosen,
      }),
    );
  }

  function submitMore(event: FormEvent) {
    event.preventDefault();
    if (moreForm === "folder") {
      void start(() => api.addFolder({ folder, title: title.trim() || undefined, link: link.trim() || undefined }));
    } else if (moreForm === "manual") {
      void start((chosen) =>
        api.startApplication({
          title: title.trim(),
          link: link.trim() || undefined,
          applied_on: appliedOn || undefined,
          folder: chosen,
        }),
      );
    }
  }

  async function keep(path: string) {
    try {
      await api.keepDuplicate(path);
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const all = list?.applications ?? [];
  const open = all.filter((a) => a.open);
  const followUp = all.filter(isFollowUp);
  const history = all.filter((a) => !a.open);
  const scoped = view === "open" ? open : view === "follow-up" ? followUp : history;
  const visible = scoped.filter((a) => matchesSearch(a, search));
  const activePreparations = open.filter(
    (a) =>
      a.preparation &&
      (a.preparation.status === "running" || a.preparation.status === "waiting_for_student"),
  );

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <h1 className="grow" style={{ margin: 0 }}>
          Applications
        </h1>
        <Link to="/opportunities">Choose from Opportunities</Link>
        <Button variant="primary" onClick={() => setShowNew((prev) => !prev)}>
          {showNew ? "Cancel" : "New application"}
        </Button>
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {dialog}
      {list?.problems.map((problem) => (
        <ErrorNote key={problem.path} error={`${problem.path}: ${problem.error}`} />
      ))}
      {list?.duplicates.map((duplicate) => (
        <div className="card" role="alert" key={duplicate.application_id}>
          <p>
            These folders have the same application ID. Which one should keep it? Nothing is deleted: each other folder
            becomes a separate, archived application.
          </p>
          {duplicate.paths.map((path) => (
            <div className="row" key={path}>
              <code className="grow">{path}</code>
              <Button size="small" onClick={() => keep(path)}>
                Keep this one
              </Button>
            </div>
          ))}
        </div>
      ))}
      {showNew && (
        <form onSubmit={submitRoleLink} className="card" style={{ background: "#fafbfc" }}>
          <Field
            label="Role link"
            hint="Paste a valid role link to start an application without naming it or finding a folder."
          >
            <input
              type="text"
              value={roleLink}
              onChange={(e) => setRoleLink(e.target.value)}
              placeholder="https://"
            />
          </Field>
          <div className="row">
            <Button variant="primary" type="submit" disabled={!isValidRoleLink(roleLink)}>
              Start application
            </Button>
            <Link to="/opportunities">Choose from Opportunities</Link>
          </div>
        </form>
      )}
      {activePreparations.length > 0 && (
        <div className="prep-notice" aria-label="Active preparation">
          <strong className="small">Preparation activity:</strong>{" "}
          {activePreparations.map((a, index) => (
            <span key={a.application_id} className="small">
              {index > 0 ? " · " : ""}
              <Link to={`/applications/${a.application_id}`}>{a.title}</Link>{" "}
              ({preparationSummaryLabel(a.preparation!).text})
            </span>
          ))}
        </div>
      )}
      <Card>
        <div className="toolbar tracker-toolbar" style={{ marginBottom: 12 }}>
          <div className="tabs" role="tablist" aria-label="Application views" style={{ marginBottom: 0 }} hidden={layout === "board"}>
            <button
              type="button"
              role="tab"
              aria-selected={view === "open"}
              className={`tab ${view === "open" ? "active" : ""}`}
              onClick={() => setView("open")}
            >
              Open ({open.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === "follow-up"}
              className={`tab ${view === "follow-up" ? "active" : ""}`}
              onClick={() => setView("follow-up")}
            >
              Follow-up ({followUp.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === "history"}
              className={`tab ${view === "history" ? "active" : ""}`}
              onClick={() => setView("history")}
            >
              History ({history.length})
            </button>
          </div>
          <div className="row" role="group" aria-label="Layout">
            <Button size="small" variant={layout === "board" ? "primary" : "secondary"} aria-pressed={layout === "board"}
              onClick={() => void setPreferences({ tracker_view: "board" })}>Board</Button>
            <Button size="small" variant={layout === "table" ? "primary" : "secondary"} aria-pressed={layout === "table"}
              onClick={() => void setPreferences({ tracker_view: "table" })}>Table</Button>
          </div>
          <input
            type="search"
            className="tracker-search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search company, role, or next action"
            aria-label="Search applications"
          />
        </div>
        {loadError && <ErrorNote error={`Could not load applications. ${loadError}`} />}
        {list !== null && layout === "board" && all.some((a) => matchesSearch(a, search)) ? (
          <TrackerBoard items={all.filter((a) => matchesSearch(a, search))} onChanged={() => void load()}
            badge={(a) => (a.preparation ? preparationSummaryLabel(a.preparation) : null)} />
        ) : list === null ? (
          !loadError && <p className="muted">Loading applications…</p>
        ) : visible.length === 0 ? (
          search.trim() ? (
            <EmptyState title="No matching applications">
              <p>Try clearing your search or switching views.</p>
            </EmptyState>
          ) : view === "open" ? (
            <EmptyState title="No open applications">
              <p>
                <Link to="/opportunities">Choose from Opportunities</Link> or paste a role link above.
              </p>
            </EmptyState>
          ) : view === "follow-up" ? (
            <EmptyState title="No applications needing follow-up">
              <p>Submitted, interview, offered, or dated follow-up applications appear here.</p>
            </EmptyState>
          ) : (
            <EmptyState title="No closed or archived applications">
              <p>Rejected, withdrawn, or archived applications appear here.</p>
            </EmptyState>
          )
        ) : (
          <Rows items={visible} />
        )}
      </Card>
      <details
        className="card"
        open={moreOpen}
        onToggle={(e) => setMoreOpen(e.currentTarget.open)}
      >
        <summary className="disclosure-summary">More</summary>
        <div style={{ marginTop: 12 }}>
          <div className="row" style={{ marginBottom: moreForm ? 12 : 0 }}>
            <Button
              size="small"
              onClick={() => {
                setMoreForm(moreForm === "manual" ? null : "manual");
              }}
            >
              {moreForm === "manual" ? "Cancel manual record" : "Manual record"}
            </Button>
            <Button
              size="small"
              onClick={() => {
                setMoreForm(moreForm === "folder" ? null : "folder");
                setFolder(list?.folders[0] ?? "");
              }}
            >
              {moreForm === "folder" ? "Cancel folder import" : "Add existing folder"}
            </Button>
          </div>
          {moreForm && (
            <form onSubmit={submitMore} className="card" style={{ background: "#fafbfc", marginBottom: 0 }}>
              {moreForm === "folder" && (
                <Field
                  label="Folder"
                  hint={
                    list?.folders.length
                      ? "Only application.json is added. Nothing else in the folder changes."
                      : "Every folder in applications/ is already an application."
                  }
                >
                  <select value={folder} onChange={(e) => setFolder(e.target.value)} required>
                    {list?.folders.map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                  </select>
                </Field>
              )}
              <Field
                label="Title"
                hint={moreForm === "folder" ? "Leave empty to use the folder's name." : undefined}
              >
                <input
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  required={moreForm === "manual"}
                />
              </Field>
              <Field label="Link (optional)">
                <input type="text" value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://" />
              </Field>
              {moreForm === "manual" && (
                <Field label="I already applied on (optional)">
                  <input type="date" value={appliedOn} onChange={(e) => setAppliedOn(e.target.value)} />
                </Field>
              )}
              <Button variant="primary" type="submit" disabled={moreForm === "manual" ? !title.trim() : !folder}>
                {moreForm === "manual" ? "Create manual record" : "Add folder"}
              </Button>
            </form>
          )}
        </div>
      </details>
    </>
  );
}
