// The integrated assistant for one selected bullet: what it will use (removable labels), the actions,
// and each edit's source, Compare and Undo. A request keeps the bullet it was made for: selecting
// another bullet or role while it runs never retargets it.
import { sectionHref } from "../inlineLinks";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import {
  api,
  type Application,
  type Bullet,
  type BulletAction,
  type BulletEdit,
  type Entry,
  type ProjectSource,
  type Version,
} from "../api";
import { Badge, Button, ErrorNote, Field } from "../kit";
import { formatted } from "../markup";

interface Target {
  versionId: string;
  bullet: Bullet;
  entry: Entry;
}

interface Outcome {
  target: Target;
  status: string;
  message: string;
  edit?: BulletEdit;
  suggestion?: string;
  unreadable: { label: string; reason: string }[];
}

function locate(version: Version, id: string | null): { entry: Entry; bullet?: Bullet } | null {
  if (!id) return null;
  for (const section of version.sections)
    for (const entry of section.entries) {
      if (entry.id === id) return { entry };
      const bullet = entry.bullets.find((b) => b.id === id);
      if (bullet) return { entry, bullet };
    }
  return null;
}

function short(text: string, size = 70) {
  return text.length > size ? text.slice(0, size - 1) + "…" : text;
}

function Chip({ label, onRemove }: { label: string; onRemove?: () => void }) {
  return (
    <span className="context-chip">
      {label}
      {onRemove && (
        <button type="button" aria-label={`Remove ${label}`} onClick={onRemove}>
          ×
        </button>
      )}
    </span>
  );
}

const ACTIONS: [BulletAction, string][] = [
  ["improve", "Improve wording"],
  ["shorten", "Shorten"],
  ["role", "Check against role"],
];

export default function AssistantPanel({
  version,
  selected,
  onChanged,
}: {
  version: Version;
  selected: string | null;
  /** Reload the version (and its preview) after the server changed it. */
  onChanged: (versionId: string) => void;
}) {
  const found = locate(version, selected);
  const entry = found?.entry ?? null;
  const bullet = found?.bullet ?? null;
  const [applications, setApplications] = useState<Application[]>([]);
  const [role, setRole] = useState(version.used_by.find((use) => use.open)?.application_id ?? "");
  const [useRole, setUseRole] = useState(true);
  const [sources, setSources] = useState<ProjectSource[] | null>(null);
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  const [text, setText] = useState("");
  const [inflight, setInflight] = useState<Target | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [latest, setLatest] = useState<{ target: Target; edit: BulletEdit } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);
  const sourcesToken = useRef(0);
  const historyToken = useRef(0);

  useEffect(() => {
    mounted.current = true;
    api.applications().then((list) => mounted.current && setApplications(list.applications), () => undefined);
    return () => {
      mounted.current = false;
    };
  }, []);

  const entryId = entry?.id ?? null;
  const loadSources = useCallback(() => {
    // A late answer for an earlier entry is ignored.
    const token = ++sourcesToken.current;
    if (!entryId) return;
    const current = () => mounted.current && token === sourcesToken.current;
    api.projectSources(entryId).then(
      (rows) => current() && setSources(rows),
      (e: Error) => current() && setError(`Could not load the project's sources. ${e.message}`),
    );
  }, [entryId]);
  useEffect(() => {
    setSources(null);
    setRemoved(new Set());
    loadSources();
  }, [loadSources]);

  // The latest assistant edit of the selected bullet, so Compare and Undo survive a reload,
  // a version switch or a new request while the server can still undo it.
  const bulletId = bullet?.id ?? null;
  useEffect(() => {
    const token = ++historyToken.current;
    setLatest(null);
    if (!bullet || !entry || !bulletId) return;
    const target: Target = { versionId: version.id, bullet, entry };
    api.bulletEdits(version.id, bulletId).then(
      (rows) => {
        if (!mounted.current || token !== historyToken.current) return;
        const edit = rows.find((row) => row.can_undo);
        setLatest(edit ? { target, edit } : null);
      },
      () => undefined,
    );
    // The bullet and entry objects change with every reload; the ids and update time say when to look again.
  }, [version.id, version.updated_at, bulletId]);

  const used = new Set(version.used_by.map((use) => use.application_id));
  const roles = applications.filter((a) => a.open || used.has(a.application_id));
  const roleTitle = role
    ? roles.find((a) => a.application_id === role)?.title ?? "Chosen application"
    : version.posting_text.trim()
      ? "This résumé's pasted posting"
      : "";
  const roleActive = useRole && Boolean(roleTitle);
  const attached = (sources ?? []).filter((s) => !removed.has(s.id));

  async function ask(action: BulletAction) {
    if (!bullet || !entry || inflight) return;
    // The request is fixed to this version and bullet now; later selection changes don't move it.
    const target: Target = { versionId: version.id, bullet, entry };
    setInflight(target);
    setOutcome(null);
    setError(null);
    try {
      const result = await api.assistantEdit(version.id, bullet.id, {
        action,
        request: action === "ask" ? text.trim() : "",
        base_text: bullet.text,
        sources: attached.map((s) => s.id),
        application_id: roleActive && role ? role : null,
        use_role: roleActive,
      });
      if (!mounted.current) return;
      setOutcome({ target, ...result });
      if (action === "ask" && result.status === "applied") setText("");
      onChanged(target.versionId);
    } catch (e) {
      if (mounted.current) setError((e as Error).message);
    } finally {
      if (mounted.current) setInflight(null);
    }
  }

  async function undo(edit: BulletEdit, target: Target) {
    setError(null);
    try {
      const result = await api.undoEdit(edit.id);
      if (!mounted.current) return;
      setOutcome((current) => (current?.edit?.id === edit.id ? { ...current, edit: result.edit } : current));
      setLatest((current) => (current?.edit.id === edit.id ? null : current));
      onChanged(target.versionId);
    } catch (e) {
      if (mounted.current) setError((e as Error).message);
    }
  }

  return (
    <div className="assistant-panel">
      <ErrorNote error={error} onClose={() => setError(null)} />
      <div className="context-chips" aria-label="What the assistant will use">
        <Chip label={`Résumé: ${version.resume_name} · ${version.name}`} />
        {bullet && <Chip label={`Bullet: “${short(bullet.text, 48)}”`} />}
        {roleActive && <Chip label={`Role: ${roleTitle}`} onRemove={() => setUseRole(false)} />}
        {bullet &&
          attached.map((source) => (
            <Chip
              key={source.id}
              label={`Source: ${source.label}`}
              onRemove={() => setRemoved((prev) => new Set(prev).add(source.id))}
            />
          ))}
      </div>
      <Field label="Role to check against">
        <select
          value={useRole ? role : "none"}
          onChange={(e) => {
            const value = e.target.value;
            setUseRole(value !== "none");
            if (value !== "none") setRole(value);
          }}
        >
          <option value="none">No role</option>
          <option value="">This résumé's pasted posting</option>
          {roles.map((a) => (
            <option key={a.application_id} value={a.application_id}>
              {a.title}
              {a.posting ? "" : " (no posting yet)"}
            </option>
          ))}
        </select>
      </Field>

      {!bullet && (
        <p className="small muted">
          Select a bullet in the outline or the preview. The assistant changes only that bullet and saves each change as
          a new working revision you can compare and undo.
        </p>
      )}
      {bullet && (bullet.keep_wording || bullet.raw_typst) && (
        <p className="small muted">This bullet's wording is locked, so the assistant won't change it.</p>
      )}
      {bullet && !bullet.keep_wording && !bullet.raw_typst && (
        <>
          <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
            {ACTIONS.map(([action, label]) => (
              <Button
                key={action}
                size="small"
                disabled={Boolean(inflight) || (action === "role" && !roleActive)}
                onClick={() => void ask(action)}
              >
                {label}
              </Button>
            ))}
            {roleActive && role ? (
              <Link className="btn btn-secondary btn-small" to={sectionHref(role, "tailoring")}>
                Tailor this résumé
              </Link>
            ) : (
              <Button size="small" disabled title="Choose an application as the role to tailor the whole résumé for it.">
                Tailor this résumé
              </Button>
            )}
          </div>
          <Field label="Or ask for a change to this bullet">
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Use the latest test results to make this more specific."
            />
          </Field>
          <Button variant="primary" size="small" disabled={Boolean(inflight) || !text.trim()} onClick={() => void ask("ask")}>
            Ask
          </Button>
        </>
      )}
      {inflight && (
        <p className="small" role="status">
          Working on “{short(inflight.bullet.text)}”…
        </p>
      )}
      {outcome && (
        <div className="details assistant-outcome" role="status">
          <div className="small muted">For “{short(outcome.target.bullet.text)}”</div>
          {outcome.edit ? (
            <EditView edit={outcome.edit} message={outcome.message} onUndo={() => void undo(outcome.edit as BulletEdit, outcome.target)} />
          ) : (
            <p className="small">{outcome.message}</p>
          )}
          {outcome.suggestion && <p className="small muted">Saved as a variant: {outcome.suggestion}</p>}
          {outcome.unreadable.map((u) => (
            <p className="small muted" key={u.label}>
              <Badge tone="warning">Not read</Badge> {u.label}: {u.reason}
            </p>
          ))}
        </div>
      )}
      {latest && latest.edit.id !== outcome?.edit?.id && (
        <div className="details assistant-outcome">
          <div className="small muted">
            Latest assistant edit ({latest.edit.label}) for “{short(latest.target.bullet.text)}”
          </div>
          <EditView edit={latest.edit} message={latest.edit.comment} onUndo={() => void undo(latest.edit, latest.target)} />
        </div>
      )}
      {entry && <ProjectSources entry={entry} sources={sources} onChange={setSources} onError={setError} />}
    </div>
  );
}

function EditView({ edit, message, onUndo }: { edit: BulletEdit; message: string; onUndo: () => void }) {
  const [compare, setCompare] = useState(false);
  return (
    <>
      <p style={{ margin: "6px 0" }}>{formatted(edit.after_text)}</p>
      {edit.source ? (
        <p className="small">
          <Badge tone="ok">Source</Badge> {edit.source.title}
          {edit.source.quote && <span className="muted"> — “{edit.source.quote}”</span>}
        </p>
      ) : (
        <p className="small muted">No source passage was cited for this wording.</p>
      )}
      {message && <p className="small muted">{message}</p>}
      <div className="row">
        <Button size="small" onClick={() => setCompare(!compare)}>
          {compare ? "Hide comparison" : "Compare"}
        </Button>
        {edit.undone ? (
          <span className="small muted">Undone</span>
        ) : (
          <Button size="small" onClick={onUndo}>
            Undo
          </Button>
        )}
      </div>
      {compare && (
        <div className="compare small">
          <div>
            <strong>Before</strong>
            <p>{formatted(edit.before_text)}</p>
          </div>
          <div>
            <strong>After</strong>
            <p>{formatted(edit.after_text)}</p>
          </div>
        </div>
      )}
    </>
  );
}

function ProjectSources({
  entry,
  sources,
  onChange,
  onError,
}: {
  entry: Entry;
  sources: ProjectSource[] | null;
  onChange: (rows: ProjectSource[]) => void;
  onError: (message: string) => void;
}) {
  const [files, setFiles] = useState<{ path: string; name: string }[] | null>(null);
  const [path, setPath] = useState("");
  const [label, setLabel] = useState("");
  const [contribution, setContribution] = useState(entry.contribution ?? "");
  const [saved, setSaved] = useState(false);

  useEffect(() => setContribution(entry.contribution ?? ""), [entry.id, entry.contribution]);

  async function add() {
    try {
      onChange(await api.linkProjectSource(entry.id, path.trim(), label.trim()));
      setPath("");
      setLabel("");
    } catch (e) {
      onError((e as Error).message);
    }
  }

  return (
    <details className="project-sources" style={{ marginTop: 16 }}>
      <summary>
        Sources for {entry.title}
        {sources ? ` (${sources.length})` : ""}
      </summary>
      {sources?.length === 0 && <p className="small muted">No saved files or links attached yet.</p>}
      {sources?.map((source) => (
        <div className="row small" key={source.id} style={{ padding: "2px 0" }}>
          <span className="grow" style={{ overflowWrap: "anywhere" }}>
            <strong>{source.label}</strong> <span className="muted">{source.path}</span>{" "}
            {source.readable ? (
              <Badge tone="ok">{source.passages} passages</Badge>
            ) : (
              <span title={source.reason}>
                <Badge tone="warning">Not readable</Badge> <span className="muted">{source.reason}</span>
              </span>
            )}
          </span>
          <Button
            size="small"
            variant="ghost"
            onClick={() => api.unlinkProjectSource(entry.id, source.id).then(onChange, (e: Error) => onError(e.message))}
          >
            Remove link
          </Button>
        </div>
      ))}
      <p className="small muted">Removing a link keeps the file.</p>
      <div className="row">
        <input
          type="text"
          list="studio-source-files"
          placeholder="sources/… or https://…"
          value={path}
          onFocus={() => files === null && api.sourceFiles().then(setFiles, () => setFiles([]))}
          onChange={(e) => {
            setPath(e.target.value);
            const match = files?.find((f) => f.path === e.target.value);
            if (match && !label) setLabel(match.name.replace(/\.[^.]+$/, ""));
          }}
          aria-label="Saved file or link"
        />
        <datalist id="studio-source-files">
          {files?.map((f) => (
            <option key={f.path} value={f.path}>
              {f.name}
            </option>
          ))}
        </datalist>
        <input type="text" placeholder="Label, e.g. Test report" value={label} onChange={(e) => setLabel(e.target.value)} aria-label="Source label" />
        <Button size="small" disabled={!path.trim() || !label.trim()} onClick={() => void add()}>
          Link
        </Button>
      </div>
      <Field label="My own contribution" hint="What you did yourself, kept apart from the team's result.">
        <textarea
          value={contribution}
          onChange={(e) => {
            setContribution(e.target.value);
            setSaved(false);
          }}
        />
      </Field>
      <Button
        size="small"
        onClick={() =>
          api.setContribution(entry.id, contribution).then(
            () => setSaved(true),
            (e: Error) => onError(e.message),
          )
        }
      >
        Save contribution
      </Button>
      {saved && <span className="small muted"> Saved.</span>}
    </details>
  );
}
