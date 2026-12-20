// Public GitHub documentation as evidence for one project (W4G). Repository text is shown as data;
// a claim is used for tailoring only after the student approves or corrects it.
import { useEffect, useState } from "react";
import { request } from "../api";
import { Badge, Button, ErrorNote, Field } from "../kit";

const base = "/api/studio/projects";

interface FileRow { path: string; size: number | null; suggested: boolean; too_large: boolean }
interface Preview { repository: string; ref: string; commit: string; files: FileRow[]; truncated: boolean }
interface Observation { kind: string; result: string; section: string; permalink: string; caveats: string; sample_size: string; baseline: string; hardware: string }
interface Claim {
  id: string;
  status: string;
  text: string;
  path: string;
  observation: Observation;
  undo?: string;
  obsolete?: boolean;
  usable?: boolean; // false once the file changed or no longer says it: reject only, until read again
}
interface Snapshot { path: string; commit: string; retrieved_at: string }
interface Evidence {
  repository: string | null;
  snapshots: Snapshot[];
  claims: Record<string, Claim>;
  notes: Record<string, string>;
  refresh?: { status: string; detail?: string; at: string; changed?: string[]; deleted?: string[] };
}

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

export default function ProjectEvidence({ projectId }: { projectId: string }) {
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [repository, setRepository] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = () =>
    request<Evidence>("GET", `${base}/${projectId}/evidence`).then((value) => {
      setEvidence(value);
      setNotes(value.notes ?? {});
    }, (e: Error) => setError(e.message));
  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  async function act<T>(work: () => Promise<T>) {
    setBusy(true);
    setError(null);
    try {
      await work();
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function look() {
    setBusy(true);
    setError(null);
    try {
      const found = await request<Preview>("POST", `${base}/evidence/preview`, { repository });
      setPreview(found);
      setChosen(found.files.filter((row) => row.suggested).slice(0, 8).map((row) => row.path));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function readAgain() {
    const repo = evidence?.repository;
    const gone = new Set(evidence?.refresh?.deleted ?? []);
    const paths = (evidence?.refresh?.changed ?? []).filter((path) => !gone.has(path));
    if (!repo || paths.length === 0) return;
    await act(async () => {
      const found = await request<Preview>("POST", `${base}/evidence/preview`, { repository: repo });
      const present = new Set(found.files.filter((row) => !row.too_large).map((row) => row.path));
      const chosenPaths = paths.filter((path) => present.has(path));
      if (chosenPaths.length === 0) return;
      await request("POST", `${base}/${projectId}/evidence`, { repository: found.repository, commit: found.commit, paths: chosenPaths });
    });
  }

  const claims = Object.values(evidence?.claims ?? {});
  return (
    <div className="details project-evidence small" onClick={(e) => e.stopPropagation()}>
      <p className="muted">
        Public GitHub documentation only. Nothing about you is sent to GitHub, and a claim is used for tailoring only
        after you approve it. A repository can't show who did the work, so check each one.
      </p>
      {!evidence?.repository && (
        <>
          <Field label="Public repository" hint="owner/name or its github.com link">
            <input type="text" value={repository} onChange={(e) => setRepository(e.target.value)} />
          </Field>
          <Button size="small" disabled={busy || !repository.trim()} onClick={() => void look()}>
            Look at its documents
          </Button>
          {preview && (
            <fieldset>
              <legend>
                Choose up to 8 files from {preview.repository} at {preview.commit.slice(0, 7)}
              </legend>
              {preview.files.map((row) => (
                <label key={row.path} className="row">
                  <input
                    type="checkbox"
                    disabled={row.too_large || (!chosen.includes(row.path) && chosen.length >= 8)}
                    checked={chosen.includes(row.path)}
                    onChange={(e) => setChosen(e.target.checked ? [...chosen, row.path] : chosen.filter((p) => p !== row.path))}
                  />
                  {row.path}
                  {row.too_large && <span className="muted"> · too large</span>}
                </label>
              ))}
              <Button
                size="small"
                variant="primary"
                disabled={busy || chosen.length === 0}
                onClick={() => void act(() => request("POST", `${base}/${projectId}/evidence`, { repository: preview.repository, commit: preview.commit, paths: chosen }))}
              >
                Save these as evidence
              </Button>
            </fieldset>
          )}
        </>
      )}
      {evidence?.repository && (
        <>
          <p>
            {evidence.repository} · {evidence.snapshots.map((row) => `${row.path} (read ${row.retrieved_at.slice(0, 10)})`).join(", ")}
          </p>
          {evidence.refresh?.status === "failed" && <p role="status">The last refresh failed: {evidence.refresh.detail} The earlier copies are kept.</p>}
          {evidence.refresh?.status === "changed" && (
            <p role="status">
              Some documents changed. Claims marked “Source changed” aren't used, and can't be approved, until you read the
              changed files again.{" "}
              <Button size="small" disabled={busy} onClick={() => void readAgain()}>
                Read the changed files again
              </Button>
            </p>
          )}
          <ul className="plain">
            {claims.map((claim) => (
              <li key={claim.id} className="row">
                <span className="grow">
                  <Badge tone="neutral">{claim.observation.kind}</Badge> {claim.text}{" "}
                  <span className="muted">
                    · {claim.obsolete ? "No longer in the document" : STATUS[claim.status] ?? claim.status}
                    {claim.observation.caveats !== "unknown" && ` · caveat: ${claim.observation.caveats}`} ·{" "}
                    <a href={claim.observation.permalink} target="_blank" rel="noreferrer noopener">source</a>
                  </span>
                  {editing?.id === claim.id && (
                    <span className="row">
                      <input type="text" aria-label="Corrected claim" value={editing.text} onChange={(e) => setEditing({ id: claim.id, text: e.target.value })} />
                      <Button size="small" onClick={() => void act(() => request("POST", `${base}/${projectId}/evidence/claims/${claim.id}`, { decision: "corrected", text: editing.text })).then(() => setEditing(null))}>
                        Save
                      </Button>
                    </span>
                  )}
                </span>
                {claim.usable !== false && claim.status !== "approved" && claim.status !== "needs-reconcile" && (
                  <Button size="small" disabled={busy} onClick={() => void act(() => request("POST", `${base}/${projectId}/evidence/claims/${claim.id}`, { decision: "approved" }))}>
                    Approve
                  </Button>
                )}
                {claim.usable !== false && (
                  <Button size="small" variant="ghost" onClick={() => setEditing({ id: claim.id, text: claim.text })}>Correct</Button>
                )}
                {claim.status !== "rejected" && (
                  <Button size="small" variant="ghost" disabled={busy} onClick={() => void act(() => request("POST", `${base}/${projectId}/evidence/claims/${claim.id}`, { decision: "rejected" }))}>
                    Reject
                  </Button>
                )}
                {claim.undo && (
                  <Button size="small" variant="ghost" disabled={busy} onClick={() => void act(() => request("POST", `${base}/${projectId}/evidence/undo`, { token: claim.undo }))}>
                    Undo
                  </Button>
                )}
              </li>
            ))}
          </ul>
          <details>
            <summary>Private notes on your part in it</summary>
            {NOTES.map(([key, label]) => (
              <Field key={key} label={label}>
                <textarea value={notes[key] ?? ""} onChange={(e) => setNotes({ ...notes, [key]: e.target.value })} />
              </Field>
            ))}
            <Button size="small" disabled={busy} onClick={() => void act(() => request("POST", `${base}/${projectId}/evidence/notes`, { notes }))}>
              Save notes
            </Button>
          </details>
          <div className="row">
            <Button size="small" disabled={busy} onClick={() => void act(() => request("POST", `${base}/${projectId}/evidence/refresh`, {}))}>
              Check for changes
            </Button>
            <Button
              size="small"
              variant="danger"
              disabled={busy}
              onClick={() => {
                if (window.confirm("Remove this repository's claims and your notes from this project?"))
                  void act(() => request("POST", `${base}/${projectId}/evidence/disconnect`, {}));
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
