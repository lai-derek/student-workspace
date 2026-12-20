// Finds from Google, Handshake, Wellfound and Work at a Startup, brought into the same saved list.
// The shortcuts open in the student's own browser; nothing here reads those sites.
import { useEffect, useState, type FormEvent } from "react";
import { Button, Field } from "../kit";
import { discovery, type AddResult, type DeadlineConflict, type Origin, type Shortcut } from "./client";

const ORIGIN_LABELS: Record<Origin, string> = {
  "google-jobs": "Google job search",
  handshake: "Handshake",
  wellfound: "Wellfound",
  "work-at-a-startup": "YC Work at a Startup",
  other: "Somewhere else",
};

export default function FoundElsewhere({ onAdded, onError }: { onAdded: (result: AddResult) => void; onError: (message: string) => void }) {
  const [shortcuts, setShortcuts] = useState<Shortcut[]>([]);
  const [fields, setFields] = useState({ origin: "handshake" as Origin, company: "", role: "", link: "", deadline: "", notes: "" });
  const [busy, setBusy] = useState(false);
  // A different deadline from an earlier save: the form stays filled until the student chooses.
  const [conflict, setConflict] = useState<{ id: string; dates: DeadlineConflict; result: AddResult } | null>(null);
  const empty = { company: "", role: "", link: "", deadline: "", notes: "" };

  useEffect(() => {
    discovery.shortcuts({}).then(setShortcuts, () => setShortcuts([]));
  }, []);

  const set = (key: keyof typeof fields) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setFields({ ...fields, [key]: e.target.value });

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    try {
      const given = Object.fromEntries(Object.entries(fields).filter(([, value]) => value.trim()));
      const result = await discovery.addReference(given as unknown as Parameters<typeof discovery.addReference>[0]);
      if (result.deadline === "conflict" && result.deadline_conflict && result.opportunity_id) {
        setConflict({ id: result.opportunity_id, dates: result.deadline_conflict, result });
        return;
      }
      onAdded(result);
      setFields({ ...fields, ...empty });
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function choose(choice: "keep" | "use") {
    if (!conflict) return;
    setBusy(true);
    try {
      await discovery.resolveDeadline(conflict.id, choice);
      onAdded(conflict.result);
      setConflict(null);
      setFields({ ...fields, ...empty });
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function discard() {
    // The role, origin and note are already saved; only the unsaved form is dropped.
    if (conflict) onAdded(conflict.result);
    setConflict(null);
    setFields({ ...fields, ...empty });
  }

  return (
    <details className="found-elsewhere" open={conflict ? true : undefined}>
      <summary>Found it on Google, Handshake, Wellfound or Work at a Startup</summary>
      <p className="small muted">
        These open in your browser. The app never reads them. Bring back what you found: it's saved privately with where
        you found it, and a link alone doesn't confirm an opening.
      </p>
      <ul className="plain small">
        {shortcuts.map((item) => (
          <li key={item.origin}>
            <a href={item.url} target="_blank" rel="noreferrer noopener">
              Open {item.label}
            </a>
            {item.sends && <span className="muted"> · searches for “{item.sends}”</span>}
          </li>
        ))}
      </ul>
      <form onSubmit={submit}>
        <Field label="Where you found it">
          <select value={fields.origin} onChange={set("origin")}>
            {(Object.keys(ORIGIN_LABELS) as Origin[]).map((value) => (
              <option key={value} value={value}>
                {ORIGIN_LABELS[value]}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Company">
          <input type="text" value={fields.company} onChange={set("company")} required />
        </Field>
        <Field label="Role">
          <input type="text" value={fields.role} onChange={set("role")} required />
        </Field>
        <Field label="Link (optional)" hint="The employer's own posting link, if there is one, joins the same role found elsewhere.">
          <input type="text" value={fields.link} onChange={set("link")} placeholder="https://" />
        </Field>
        <Field label="Deadline (optional)">
          <input type="date" value={fields.deadline} onChange={set("deadline")} />
        </Field>
        <Field label="Notes (private)">
          <textarea value={fields.notes} onChange={set("notes")} />
        </Field>
        {conflict ? (
          <div role="alert" className="small">
            <p>
              This role is already on your board with the deadline {conflict.dates.current}. You entered{" "}
              {conflict.dates.proposed}. Your note and where you found it are saved; which deadline should it show?
            </p>
            <Button type="button" size="small" disabled={busy} onClick={() => void choose("use")}>
              Use {conflict.dates.proposed}
            </Button>{" "}
            <Button type="button" size="small" variant="ghost" disabled={busy} onClick={() => void choose("keep")}>
              Keep {conflict.dates.current}
            </Button>{" "}
            <Button type="button" size="small" variant="ghost" disabled={busy} onClick={discard}>
              Decide later
            </Button>
          </div>
        ) : (
          <Button type="submit" disabled={busy || !fields.company.trim() || !fields.role.trim()}>
            {busy ? "Saving…" : "Save to your board"}
          </Button>
        )}
      </form>
    </details>
  );
}
