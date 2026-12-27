// Public GitHub documentation as evidence for one project (W4G). Repository text is shown as data;
// a claim is used for tailoring only after the student approves or corrects it.
import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import { Badge, Button, ErrorNote, Field } from "../kit";
import { day } from "../opportunities/parts";

const base = "/api/studio/projects";
const MAX_FILES = 8;

interface FileRow { path: string; size: number | null; suggested: boolean; too_large: boolean }
interface Preview { repository: string; ref: string; commit: string; files: FileRow[]; truncated: boolean }
interface Observation {
  kind: string;
  text?: string;
  result: string;
  section: string;
  line?: number;
  permalink: string;
  caveats: string;
  sample_size: string;
  baseline: string;
  hardware: string;
  context?: string[];
}
interface Claim {
  id: string;
  status: string;
  text: string;
  path: string;
  observation: Observation;
  undo?: string;
  obsolete?: boolean;
  usable?: boolean; // false once the file changed or no longer says it: reject only, until read again
  changed_from?: Record<string, [string, string]>;
  replaces?: string;
  replaced_by?: string;
}
interface Snapshot { path: string; commit: string; retrieved_at: string }
interface Retired { path: string; commit: string; retrieved_at: string; acknowledged_at: string }
interface Changes {
  status: string;
  detail?: string;
  at?: string | null;
  changed: string[];
  deleted: string[];
}
interface Evidence {
  repository: string | null;
  snapshots: Snapshot[];
  retired?: Retired[];
  claims: Record<string, Claim>;
  notes: Record<string, string>;
  refresh?: Changes | null;
}
type Notes = Record<string, string>;

const NOTES: [string, string][] = [
  ["decisions", "Decisions you made"],
  ["implementation", "What you built yourself"],
  ["collaboration", "Who else worked on it"],
  ["ai_assistance", "Where AI helped"],
  ["interview", "How you'd explain it"],
  ["do_not_claim", "What you must not claim"],
];
const STATUS: Record<string, string> = {
  proposed: "Needs your review",
  approved: "Approved",
  corrected: "Corrected",
  rejected: "Rejected",
  "needs-reconcile": "Source changed",
};
const FIELD_NAMES: Record<string, string> = {
  text: "wording",
  result: "result",
  units: "units",
  baseline: "baseline",
  caveats: "caveats",
  sample_size: "sample size",
  hardware: "hardware",
  method: "method",
  kind: "kind",
  scope: "section",
};

// Unsaved ownership notes, kept per project while the app is open, so that switching projects or
// any other action never loses them and a draft never shows under another project.
const drafts = new Map<string, Notes>();
const same = (a: Notes, b: Notes) => NOTES.every(([key]) => (a[key] ?? "") === (b[key] ?? ""));
const experiment = (claim: Claim) =>
  claim.observation.section && claim.observation.section !== "unknown" ? claim.observation.section : "Unspecified";
const blob = (repository: string, commit: string, path: string) =>
  `https://github.com/${repository}/blob/${commit}/${path.split("/").map(encodeURIComponent).join("/")}`;

export function hasUnsavedNotes(): boolean {
  return drafts.size > 0;
}

export default function ProjectEvidence({ projectId }: { projectId: string }) {
  const current = useRef(projectId);
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [repository, setRepository] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [saved, setSaved] = useState<Notes>({});
  const [notes, setNotes] = useState<Notes>(drafts.get(projectId) ?? {});
  const [filter, setFilter] = useState({ file: "", experiment: "", status: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function load() {
    const id = projectId;
    const value = await request<Evidence>("GET", `${base}/${id}/evidence`);
    if (current.current !== id) return; // a slower answer for a project no longer shown
    setEvidence(value);
    setSaved(value.notes ?? {});
    if (!drafts.has(id)) setNotes(value.notes ?? {});
  }
  useEffect(() => {
    current.current = projectId;
    setEvidence(null);
    setEditing(null);
    setPreview(null);
    setNotice(null);
    setError(null);
    setNotes(drafts.get(projectId) ?? {});
    load().catch((e: Error) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (drafts.size > 0) event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  /** Run one change. False if it failed; a failed reload after a saved change still counts as saved. */
  async function run(work: () => Promise<unknown>): Promise<boolean> {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
      return false;
    }
    try {
      await load();
    } catch (e) {
      setError(`Saved, but the panel couldn't show the latest (${(e as Error).message}). Close and reopen it.`);
    } finally {
      setBusy(false);
    }
    return true;
  }

  function editNote(key: string, value: string) {
    setNotes((before) => {
      const next = { ...before, [key]: value };
      if (same(next, saved)) drafts.delete(projectId);
      else drafts.set(projectId, next);
      return next;
    });
  }

  async function saveNotes() {
    const id = projectId;
    const sent = { ...notes };
    const ok = await run(() => request("POST", `${base}/${id}/evidence/notes`, { notes: sent }));
    // Clear the unsaved mark only if nothing was typed while the save was on its way.
    if (ok && same(drafts.get(id) ?? sent, sent)) drafts.delete(id);
    if (ok && current.current === id && !drafts.has(id)) setNotes(sent);
  }

  function discardNotes() {
    if (!window.confirm("Discard the notes you haven't saved?")) return;
    drafts.delete(projectId);
    setNotes(saved);
  }

  async function look(repo: string) {
    setBusy(true);
    setError(null);
    try {
      const found = await request<Preview>("POST", `${base}/evidence/preview`, { repository: repo });
      const kept = new Set(evidence?.snapshots.map((row) => row.path) ?? []);
      const room = MAX_FILES - kept.size;
      setPreview({ ...found, files: found.files.filter((row) => !kept.has(row.path)) });
      setChosen(evidence?.repository ? [] : found.files.filter((row) => row.suggested).slice(0, room).map((row) => row.path));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function capture() {
    if (!preview) return;
    const body = { repository: preview.repository, commit: preview.commit, paths: chosen };
    if (await run(() => request("POST", `${base}/${projectId}/evidence`, body))) {
      setPreview(null);
      setChosen([]);
    }
  }

  async function readAgain() {
    const repo = evidence?.repository;
    const gone = new Set(evidence?.refresh?.deleted ?? []);
    const paths = (evidence?.refresh?.changed ?? []).filter((path) => !gone.has(path));
    if (!repo || paths.length === 0) return;
    let missing: string[] = [];
    const ok = await run(async () => {
      const found = await request<Preview>("POST", `${base}/evidence/preview`, { repository: repo });
      const present = new Set(found.files.filter((row) => !row.too_large).map((row) => row.path));
      const available = paths.filter((path) => present.has(path));
      missing = paths.filter((path) => !present.has(path));
      if (available.length > 0)
        await request("POST", `${base}/${projectId}/evidence`, { repository: found.repository, commit: found.commit, paths: available });
    });
    if (ok && missing.length > 0)
      setNotice(`${missing.join(", ")} can't be read now. Check for changes again to see whether it was removed.`);
  }

  const claims = Object.values(evidence?.claims ?? {});
  const shown = claims.filter(
    (claim) =>
      (!filter.file || claim.path === filter.file) &&
      (!filter.experiment || experiment(claim) === filter.experiment) &&
      (!filter.status || claim.status === filter.status),
  );
  const files = [...new Set(claims.map((claim) => claim.path))].sort();
  const experiments = [...new Set(claims.map(experiment))].sort();
  const deleted = evidence?.refresh?.deleted ?? [];
  const changed = (evidence?.refresh?.changed ?? []).filter((path) => !deleted.includes(path));
  const dirty = drafts.has(projectId) && !same(notes, saved);
  const room = MAX_FILES - (evidence?.snapshots.length ?? 0);
  const pinned = (path: string) => evidence?.snapshots.find((row) => row.path === path);
  const decide = (claim: Claim, body: Record<string, string>) =>
    run(() => request("POST", `${base}/${projectId}/evidence/claims/${claim.id}`, body));

  function saveCorrection(claim: Claim) {
    if (!editing) return;
    const draft = editing;
    void decide(claim, { decision: "corrected", text: draft.text }).then((ok) => {
      // Only a confirmed save closes the editor; a failure keeps the exact draft for a retry.
      if (ok) setEditing((open) => (open?.id === draft.id ? null : open));
    });
  }

  const chooser = preview && (
    <fieldset>
      <legend>
        Choose up to {Math.max(room, 0)} files from {preview.repository} at {preview.commit.slice(0, 7)}
      </legend>
      {preview.files.length === 0 && <p className="muted">No other Markdown files in this repository.</p>}
      {preview.files.map((row) => (
        <label key={row.path} className="row">
          <input
            type="checkbox"
            disabled={row.too_large || (!chosen.includes(row.path) && chosen.length >= room)}
            checked={chosen.includes(row.path)}
            onChange={(e) => setChosen(e.target.checked ? [...chosen, row.path] : chosen.filter((p) => p !== row.path))}
          />
          {row.path}
          {row.too_large && <span className="muted"> · too large</span>}
        </label>
      ))}
      <Button size="small" variant="primary" disabled={busy || chosen.length === 0} onClick={() => void capture()}>
        Save these as evidence
      </Button>{" "}
      {evidence?.repository && (
        <Button size="small" variant="ghost" onClick={() => setPreview(null)}>
          Cancel
        </Button>
      )}
    </fieldset>
  );

  return (
    <div className="details project-evidence small" onClick={(e) => e.stopPropagation()}>
      <p className="muted">
        Public GitHub documentation only. Nothing about you is sent to GitHub, and a claim is used for tailoring only
        after you approve it. A repository can't show who did the work, so check each one.
      </p>
      {evidence && !evidence.repository && (
        <>
          <Field label="Public repository" hint="owner/name or its github.com link">
            <input type="text" value={repository} onChange={(e) => setRepository(e.target.value)} />
          </Field>
          <Button size="small" disabled={busy || !repository.trim()} onClick={() => void look(repository)}>
            Look at its documents
          </Button>
          {chooser}
        </>
      )}
      {evidence?.repository && (
        <>
          <p>
            {evidence.repository} ·{" "}
            {evidence.snapshots.map((row) => `${row.path} (read ${day(row.retrieved_at)})`).join(", ") || "no documents"}
          </p>
          {evidence.refresh?.status === "failed" && (
            <p role="status">The last check failed: {evidence.refresh.detail} The earlier copies are kept.</p>
          )}
          {changed.length > 0 && (
            <div role="status">
              <p>
                Changed on GitHub: {changed.join(", ")}. Claims from {changed.length === 1 ? "it" : "them"} aren't used, and
                can't be approved, until you read {changed.length === 1 ? "it" : "them"} again.
              </p>
              <Button size="small" disabled={busy} onClick={() => void readAgain()}>
                Read the changed files again
              </Button>
            </div>
          )}
          {deleted.map((path) => {
            const kept = pinned(path);
            return (
              <div role="status" key={path}>
                <p>
                  {path} was removed from the repository. Its claims aren't used, because nothing on GitHub backs them now.
                  {kept && (
                    <>
                      {" "}
                      The copy you read on {day(kept.retrieved_at)} is kept:{" "}
                      <a href={blob(evidence.repository ?? "", kept.commit, path)} target="_blank" rel="noreferrer noopener">
                        view it at {kept.commit.slice(0, 7)}
                      </a>
                      .
                    </>
                  )}
                </p>
                <Button size="small" disabled={busy} onClick={() => void look(evidence.repository ?? "")}>
                  Choose a replacement
                </Button>{" "}
                <Button
                  size="small"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => void run(() => request("POST", `${base}/${projectId}/evidence/removed`, { path }))}
                >
                  Accept that it's gone
                </Button>
              </div>
            );
          })}
          {notice && <p role="status">{notice}</p>}
          {(evidence.retired ?? []).length > 0 && (
            <p className="muted">
              Removed earlier, kept for the record:{" "}
              {(evidence.retired ?? []).map((row, index) => (
                <span key={row.path}>
                  {index > 0 && ", "}
                  <a href={blob(evidence.repository ?? "", row.commit, row.path)} target="_blank" rel="noreferrer noopener">
                    {row.path}
                  </a>
                </span>
              ))}
            </p>
          )}
          {claims.length > 0 && (
            <div className="row">
              <Field label="File">
                <select value={filter.file} onChange={(e) => setFilter({ ...filter, file: e.target.value })}>
                  <option value="">All files</option>
                  {files.map((path) => (
                    <option key={path} value={path}>{path}</option>
                  ))}
                </select>
              </Field>
              <Field label="Experiment">
                <select value={filter.experiment} onChange={(e) => setFilter({ ...filter, experiment: e.target.value })}>
                  <option value="">All experiments</option>
                  {experiments.map((name) => (
                    <option key={name} value={name}>{name}</option>
                  ))}
                </select>
              </Field>
              <Field label="Review status">
                <select value={filter.status} onChange={(e) => setFilter({ ...filter, status: e.target.value })}>
                  <option value="">Any status</option>
                  {Object.entries(STATUS).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </Field>
            </div>
          )}
          <ul className="plain">
            {shown.map((claim) => (
              <li key={claim.id} className="row">
                <span className="grow">
                  <Badge tone="neutral">{claim.observation.kind}</Badge> {claim.text}{" "}
                  <span className="muted">
                    · {claim.obsolete ? "No longer in the document" : STATUS[claim.status] ?? claim.status}
                    {claim.replaced_by && " · a newer statement replaces it"}
                    {claim.observation.caveats !== "unknown" && ` · caveat: ${claim.observation.caveats}`} · {experiment(claim)} ·{" "}
                    <a href={claim.observation.permalink} target="_blank" rel="noreferrer noopener">
                      {claim.path}
                      {claim.observation.line ? ` line ${claim.observation.line}` : ""} at the pinned commit
                    </a>
                  </span>
                  {claim.observation.text && claim.observation.text !== claim.text && (
                    <span className="muted block">The document says: {claim.observation.text}</span>
                  )}
                  {claim.changed_from && Object.keys(claim.changed_from).length > 0 && (
                    <span className="block" role="note">
                      Changed since the earlier version:{" "}
                      {Object.entries(claim.changed_from)
                        .filter(([key]) => key !== "text")
                        .map(([key, [before, after]]) => `${FIELD_NAMES[key] ?? key} ${before} → ${after}`)
                        .join("; ") || "the wording"}
                    </span>
                  )}
                  {claim.observation.context && claim.observation.context.length > 0 && (
                    <details>
                      <summary>Source lines</summary>
                      <pre className="prewrap">{claim.observation.context.join("\n")}</pre>
                    </details>
                  )}
                  {editing?.id === claim.id && (
                    <span className="row">
                      <input
                        type="text"
                        aria-label="Corrected claim"
                        value={editing.text}
                        onChange={(e) => setEditing({ id: claim.id, text: e.target.value })}
                      />
                      <Button size="small" disabled={busy} onClick={() => saveCorrection(claim)}>
                        Save
                      </Button>
                      <Button size="small" variant="ghost" onClick={() => setEditing(null)}>
                        Cancel
                      </Button>
                    </span>
                  )}
                </span>
                {claim.usable !== false && claim.status !== "approved" && claim.status !== "needs-reconcile" && (
                  <Button size="small" disabled={busy} onClick={() => void decide(claim, { decision: "approved" })}>
                    Approve
                  </Button>
                )}
                {claim.usable !== false && editing?.id !== claim.id && (
                  <Button size="small" variant="ghost" onClick={() => setEditing({ id: claim.id, text: claim.text })}>
                    Correct
                  </Button>
                )}
                {claim.status !== "rejected" && (
                  <Button size="small" variant="ghost" disabled={busy} onClick={() => void decide(claim, { decision: "rejected" })}>
                    Reject
                  </Button>
                )}
                {claim.undo && (
                  <Button
                    size="small"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => void run(() => request("POST", `${base}/${projectId}/evidence/undo`, { token: claim.undo }))}
                  >
                    Undo
                  </Button>
                )}
              </li>
            ))}
          </ul>
          <details>
            <summary>Private notes on your part in it{dirty ? " (not saved yet)" : ""}</summary>
            {NOTES.map(([key, label]) => (
              <Field key={key} label={label}>
                <textarea value={notes[key] ?? ""} onChange={(e) => editNote(key, e.target.value)} />
              </Field>
            ))}
            <Button size="small" disabled={busy || !dirty} onClick={() => void saveNotes()}>
              Save notes
            </Button>{" "}
            {dirty && (
              <Button size="small" variant="ghost" disabled={busy} onClick={discardNotes}>
                Discard changes
              </Button>
            )}
          </details>
          {preview && chooser}
          <div className="row">
            <Button size="small" disabled={busy} onClick={() => void run(() => request("POST", `${base}/${projectId}/evidence/refresh`, {}))}>
              Check for changes
            </Button>
            <Button size="small" disabled={busy || room <= 0} onClick={() => void look(evidence.repository ?? "")}>
              Add documents
            </Button>
            <Button
              size="small"
              variant="danger"
              disabled={busy}
              onClick={() => {
                const question = dirty
                  ? "Remove this repository's claims and your notes from this project? Your unsaved notes will be lost too."
                  : "Remove this repository's claims and your notes from this project?";
                if (!window.confirm(question)) return;
                void run(() => request("POST", `${base}/${projectId}/evidence/disconnect`, {})).then((ok) => {
                  if (!ok) return;
                  drafts.delete(projectId);
                  setNotes({});
                });
              }}
            >
              Disconnect
            </Button>
          </div>
        </>
      )}
      <ErrorNote error={error} onClose={() => setError(null)} />
    </div>
  );
}
