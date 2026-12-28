import { useEffect, useState, type FormEvent } from "react";
import { request } from "../api";
import { Button, Card, ErrorNote, Field } from "../kit";
import { profileFacts, type Fact } from "../profileFacts";
import { useOnWorkspaceChange } from "../sectionVisibility";
import { setUnsaved } from "../unsaved";

interface Detail {
  id: string;
  label: string;
  kind: "text" | "multiline" | "email" | "date" | "pdf";
  value: string;
  present: boolean;
  may_include: boolean;
  /** Answers a form can use; another answer can still be typed. */
  choices?: string[];
  hint?: string;
}

interface Details {
  revision: string | null;
  error: string | null;
  fields: Detail[];
}

const endpoint = "/api/personal-details";
const OTHER = "something-else";

function encodePdf(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = () => reject(new Error("The transcript could not be read."));
    reader.readAsDataURL(file);
  });
}

function DetailInput({ detail, value, onChange }: { detail: Detail; value: string; onChange: (value: string) => void }) {
  const choices = detail.choices ?? [];
  const [other, setOther] = useState(Boolean(detail.value) && !choices.includes(detail.value));
  if (!choices.length) {
    return (
      <Field label={detail.label} hint={detail.hint || undefined}>
        {detail.kind === "multiline"
          ? <textarea value={value} onChange={(event) => onChange(event.target.value)} rows={2} maxLength={1000} />
          : <input type={detail.kind} value={value} onChange={(event) => onChange(event.target.value)} maxLength={1000} />}
      </Field>
    );
  }
  return (
    <div>
      <Field label={detail.label} hint={detail.hint || undefined}>
        <select value={other ? OTHER : value} onChange={(event) => {
          setOther(event.target.value === OTHER);
          onChange(event.target.value === OTHER ? "" : event.target.value);
        }}>
          <option value="">Choose…</option>
          {choices.map((choice) => <option key={choice} value={choice}>{choice}</option>)}
          <option value={OTHER}>Something else…</option>
        </select>
      </Field>
      {other && (
        <Field label={`${detail.label} in your words`} hint="Where a form gives choices, you'll pick one yourself.">
          <input type="text" value={value} onChange={(event) => onChange(event.target.value)} maxLength={1000} />
        </Field>
      )}
    </div>
  );
}

// Edits not saved yet, kept in memory only, so leaving Profile and coming back doesn't lose them.
let unsaved: Record<string, string> = {};
export function resetUnsavedForTests() {
  unsaved = {};
}

/** Everything applications fill in for the student, on one form with one Save. */
export default function PersonalDetails() {
  const [facts, setFacts] = useState<Fact[]>();
  const [details, setDetails] = useState<Details>();
  const [edits, setEdits] = useState(unsaved);
  useEffect(() => {
    unsaved = edits;
    setUnsaved("profile", "your profile", Object.keys(edits).length > 0);
  }, [edits]);
  const [transcript, setTranscript] = useState<File>();
  const [replace, setReplace] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  function load() {
    const failed = (reason: Error) => setError(reason.message);
    profileFacts.read().then((view) => setFacts(view.facts), failed);
    request<Details>("GET", endpoint).then(setDetails, failed);
  }
  useEffect(load, []);
  useOnWorkspaceChange(load);

  const edit = (key: string, saved: string) => (value: string) => {
    setNotice("");
    setEdits(({ [key]: _before, ...rest }) => (value === saved ? rest : { ...rest, [key]: value }));
  };
  const changed = Object.keys(edits).length > 0 || !!transcript;

  async function saveDetail(current: Details, id: string, value: string | null | undefined): Promise<Details> {
    const next = await request<Details>("POST", `${endpoint}/${id}`, {
      revision: current.revision, may_include: value !== null, value, replace_unreadable: replace,
    });
    setDetails(next);
    return next;
  }

  async function perform(action: () => Promise<void>, done: string) {
    setBusy(true);
    setError(null);
    setNotice("");
    try {
      await action();
      setNotice(done);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Your details could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    void perform(async () => {
      // One at a time: each saved field stays saved if a later one is refused.
      for (const fact of facts ?? []) {
        const value = edits["fact:" + fact.key];
        if (value === undefined) continue;
        setFacts((await profileFacts.correct(fact.key, value.trim())).facts);
        setEdits(({ ["fact:" + fact.key]: _done, ...rest }) => rest);
      }
      let current = details!;
      for (const field of details?.fields ?? []) {
        const value = edits[field.id];
        if (value === undefined) continue;
        current = await saveDetail(current, field.id, value.trim() || null);
        setEdits(({ [field.id]: _done, ...rest }) => rest);
      }
      if (transcript) {
        if (transcript.size > 8_000_000) throw new Error("Choose a transcript PDF under 8 MB.");
        await saveDetail(current, "transcript", await encodePdf(transcript));
        setTranscript(undefined);
      }
      setReplace(false);
    }, "Saved.");
  }

  const pdf = details?.fields.find((field) => field.kind === "pdf");
  const leftOut = details?.fields.filter((field) => field.present && !field.may_include) ?? [];
  return (
    <form className="narrow-page" onSubmit={save}>
      <h1>Profile</h1>
      <p className="muted">Fill this in once and the app uses it in every application. You check each answer before anything is sent.</p>
      <Card title="About you">
        {!facts && !error && <p role="status">Loading…</p>}
        <div className="form-grid">
          {facts?.map((fact) => (
            <Field key={fact.key} label={fact.label}>
              <input value={edits["fact:" + fact.key] ?? fact.value} maxLength={300}
                type="text"
                onChange={(event) => edit("fact:" + fact.key, fact.value)(event.target.value)} />
            </Field>
          ))}
        </div>
      </Card>
      <Card title="Private details">
        <p className="muted small">Encrypted on this computer. AI sees a placeholder, never the value.</p>
        {details?.error && (
          <>
            <ErrorNote error={details.error} />
            <label className="check">
              <input type="checkbox" checked={replace} onChange={(event) => setReplace(event.target.checked)} />
              Replace the unreadable file when I save
            </label>
          </>
        )}
        <div className="form-grid">
          {details?.fields.filter((field) => field.kind !== "pdf").map((field) => (
            <DetailInput key={field.id + details.revision} detail={field} value={edits[field.id] ?? field.value}
              onChange={edit(field.id, field.value)} />
          ))}
          {pdf && (
            <div>
              <Field label={pdf.label} hint={pdf.present && !transcript ? "Saved. Choose a file to replace it." : "PDF, up to 8 MB."}>
                <input key={details?.revision} type="file" accept="application/pdf,.pdf"
                  onChange={(event) => { setNotice(""); setTranscript(event.target.files?.[0]); }} />
              </Field>
              {pdf.present && (
                <Button size="small" disabled={busy}
                  onClick={() => void perform(async () => { await saveDetail(details!, pdf.id, null); }, "Transcript removed.")}>
                  Remove transcript
                </Button>
              )}
            </div>
          )}
        </div>
        {leftOut.map((field) => (
          <p key={field.id} className="small">
            {field.label} is saved but not used in applications.{" "}
            <button type="button" className="link" disabled={busy}
              onClick={() => void perform(async () => { await saveDetail(details!, field.id, undefined); }, `${field.label} will be used.`)}>
              Use it
            </button>
          </p>
        ))}
      </Card>
      <div className="save-bar">
        <Button type="submit" variant="primary" disabled={busy || !changed}>{busy ? "Saving…" : "Save changes"}</Button>
        {notice && <span role="status">{notice}</span>}
        <ErrorNote error={error} onClose={() => setError(null)} />
      </div>
    </form>
  );
}
