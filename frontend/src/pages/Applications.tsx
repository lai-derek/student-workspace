// Every application, whether or not it has a resume or an opportunity.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError, type Application, type ApplicationList, type FolderTaken, type FullApplication } from "../api";
import { Button, Card, EmptyState, ErrorNote, Field, StatusBadge } from "../kit";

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

function Rows({ items }: { items: Application[] }) {
  return (
    <table className="terms">
      <thead>
        <tr>
          <th>Application</th>
          <th>Status</th>
          <th>Deadline</th>
          <th>Next action</th>
          <th>Resume</th>
        </tr>
      </thead>
      <tbody>
        {items.map((a) => (
          <tr key={a.path}>
            <td>
              <Link to={`/applications/${a.application_id}`}>{a.title}</Link>
              {a.opportunity?.organization && <div className="muted small">{a.opportunity.organization}</div>}
            </td>
            <td>
              <StatusBadge status={a.status} archived={a.archived} />
            </td>
            <td className="small">
              {a.effective_deadline?.date}
              {a.effective_deadline?.source === "stated" && <span className="muted"> unverified</span>}
            </td>
            <td className="small">{a.next_action?.text}</td>
            <td className="small">{a.resume && (a.resume.deleted ? "deleted" : a.resume.label)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function Applications() {
  const navigate = useNavigate();
  const [list, setList] = useState<ApplicationList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [form, setForm] = useState<"new" | "folder" | null>(null);
  const [title, setTitle] = useState("");
  const [link, setLink] = useState("");
  const [appliedOn, setAppliedOn] = useState("");
  const [folder, setFolder] = useState("");
  const [showClosed, setShowClosed] = useState(false);

  const load = useCallback(() => api.applications().then(setList, (e: Error) => setLoadError(e.message)), []);
  useEffect(() => {
    void load();
  }, [load]);

  const { start, dialog, error, setError } = useFolderChoice((a) => navigate(`/applications/${a.application_id}`));

  function submit(event: FormEvent) {
    event.preventDefault();
    if (form === "folder") {
      void start(() => api.addFolder({ folder, title: title.trim() || undefined, link: link.trim() || undefined }));
    } else {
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

  const open = list?.applications.filter((a) => a.open) ?? [];
  const closed = list?.applications.filter((a) => !a.open) ?? [];

  return (
    <>
      <h1>Applications</h1>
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
      <Card
        title="Open applications"
        actions={
          <>
            <Button
              onClick={() => {
                setForm(form === "folder" ? null : "folder");
                setFolder(list?.folders[0] ?? "");
              }}
            >
              Add existing folder
            </Button>
            <Button variant="primary" onClick={() => setForm(form === "new" ? null : "new")}>
              {form === "new" ? "Cancel" : "New application"}
            </Button>
          </>
        }
      >
        {form && (
          <form onSubmit={submit} className="card" style={{ background: "#fafbfc" }}>
            {form === "folder" && (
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
              hint={form === "new" ? "To start from an opportunity, use Start application on the board." : "Leave empty to use the folder's name."}
            >
              <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} required={form === "new"} />
            </Field>
            <Field label="Link (optional)">
              <input type="text" value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://" />
            </Field>
            {form === "new" && (
              <Field label="I already applied on (optional)">
                <input type="date" value={appliedOn} onChange={(e) => setAppliedOn(e.target.value)} />
              </Field>
            )}
            <Button variant="primary" type="submit" disabled={form === "new" ? !title.trim() : !folder}>
              {form === "new" ? "Create application" : "Add folder"}
            </Button>
          </form>
        )}
        {loadError ? (
          <ErrorNote error={`Could not load applications. ${loadError}`} />
        ) : list === null ? (
          <p className="muted">Loading applications…</p>
        ) : open.length === 0 ? (
          form ? null : (
            <EmptyState title="No open applications">
              <p>Start one from an opportunity, or with New application.</p>
            </EmptyState>
          )
        ) : (
          <Rows items={open} />
        )}
      </Card>
      {closed.length > 0 && (
        <Card
          title={`History (${closed.length})`}
          actions={<Button onClick={() => setShowClosed(!showClosed)}>{showClosed ? "Hide" : "Show"}</Button>}
        >
          {showClosed && <Rows items={closed} />}
        </Card>
      )}
    </>
  );
}
