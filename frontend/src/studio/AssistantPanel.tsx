// The Assistant tab. First a conversation, like any chatbot: each turn's edits apply to the working
// version at once, the preview updates, and the turn's change log has Undo for that turn or the
// whole conversation. Then the tools for one selected bullet: what they will use (removable
// labels), the actions, and each edit's source, Compare and Undo. A request keeps the bullet it was
// made for: selecting another bullet or role while it runs never retargets it. The Edit tab stays
// the item-by-item manual surface.
import { sectionHref } from "../inlineLinks";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import {
  api,
  type Application,
  type Bullet,
  type BulletAction,
  type BulletEdit,
  type ChatChange,
  type ChatConversation,
  type Entry,
  type ProjectSource,
  type Version,
} from "../api";
import { Badge, Button, ErrorNote, Field } from "../kit";
import { formatted } from "../markup";
import ChangeView, { Diff, wordDiff } from "../pages/ChangeView";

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
      <Conversation
        version={version}
        role={{ application_id: roleActive && role ? role : null, use_role: roleActive }}
        onChanged={onChanged}
      />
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

      <h3 style={{ marginTop: 16 }}>Selected bullet</h3>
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

const STATUS: Record<ChatChange["status"], [string, "ok" | "warning" | "neutral"]> = {
  applied: ["Applied", "ok"],
  undone: ["Undone", "neutral"],
  changed: ["Edited since", "neutral"],
  not_applied: ["Not applied", "warning"],
};

/** One logged change of a turn: the new wording first, then what changed and why, then the original. */
function ChatChangeRow({ change }: { change: ChatChange }) {
  const [label, tone] = STATUS[change.status] ?? ["", "neutral"];
  const why = [change.why, change.reason].filter(Boolean);
  if (change.op === "rewrite" && typeof change.after === "string" && typeof change.before === "string") {
    return (
      <ChangeView
        proposed={change.status === "applied" ? formatted(change.after) : <span className="muted">{formatted(change.after)}</span>}
        proposedLabel={change.status === "applied" ? "New wording" : `${label}: new wording`}
        changes={<Diff parts={wordDiff(change.before, change.after)} />}
        why={
          <>
            <Badge tone={tone}>{label}</Badge> <span className="small muted">{change.label}</span>
            {why.map((line) => (
              <p className="small" key={line}>
                {line}
              </p>
            ))}
          </>
        }
        original={formatted(change.before)}
      />
    );
  }
  const verb =
    change.op === "hide"
      ? "Hide"
      : change.op === "show"
        ? "Show"
        : change.op === "rewrite"
          ? "Reword"
          : change.op === "add"
            ? "Add"
            : "Change";
  const added =
    change.op !== "add"
      ? ""
      : typeof change.after === "number"
        ? ` with ${change.after} ${change.after === 1 ? "bullet" : "bullets"} from your library`
        : " from your library";
  return (
    <p className="small">
      <Badge tone={tone}>{label}</Badge> {verb} {change.label}
      {added}
      {why.length > 0 && <span className="muted"> · {why.join(" ")}</span>}
    </p>
  );
}

/**
 * The conversation. A message is sent with the role chosen below; the server applies the turn's
 * edits that pass the wording checks and logs the rest as not applied. A pinned or submitted
 * version is copied first, and the Studio then opens that working version on this tab.
 */
function Conversation({
  version,
  role,
  onChanged,
}: {
  version: Version;
  role: { application_id: string | null; use_role: boolean };
  onChanged: (versionId: string) => void;
}) {
  const navigate = useNavigate();
  const [chat, setChat] = useState<ChatConversation | null>(null);
  const [text, setText] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    setChat(null);
    api.chat(version.id).then(
      (next) => mounted.current && setChat(next),
      (e: Error) => mounted.current && setError(`Could not load the conversation. ${e.message}`),
    );
    return () => {
      mounted.current = false;
    };
  }, [version.id]);

  async function send() {
    const message = text.trim();
    if (!message || pending || undoing) return;
    const versionId = version.id;
    setPending(message);
    setText("");
    setError(null);
    setNote(null);
    try {
      const result = await api.chatTurn(versionId, { message, ...role });
      if (!mounted.current) return;
      if (result.version_id !== versionId) {
        // The changes went to a new working version: open it here, on this tab.
        navigate(`/resumes/${result.version_id}`, { state: { tab: "ai" } });
        return;
      }
      setChat(result.conversation);
      onChanged(versionId);
    } catch (e) {
      if (!mounted.current) return;
      setText(message);
      setError((e as Error).message);
    } finally {
      if (mounted.current) setPending(null);
    }
  }

  async function undo(turn: string | null) {
    setUndoing(true);
    setError(null);
    setNote(null);
    try {
      const result = await api.chatUndo(version.id, turn);
      if (!mounted.current) return;
      setChat(result.conversation);
      const parts = [`Undid ${result.undone.length} change(s).`];
      if (result.skipped.length) parts.push(`${result.skipped.length} kept because you edited them since.`);
      setNote(parts.join(" "));
      onChanged(version.id);
    } catch (e) {
      if (mounted.current) setError((e as Error).message);
    } finally {
      if (mounted.current) setUndoing(false);
    }
  }

  return (
    <section className="assistant-chat" aria-label="Conversation">
      <ErrorNote error={error} onClose={() => setError(null)} />
      {chat?.protected && (
        <p className="small muted" role="note">
          {chat.protected === "pinned"
            ? "This version is pinned as a starting point, so it stays as it is."
            : "This version holds what an application sent, so it stays as it is."}{" "}
          The assistant's first change goes to a new working version.
        </p>
      )}
      {chat && chat.turns.length === 0 && !pending && (
        <p className="small muted">
          Ask for a change to the whole résumé, such as “shorten the project bullets”, “tailor this to the posting” or
          “make room for another project”. Changes apply at once; each turn can be undone.
        </p>
      )}
      <ol className="chat-log">
        {chat?.turns.map((turn) => (
          <li key={turn.id} className="chat-turn">
            <p className="chat-student">
              <strong>You</strong> {turn.request}
            </p>
            <p className="chat-assistant">
              <strong>Assistant</strong> {turn.reply}
            </p>
            {turn.notes.map((line) => (
              <p className="small" role="note" key={line}>
                {line}
              </p>
            ))}
            {turn.changes.length > 0 && (
              <ol className="change-list" aria-label="Changes in this turn">
                {turn.changes.map((change) => (
                  <li key={change.id}>
                    <ChatChangeRow change={change} />
                  </li>
                ))}
              </ol>
            )}
            {turn.can_undo && (
              <Button size="small" disabled={undoing || Boolean(pending)} onClick={() => void undo(turn.id)}>
                Undo this turn
              </Button>
            )}
          </li>
        ))}
        {pending && (
          <li className="chat-turn">
            <p className="chat-student">
              <strong>You</strong> {pending}
            </p>
            <p className="small" role="status">
              Working on the résumé…
            </p>
          </li>
        )}
      </ol>
      {note && (
        <p className="small" role="status">
          {note}
        </p>
      )}
      {chat?.can_undo && (
        <Button size="small" disabled={undoing || Boolean(pending)} onClick={() => void undo(null)}>
          {undoing ? "Undoing…" : "Undo all"}
        </Button>
      )}
      <Field label="Message the assistant">
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
          placeholder="Shorten the Audio Transcriber bullets."
        />
      </Field>
      <Button variant="primary" size="small" disabled={Boolean(pending) || undoing || !text.trim()} onClick={() => void send()}>
        Send
      </Button>
    </section>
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
