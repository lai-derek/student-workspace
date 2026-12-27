import { useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../api";
import { Button, ErrorNote } from "../kit";
import { useStart } from "../pages/Applications";
import { reliablePay } from "./cardFormat";
import { discovery, type ExploreItem } from "./client";
import { day, deadlineText, Facts, FitNotes, SafeLink, ScreeningDetails, Sources, SourceSays } from "./parts";

/** Saving keeps the student's place in the list; the button then opens the role in Saved. */
export default function ExploreDetail({ item, onSaved, onOpenSaved }: {
  item: ExploreItem; onSaved: () => void; onOpenSaved: (id: string) => void;
}) {
  const [saved, setSaved] = useState<string>(); // its ID in Saved, once saved here
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const navigate = useNavigate();
  const starter = useStart((application) => navigate(`/applications/${application.application_id}`));

  async function beginApplication() {
    setBusy(true);
    setError(null);
    try {
      const added = await discovery.addCollected(item.opportunity_id);
      const id = added.opportunity_id ?? item.opportunity_id;
      await starter.start(() => api.startApplication({ opportunity_id: id }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const added = await discovery.addCollected(item.opportunity_id);
      setSaved(added.opportunity_id ?? item.opportunity_id);
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Opportunity detail">
      <h2>{item.title ?? "Untitled opportunity"}</h2>
      <p>{item.organization ?? <span className="muted">Employer unknown</span>}</p>
      <ErrorNote error={error ?? starter.error} onClose={() => (setError(null), starter.setError(null))} />
      <FitNotes item={item} />
      <div className="row detail-actions">
        {/* A saved role's own page has its application, if there is one. */}
        {(!item.on_board || saved) && <Button variant="primary" disabled={busy} onClick={() => void beginApplication()}>Start application</Button>}
        {item.on_board || saved
          ? <Button variant={saved ? undefined : "primary"} disabled={busy} onClick={() => onOpenSaved(saved ?? item.opportunity_id)}>Open in Saved</Button>
          : <Button disabled={busy} onClick={() => void save()}>Save</Button>}
        <SafeLink href={item.canonical_url}>Open the posting</SafeLink>
      </div>
      <Facts
        rows={[
          ["Location", item.location_text],
          ["Pay", reliablePay(item.compensation_text)],
          ["Deadline", deadlineText(null, item.stated_deadline)],
          ["Found", day(item.first_seen)],
        ]}
      />
      {item.screening && <ScreeningDetails screening={item.screening} />}
      <SourceSays candidate={item} />
      <Sources rows={item.provenance} />
    </section>
  );
}
