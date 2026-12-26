import { useState } from "react";
import { Link } from "react-router";
import { request } from "../api";
import { Badge, Button, ErrorNote } from "../kit";
import ChangeView, { Diff, wordDiff } from "./ChangeView";

export interface AppliedChange {
  id: string;
  bullet_id: string;
  before: string;
  after: string | null;
  status: "applied" | "undone" | "locked";
  flags: string[];
}

interface UndoResult {
  undone: string[];
  skipped: string[];
  pdf: { status: "rebuilt" | "not_attached" | "stale"; message?: string } | null;
}

/**
 * What automatic tailoring applied to the working résumé: View changes, and Undo for one change
 * or the whole run. Undo never reverts wording edited after the run.
 */
export default function AppliedChanges({ endpoint, version, changes, onChanged }: {
  endpoint: string;
  version: string;
  changes: AppliedChange[];
  onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const applied = changes.filter((change) => change.status === "applied");
  const flagged = applied.filter((change) => change.flags.length);

  async function undo(ids: string[]) {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const result = await request<UndoResult>("POST", endpoint + "/undo", { changes: ids });
      const parts = [`Undid ${result.undone.length} ${result.undone.length === 1 ? "change" : "changes"}.`];
      if (result.skipped.length) parts.push(`${result.skipped.length} kept because you edited them since.`);
      if (result.pdf?.status === "rebuilt") parts.push("The attached PDF was rebuilt.");
      setNote(parts.join(" "));
      if (result.pdf?.status === "stale") setError(result.pdf.message ?? "Rebuild the attached PDF before confirming.");
      onChanged();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The changes could not be undone.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Applied changes" className="applied-changes">
      <p>
        <Link to={"/resumes/" + version}>Open working résumé</Link>
        {" · "}
        {applied.length ? `${applied.length} ${applied.length === 1 ? "change" : "changes"} made` : "No changes are applied now"}
        {flagged.length > 0 && <> {" "}<Badge tone="warning">{flagged.length} to check</Badge></>}
      </p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {note && <p role="status">{note}</p>}
      <div className="row">
        <Button onClick={() => setOpen(!open)} aria-expanded={open}>{open ? "Hide changes" : "View changes"}</Button>
        {applied.length > 0 && (
          <Button disabled={busy} onClick={() => void undo([])}>{busy ? "Undoing…" : "Undo all"}</Button>
        )}
      </div>
      {open && (
        <ol className="change-list">
          {changes.map((change) => (
            <li key={change.id}>
              {change.status === "locked" ? (
                <p className="muted">Locked wording kept: {change.before}</p>
              ) : (
                <ChangeView
                  proposed={change.status === "undone" ? <span className="muted">{change.after}</span> : change.after}
                  proposedLabel={change.status === "undone" ? "Undone wording" : "New wording"}
                  changes={<Diff parts={wordDiff(change.before, change.after ?? "")} />}
                  why={change.flags.length > 0 && change.flags.map((flag) => (
                    <p key={flag} role="note"><Badge tone="warning">Check</Badge> {flag}</p>
                  ))}
                  original={change.before}
                >
                  {change.status === "applied"
                    ? <Button size="small" disabled={busy} onClick={() => void undo([change.id])}>Undo</Button>
                    : <p className="muted small">Undone</p>}
                </ChangeView>
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
