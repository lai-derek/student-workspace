import { useEffect, useState } from "react";
import { profileFacts, type Fact } from "../profileFacts";
import { Button, Card, ErrorNote, Field } from "../kit";

const sourceLabel: Record<string, string> = {
  student: "Entered by you",
  import: "From an import",
  profile_links: "From your workspace profile",
};

/** Profile's reusable details: edit or correct each one; corrections outrank imports. */
export default function ReusableFacts() {
  const [facts, setFacts] = useState<Fact[]>();
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  useEffect(() => {
    profileFacts.read().then((view) => setFacts(view.facts), (reason: Error) => setError(reason.message));
  }, []);

  async function save(fact: Fact) {
    const value = (drafts[fact.key] ?? fact.value).trim();
    if (!value || value === fact.value) return;
    setBusy(fact.key);
    setError(null);
    setSaved(null);
    try {
      const view = await profileFacts.correct(fact.key, value);
      setFacts(view.facts);
      setDrafts(({ [fact.key]: _done, ...rest }) => rest);
      setSaved(`${fact.label} saved.`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The detail could not be saved.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card title="Reusable details">
      <p className="muted">
        Applications fill these in where a question plainly asks for them. A full name is never split, and
        preferred locations are kept separate from where you live now.
      </p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {saved && <p role="status">{saved}</p>}
      {facts?.map((fact) => (
        <form key={fact.key} className="row" onSubmit={(event) => { event.preventDefault(); void save(fact); }}>
          <Field label={fact.label} hint={fact.source ? sourceLabel[fact.source] : undefined}>
            <input
              value={drafts[fact.key] ?? fact.value}
              maxLength={300}
              type={["linkedin", "github", "portfolio"].includes(fact.key) ? "url" : "text"}
              onChange={(event) => setDrafts((current) => ({ ...current, [fact.key]: event.target.value }))}
            />
          </Field>
          <Button type="submit" disabled={busy === fact.key || (drafts[fact.key] ?? fact.value) === fact.value}>
            {busy === fact.key ? "Saving…" : "Save"}
          </Button>
        </form>
      ))}
    </Card>
  );
}
