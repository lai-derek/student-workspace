// The resume drive: every resume by name, whether or not an application uses it.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { api, ApiError, type ResumeImport, type ResumeSummary } from "../api";
import { savedName } from "../profileFacts";
import { saveFile } from "../download";
import { notify } from "../notifications";
import { Badge, Button, Card, EmptyState, ErrorNote, Field, Menu, NameForm, versionLabel } from "../kit";
import { useOnSectionReturn } from "../sectionVisibility";
import ImportResume from "./ImportResume";

type Start = "empty" | "tex" | "copy";
type Sort = "recent" | "name" | "used";

const uses = (resume: ResumeSummary) => resume.versions.flatMap((version) => version.used_by);

export default function Resumes() {
  const navigate = useNavigate();
  // An application page can send the student here to make a resume for it.
  const [params] = useSearchParams();
  const [forApplication, setForApplication] = useState(params.get("application") ?? "");
  // From an application that needs a starting résumé: a row selects it and returns there.
  const pickFor = params.get("pick") ?? "";
  const pickJob = params.get("job") ?? undefined;
  const [versionFor, setVersionFor] = useState<Record<string, string>>({});
  const [choosing, setChoosing] = useState("");
  const copySource = params.get("copy") ?? "";
  const [resumes, setResumes] = useState<ResumeSummary[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(Boolean(forApplication));
  const [importing, setImporting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState(params.get("name") ?? "");
  const [name, setName] = useState("");
  const [template, setTemplate] = useState("jake");
  const [start, setStart] = useState<Start>(copySource ? "copy" : "empty");
  const [tex, setTex] = useState("");
  const [copyFrom, setCopyFrom] = useState(copySource);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<Sort>("recent");
  const [showArchived, setShowArchived] = useState(false);
  const [renaming, setRenaming] = useState("");

  // The page stays mounted, so a later link can ask for another resume. A
  // sidebar return leaves the form as it was.
  const location = useLocation();
  const [linkKey, setLinkKey] = useState(location.key);
  if (location.key !== linkKey) {
    setLinkKey(location.key);
    if (!location.state?.restored && params.has("application")) {
      setForApplication(params.get("application") ?? "");
      setCreating(true);
      setTitle(params.get("name") ?? "");
      setStart(copySource ? "copy" : "empty");
      setCopyFrom(copySource);
      setTex("");
    }
  }

  const load = useCallback(
    () =>
      api.resumes().then(
        (next) => {
          setResumes(next);
          setLoadError(null);
        },
        (e: Error) => setLoadError(e.message),
      ),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);
  useOnSectionReturn(() => void load());
  useEffect(() => {
    // Without a saved name the field just starts empty.
    if (creating) savedName().then((saved) => setName((typed) => typed || saved), () => undefined);
  }, [creating]);

  const copySources =
    resumes?.flatMap((resume) =>
      resume.versions.map((version) => ({
        id: version.id,
        label: `${resume.name} · ${versionLabel(version.name)}`,
        pinned: version.pinned,
      })),
    ) ?? [];

  const needle = search.trim().toLowerCase();
  const shown = (resumes ?? [])
    .filter((r) => r.archived === showArchived)
    .filter((r) => !needle || `${r.name} ${uses(r).map((u) => u.title).join(" ")}`.toLowerCase().includes(needle));
  const lastEdited = (r: ResumeSummary) =>
    r.versions.reduce((latest, v) => (v.updated_at > latest ? v.updated_at : latest), r.updated_at);
  shown.sort((a, b) => {
    const pinned = Number(b.versions.some((v) => v.pinned)) - Number(a.versions.some((v) => v.pinned));
    if (pinned) return pinned;
    if (sort === "name") return a.name.localeCompare(b.name);
    if (sort === "used") return uses(b).length - uses(a).length;
    return lastEdited(b).localeCompare(lastEdited(a));
  });

  async function readFile(input: HTMLInputElement) {
    const file = input.files?.[0];
    setTex("");
    setError(null);
    if (!file) return;
    try {
      const contents = await file.text();
      if (input.isConnected && input.files?.[0] === file) setTex(contents);
    } catch (e) {
      if (input.isConnected && input.files?.[0] === file) {
        setError(`Could not read the LaTeX file. ${(e as Error).message}`);
      }
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const version = await api.createResume({
        resume_name: title.trim(),
        name: name || "Your Name",
        template,
        tex: start === "tex" ? tex : undefined,
        copy_from: start === "copy" ? copyFrom : undefined,
      });
      if (forApplication) await api.linkResume(forApplication, version.id);
      // The page stays mounted: don't leave a sent form to be sent again.
      setCreating(false);
      setForApplication("");
      setTitle("");
      setName("");
      setStart("empty");
      setTex("");
      setCopyFrom("");
      navigate(`/resumes/${version.id}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function imported(result: ResumeImport, inBackground: boolean) {
    const notes = [...result.notes];
    if (forApplication) {
      // The resume exists by now, so a failed link is reported on it instead of losing it.
      await api.linkResume(forApplication, result.version_id).catch((e: Error) => {
        notes.push(`It couldn't be linked to the application: ${e.message}`);
      });
    }
    const open = () => navigate(`/resumes/${result.version_id}`, { state: { imported: { ...result, notes } } });
    if (!inBackground) return open();
    notify("Your résumé is imported.", { ms: 10000, action: { label: "Open", run: open } });
    void load();
  }

  // Selecting pins the version as a starting point (the preparation only starts from pinned versions),
  // chooses it for the job the application showed, and goes back to the application.
  const versionToUse = (resume: ResumeSummary) =>
    resume.versions.find((v) => v.id === versionFor[resume.id]) ??
    resume.versions.find((v) => v.pinned) ??
    resume.versions[0];
  async function select(resume: ResumeSummary) {
    const version = versionToUse(resume);
    setError(null);
    setChoosing(resume.id);
    try {
      if (!version.pinned) await api.setPinned(version.id, true);
      if (pickJob !== undefined) await api.choosePreparationResume(pickFor, version.id, pickJob);
      // Back must not return to a picker whose question is already answered.
      navigate(`/applications/${encodeURIComponent(pickFor)}`, { replace: true });
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 409
          ? "This preparation changed. Go back to the application to see the latest."
          : (e as Error).message,
      );
    } finally {
      setChoosing("");
    }
  }

  async function change(action: () => Promise<unknown>): Promise<boolean> {
    setError(null);
    try {
      await action();
      await load();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    }
  }

  async function archive(resume: ResumeSummary) {
    const archived = !resume.archived;
    if (!(await change(() => api.archiveResume(resume.id, archived)))) return;
    notify(`${archived ? "Archived" : "Unarchived"} ${resume.name}.`, {
      ms: 8000, action: { label: "Undo", run: () => void change(() => api.archiveResume(resume.id, !archived)) },
    });
  }

  return (
    <>
      <div className="row page-head">
        <h1 className="grow">{pickFor ? "Choose a résumé" : "Résumés"}</h1>
        <Button disabled={saving} onClick={() => setImporting(true)}>Import</Button>
        <Button
          variant={creating ? "secondary" : "primary"}
          disabled={saving}
          onClick={() => {
            setTex("");
            setError(null);
            setCreating(!creating);
          }}
        >
          {creating ? "Cancel" : "New résumé"}
        </Button>
      </div>
      {pickFor && (
        <p className="small" role="status">
          Your application will start from the one you choose. <Link to={`/applications/${encodeURIComponent(pickFor)}`}>Back to the application</Link>
        </p>
      )}
      <ErrorNote error={error} onClose={() => setError(null)} />
      <Card>
        {importing && (
          <ImportResume defaultName={title} onImported={imported} onClose={() => setImporting(false)} />
        )}
        {creating && (
          <form onSubmit={submit} className="card card-inset" aria-label="New résumé">
            <Field
              label="Résumé name"
              hint={forApplication ? "It will be linked to the application you came from." : "For example, Research or Hardware"}
            >
              <input type="text" value={title} autoFocus onChange={(e) => setTitle(e.target.value)} required />
            </Field>
            <div className="row">
              <Field label="Start from">
                <select
                  value={start}
                  onChange={(e) => {
                    setTex("");
                    setStart(e.target.value as Start);
                  }}
                >
                  <option value="empty">Blank résumé</option>
                  <option value="copy" disabled={!resumes?.length}>
                    Copy an existing résumé
                  </option>
                  <option value="tex">Import a LaTeX résumé</option>
                </select>
              </Field>
              {start !== "copy" && (
                <Field label="Template">
                  <select value={template} onChange={(e) => setTemplate(e.target.value)}>
                    <option value="jake">Technical</option>
                    <option value="classic">Classic (Harvard-style)</option>
                    <option value="modern">Modern</option>
                  </select>
                </Field>
              )}
            </div>
            {start === "tex" && (
              <Field
                label=".tex file"
                hint="Studio uses this file to import your résumé content. Previews and downloads use Typst."
              >
                <input type="file" accept=".tex,text/plain" required onChange={(e) => readFile(e.currentTarget)} />
              </Field>
            )}
            {start === "copy" && (
              <Field
                label="Résumé to copy"
                hint="Copies the selected version's content, template and layout into a separate résumé."
              >
                <select value={copyFrom} onChange={(e) => setCopyFrom(e.target.value)} required>
                  <option value="">Choose…</option>
                  {[
                    { label: "Starting points", sources: copySources.filter((source) => source.pinned) },
                    { label: "Other résumés", sources: copySources.filter((source) => !source.pinned) },
                  ]
                    .filter(({ sources }) => sources.length > 0)
                    .map(({ label, sources }) => (
                      <optgroup key={label} label={label}>
                        {sources.map((source) => (
                          <option key={source.id} value={source.id}>
                            {source.label}
                          </option>
                        ))}
                      </optgroup>
                    ))}
                </select>
              </Field>
            )}
            {start === "empty" && (
              <Field label="Your name">
                <input type="text" value={name} onChange={(e) => setName(e.target.value)} required />
              </Field>
            )}
            <Button variant="primary" type="submit" disabled={saving || !title.trim() || (start === "tex" && !tex)}>
              {saving ? "Creating…" : "Create résumé"}
            </Button>
          </form>
        )}
        {loadError && <ErrorNote error={`Could not load résumés. ${loadError}`} />}
        {resumes === null ? (
          !loadError && <p className="muted">Loading résumés…</p>
        ) : resumes.length === 0 ? (
          creating ? null : (
            <EmptyState title="No résumés yet"><p>Import the one you have, or start a new one.</p></EmptyState>
          )
        ) : (
          <>
            <div className="row" style={{ marginBottom: 8 }}>
              <input
                type="search"
                aria-label="Search résumés"
                placeholder="Search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <select aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value as Sort)} style={{ width: "auto" }}>
                <option value="recent">Recently edited</option>
                <option value="name">Name</option>
                <option value="used">Most used</option>
              </select>
              <label className="check small">
                <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} /> Show archived
              </label>
            </div>
            {shown.length === 0 ? (
              <p className="muted">{showArchived ? "No archived résumés." : "No résumés match."}</p>
            ) : (
              <table className="terms">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Last edited</th>
                    <th>Used by</th>
                    <th><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((r) => (
                    <tr key={r.id}>
                      <td>
                        {renaming === r.id ? (
                          <NameForm label="Résumé name" initial={r.name} onCancel={() => setRenaming("")}
                            onSave={(next) => void change(() => api.renameResume(r.id, next)).then((saved) => { if (saved) setRenaming(""); })} />
                        ) : pickFor ? <strong>{r.name}</strong> : <Link to={`/resumes/${r.versions[0].id}`}>{r.name}</Link>}{" "}
                        {r.versions.some((v) => v.pinned) && <Badge tone="neutral">Starting point</Badge>}
                        {r.versions.length > 1 && <div className="muted small">{r.versions.length} versions</div>}
                      </td>
                      <td>
                        {new Date(lastEdited(r)).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}
                      </td>
                      <td className="small">
                        {uses(r).map((use) => (
                          <div key={use.path}><Link to={`/applications/${use.application_id}`}>{use.title}</Link></div>
                        ))}
                      </td>
                      <td>
                        {pickFor && (
                          <div className="row" style={{ marginBottom: 6 }}>
                            {r.versions.length > 1 && (
                              <select
                                aria-label={`Version of ${r.name}`}
                                style={{ width: "auto" }}
                                value={versionToUse(r).id}
                                onChange={(e) => setVersionFor({ ...versionFor, [r.id]: e.target.value })}
                              >
                                {r.versions.map((v) => (
                                  <option key={v.id} value={v.id}>
                                    {versionLabel(v.name)}
                                  </option>
                                ))}
                              </select>
                            )}
                            <Button
                              variant="primary"
                              aria-label={`Use ${r.name}`}
                              disabled={Boolean(choosing)}
                              onClick={() => void select(r)}
                            >
                              {choosing === r.id ? "Choosing…" : "Use this résumé"}
                            </Button>
                            <Link className="btn btn-ghost btn-small" to={`/resumes/${r.versions[0].id}`}>
                              Open in Studio
                            </Link>
                          </div>
                        )}
                        <Menu label={`Actions for ${r.name}`}>
                          <button type="button" onClick={() =>
                            void saveFile(api.downloadUrl(r.versions[0].id, "pdf"), `${r.name} ${versionLabel(r.versions[0].name)}.pdf`)
                              .catch((e: Error) => setError(e.message))}>Download PDF</button>
                          {r.source_name && (
                            <button type="button" onClick={() =>
                              void saveFile(api.originalFileUrl(r.id), r.source_name!).catch((e: Error) => setError(e.message))}>
                              Download the original file
                            </button>
                          )}
                          <button type="button" onClick={() => setRenaming(r.id)}>Rename</button>
                          <button type="button" onClick={() => void archive(r)}>
                            {r.archived ? "Unarchive" : "Archive"}
                          </button>
                          <button type="button" className="danger" onClick={() => {
                            const users = uses(r).map((use) => use.title).join(", ");
                            const warning = users
                              ? `${r.name} is used by ${users}. They will show that their résumé was deleted; copies already submitted are kept. Delete it?`
                              : `Delete ${r.name}${r.versions.length > 1 ? ` and its ${r.versions.length} versions` : ""}? Files you downloaded are kept.`;
                            if (window.confirm(warning)) void change(() => api.deleteResume(r.id, Boolean(users)));
                          }}>Delete</button>
                        </Menu>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </Card>
    </>
  );
}
