// What Find learns from the student's choices: a short summary of recent saves, dismissals (with
// their reasons) and applications. It guides the AI's review and never hides a role. The student
// can read it, put it in their own words, or clear it.
import { useEffect, useState } from "react";
import { Button, ErrorNote, Field } from "../kit";
import { finder, type ChoicesSummary } from "./client";

export default function Choices() {
  const [summary, setSummary] = useState<ChoicesSummary | null>(null);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    finder.choices(controller.signal).then(setSummary, (e: Error) => setError(e.message));
    return () => controller.abort();
  }, [open]);

  function done(next: Promise<ChoicesSummary>) {
    setError(null);
    next.then(
      (value) => {
        setSummary(value);
        setEditing(null);
      },
      (e: Error) => setError(e.message),
    );
  }

  return (
    <details className="finder-manual" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>What Find learned from your choices</summary>
      <p className="small muted">
        A summary of the roles you saved, dismissed (with the reason you chose) and applied to in the last{" "}
        {summary?.window_days ?? 90} days. It's sent with your next Find to guide the AI, never to hide a role. Notes are
        never part of it.
      </p>
      {summary && editing === null && (
        <>
          {summary.text ? (
            <p className="small finder-choices">{summary.text}</p>
          ) : (
            <p className="small muted">Nothing yet.</p>
          )}
          {!summary.enough && summary.text && (
            <p className="small muted">
              Not sent yet: {summary.choices} of {summary.min_choices} choices so far.
            </p>
          )}
          {summary.edited && <p className="small muted">In your words.</p>}
          <div className="row">
            <Button size="small" onClick={() => setEditing(summary.text ?? "")}>Correct it</Button>
            {summary.edited && (
              <Button size="small" variant="ghost" onClick={() => done(finder.correctChoices(""))}>Use the app's summary</Button>
            )}
            <Button size="small" variant="ghost" onClick={() => done(finder.clearChoices())}>Clear</Button>
          </div>
        </>
      )}
      {editing !== null && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            done(finder.correctChoices(editing));
          }}
        >
          <Field label="In your own words">
            <textarea rows={4} maxLength={1500} value={editing} autoFocus onChange={(e) => setEditing(e.target.value)} />
          </Field>
          <div className="row">
            <Button type="submit" size="small" variant="primary">Save</Button>
            <Button size="small" variant="ghost" onClick={() => setEditing(null)}>Cancel</Button>
          </div>
        </form>
      )}
      <ErrorNote error={error} onClose={() => setError(null)} />
    </details>
  );
}
