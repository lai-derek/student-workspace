import { useEffect, useId, useRef, useState } from "react";
import { api, type PracticeNote, type PracticeNoteChange, type PracticeNoteKind, type PracticeNotes as Notes } from "../api";
import { Button, Field } from "../kit";

type Draft = { target?: string; text?: string };
type Editor = { id?: string; revision?: number; target: string; kind: PracticeNoteKind; text: string; resolved: boolean };

const kinds: Record<PracticeNoteKind, string> = {
  original: "What I did or decided at the time",
  later: "What I learned later",
  gap: "Gap to revisit",
};

export function PracticeNotes({ applicationId, submissionId, draft, onDone }: {
  applicationId: string;
  submissionId: string;
  draft?: Draft;
  onDone?: () => void;
}) {
  const heading = useId();
  const hint = useId();
  const title = useRef<HTMLHeadingElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const changeRequest = useRef<AbortController | null>(null);
  const [data, setData] = useState<Notes | null>(null);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [deleting, setDeleting] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    title.current?.focus();
    return () => changeRequest.current?.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    api.practiceNotes(applicationId, submissionId, controller.signal).then((response) => {
      if (!controller.signal.aborted) setData(response);
    }, (reason: Error) => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, [applicationId, submissionId, refresh]);

  const targets = data?.targets ?? [];
  const editorTarget = editor?.target ?? draft?.target ?? targets[0]?.id ?? "";
  const editorSource = targets.find(({ id }) => id === editorTarget);
  const showDraft = Boolean(draft && !saved && editorSource);
  const text = editor?.text ?? draft?.text ?? "";
  const kind = editor?.kind ?? "gap";
  const resolved = editor?.resolved ?? false;
  const showForm = showDraft || editor !== null;

  useEffect(() => {
    if (showForm) input.current?.focus();
  }, [showForm]);

  function updateEditor(update: Partial<Editor>) {
    setEditor({ target: editorTarget, text, kind, resolved, ...editor, ...update });
  }

  function edit(note: PracticeNote) {
    setSaved("");
    setError("");
    setDeleting("");
    setEditor({ ...note, target: note.target ?? "" });
  }

  async function change(body: PracticeNoteChange, feedback: string) {
    if (changeRequest.current) return;
    const controller = new AbortController();
    changeRequest.current = controller;
    setBusy(true);
    setSaved("");
    setError("");
    try {
      await api.changePracticeNote(applicationId, submissionId, body, controller.signal);
      if (controller.signal.aborted) return;
      setEditor(null);
      setDeleting("");
      setSaved(feedback);
      if (!draft) {
        setData(null);
        setRefresh((value) => value + 1);
      }
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Couldn't save the note.");
    } finally {
      changeRequest.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <section aria-labelledby={heading} className="practice-notes">
      <h3 id={heading} ref={title} tabIndex={-1}>{draft ? "Add a private note" : "Private practice notes"}</h3>
      <p className="small muted">Practice notes stay in this workspace. Unchanged Studio entries and bullets can show the same notes in other recorded submissions.</p>
      {saved && <p role="status">{saved}</p>}
      {error && (
        <div className="toolbar">
          <p className="error-note" role="alert">{error}</p>
          {!draft || !data ? <Button onClick={() => {
            setEditor(null);
            setDeleting("");
            setData(null);
            setRefresh((value) => value + 1);
          }}>Reload notes</Button> : null}
        </div>
      )}
      {!data && !error && <p role="status">Loading private notes…</p>}
      {data && !targets.length && (
        <p className="warning-text">This résumé archive is unavailable. You can still review, edit or delete its saved notes.</p>
      )}
      {draft?.target && targets.length > 0 && !editorSource && (
        <p className="warning-text">This excerpt is unavailable. Reopen practice to refresh the source.</p>
      )}
      {showForm && (
        <form onSubmit={(event) => {
          event.preventDefault();
          if (!text.trim()) return;
          const content = { text, kind, resolved: kind === "gap" && resolved };
          if (editor?.id && editor.revision !== undefined) {
            void change({ action: "edit", id: editor.id, revision: editor.revision, ...content }, "Note updated.");
          } else if (editorSource) {
            void change({ action: "create", target: editorTarget, consent: true, ...content }, "Saved privately.");
          }
        }}>
          {showDraft && !draft?.target && (
            <Field label="Résumé source">
              <select disabled={busy} value={editorTarget} onChange={(event) => updateEditor({ target: event.target.value })}>
                {targets.map(({ id, label }) => <option key={id} value={id}>{label}</option>)}
              </select>
            </Field>
          )}
          {(draft?.target || editor?.id) && <p className="small muted">{editorSource?.label ?? "Saved source unavailable"}</p>}
          <Field label="Note type">
            <select disabled={busy} value={kind} onChange={(event) => updateEditor({ kind: event.target.value as PracticeNoteKind })}>
              {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </Field>
          <p className="small muted" id={hint}>Keep it focused on the work. Leave out sensitive personal details and credentials.</p>
          <Field label="Note">
            <textarea ref={input} aria-describedby={hint} disabled={busy} value={text} rows={3} maxLength={500} autoComplete="off"
              onChange={(event) => updateEditor({ text: event.target.value })} />
          </Field>
          <div className="toolbar">
            <Button variant="primary" type="submit" disabled={busy || !text.trim()}>{draft ? "Save private note" : "Save changes"}</Button>
            <Button disabled={busy} onClick={draft ? onDone : () => { setEditor(null); setError(""); }}>Cancel</Button>
          </div>
        </form>
      )}
      {draft && !showForm && <Button onClick={onDone}>{saved ? "Done" : "Back"}</Button>}
      {!draft && data?.notes.length === 0 && <p className="muted">No saved notes. You can add one after revealing your recall or reviewing a guided debrief.</p>}
      {!draft && !editor && (
        <ul className="guided-notes">
          {data?.notes.map((note) => (
            <li key={note.id}>
              <strong>{kinds[note.kind]}</strong>
              {note.resolved && <span className="small muted"> · Resolved</span>}
              <p className="small muted">{targets.find(({ id }) => id === note.target)?.label ?? "Saved source unavailable"}</p>
              <p className="prewrap">{note.text}</p>
              <div className="toolbar">
                {deleting === note.id ? (
                  <>
                    <Button variant="danger" disabled={busy} onClick={() => void change(
                      { action: "delete", id: note.id, revision: note.revision }, "Note deleted.",
                    )}>Confirm delete</Button>
                    <Button disabled={busy} onClick={() => setDeleting("")}>Keep note</Button>
                  </>
                ) : (
                  <>
                    <Button disabled={busy} onClick={() => edit(note)}>Edit</Button>
                    {note.kind === "gap" && <Button disabled={busy} onClick={() => void change({
                      action: "edit", id: note.id, revision: note.revision,
                      kind: note.kind, text: note.text, resolved: !note.resolved,
                    }, note.resolved ? "Gap reopened." : "Gap resolved.")}>{note.resolved ? "Reopen gap" : "Mark resolved"}</Button>}
                    <Button disabled={busy} onClick={() => { setDeleting(note.id); setSaved(""); }}>Delete</Button>
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
