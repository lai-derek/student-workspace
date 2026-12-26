import { useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../api";
import { Badge, Button, ErrorNote, words } from "../kit";
import { useFolderChoice } from "../pages/Applications";
import { reliablePay } from "./cardFormat";
import { discovery, type RecommendedItem } from "./client";
import { day, deadlineText, Facts, FitNotes, SafeLink, ScreeningDetails, Sources, SourceSays } from "./parts";

export default function RecommendedDetail({
  item,
  locationNote,
  locationTarget,
  onOpenLocation,
  onChanged,
}: {
  item: RecommendedItem;
  locationNote?: string;
  locationTarget?: { location: string; label: string };
  onOpenLocation?: (location: string, id: string) => void;
  onChanged: (nextSelected?: string | null) => void;
}) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { start, dialog, error: startError, setError: setStartError } = useFolderChoice((application) =>
    navigate(`/applications/${application.application_id}`),
  );

  async function saveOrDismiss(action: "save" | "dismiss") {
    setBusy(true);
    setError(null);
    try {
      const added = await discovery.addCollected(item.opportunity_id);
      const id = added.opportunity_id ?? item.opportunity_id;
      if (action === "dismiss") {
        await discovery.act(id, "delete");
        onChanged(null);
      } else {
        onChanged(id);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function beginApplication() {
    setBusy(true);
    setError(null);
    try {
      const added = await discovery.addCollected(item.opportunity_id);
      const id = added.opportunity_id ?? item.opportunity_id;
      await start((folder) => api.startApplication({ opportunity_id: id, folder }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Opportunity detail">
      {locationNote && (
        <div className="row small" role="status" style={{ marginBottom: 8 }}>
          <span>{locationNote}</span>
          {locationTarget && onOpenLocation && (
            <Button size="small" onClick={() => onOpenLocation(locationTarget.location, item.opportunity_id)}>
              Open in {locationTarget.label}
            </Button>
          )}
        </div>
      )}
      <div className="row">
        <h2 className="grow">{item.title ?? "Untitled opportunity"}</h2>
        {item.urgent && <Badge tone="warning">Due soon</Badge>}
      </div>
      <p>{item.organization ?? <span className="muted">Employer unknown</span>}</p>
      <ErrorNote error={error ?? startError} onClose={() => (setError(null), setStartError(null))} />
      {dialog}
      <FitNotes item={item} />
      {/* Without an AI reason, "Why it could fit" below says it. */}
      {(item.assessment?.reason || (!item.screening && item.why)) && <p>{item.assessment?.reason || item.why}</p>}
      <div className="row detail-actions">
        <Button variant="primary" disabled={busy} onClick={() => void beginApplication()}>
          Start application
        </Button>
        <Button disabled={busy} onClick={() => void saveOrDismiss("save")}>
          Save
        </Button>
        <Button variant="ghost" disabled={busy} onClick={() => void saveOrDismiss("dismiss")}>
          Dismiss
        </Button>
        <SafeLink href={item.canonical_url}>Open the posting</SafeLink>
      </div>
      <Facts
        rows={[
          ["Location", item.location_text],
          ["Pay", reliablePay(item.compensation_text)],
          ["Deadline", deadlineText(item.deadline, item.stated_deadline)],
          ["Found", day(item.found_at ?? item.first_seen)],
          ["Availability", item.availability && words(item.availability)],
          ["Eligibility", item.eligibility?.conclusion && words(item.eligibility.conclusion)],
        ]}
      />
      {item.screening && <ScreeningDetails screening={item.screening} />}
      <SourceSays candidate={item} />
      <Sources rows={item.provenance} />
    </section>
  );
}
