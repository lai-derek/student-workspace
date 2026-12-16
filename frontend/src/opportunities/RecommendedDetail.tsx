import { useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../api";
import { Badge, Button, ErrorNote, words } from "../kit";
import { useFolderChoice } from "../pages/Applications";
import { reliablePay } from "./cardFormat";
import { discovery, type RecommendedItem } from "./client";
import { Facts, FitNotes, SafeLink, ScreeningDetails, Sources, SourceSays } from "./parts";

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

  const pay = reliablePay(item.compensation_text);
  const deadlineText = item.deadline
    ? `${item.deadline.date}${item.deadline.source === "stated" ? " (unverified)" : ""}`
    : item.stated_deadline
      ? `${item.stated_deadline} (unverified)`
      : null;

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
        <Badge tone="neutral">{item.review_status === "reviewed" ? "reviewed" : "recommended"}</Badge>
        {item.urgent && <Badge tone="warning">urgent</Badge>}
      </div>
      <p>{item.organization ?? <span className="muted">Employer unknown</span>}</p>
      <p className="muted small">{item.opportunity_id}</p>
      <ErrorNote error={error ?? startError} onClose={() => (setError(null), setStartError(null))} />
      {dialog}
      <FitNotes item={item} />
      {item.why && <p className="small">{item.why}</p>}
      {item.assessment && (
        <p className="small">
          AI found {item.assessment.assessment} fit. {item.assessment.reason}
        </p>
      )}
      {item.assessment_state === "stale" && (
        <p className="muted small">Local fit shown. Earlier AI evaluation is out of date.</p>
      )}
      {["failed", "interrupted"].includes(item.assessment_state ?? "") && (
        <p className="muted small">AI evaluation unavailable for this posting.</p>
      )}
      <div className="row" style={{ marginBottom: 10 }}>
        <Button size="small" disabled={busy} onClick={() => void saveOrDismiss("save")}>
          Save
        </Button>
        <Button size="small" disabled={busy} onClick={() => void saveOrDismiss("dismiss")}>
          Dismiss
        </Button>
        <Button size="small" variant="primary" disabled={busy} onClick={() => void beginApplication()}>
          Start application
        </Button>
        <SafeLink href={item.canonical_url}>Open collected lead</SafeLink>
      </div>
      <Facts
        rows={[
          ["Location", item.location_text],
          ["Pay", pay],
          ["Deadline", deadlineText],
          ["Collector route", item.routing_state],
          ["First found", item.found_at ?? item.first_seen],
          ["Review record", item.review_status === "reviewed" ? "Imported (optional evidence)" : "None imported"],
        ]}
      />
      {item.review_status === "reviewed" && item.review && (
        <>
          <h3>Imported review evidence</h3>
          <Facts
            rows={[
              ["Reported availability", item.availability && words(item.availability)],
              ["Official page checked (reported)", item.verified_facts?.checked_at],
              ["Reported eligibility", item.eligibility?.conclusion],
              ["Reviewer disposition", item.review.disposition],
              ["Next", item.next_action],
            ]}
          />
        </>
      )}
      {item.screening && <ScreeningDetails screening={item.screening} />}
      <SourceSays candidate={item} />
      <h3>Collector provenance</h3>
      <Sources rows={item.provenance} />
    </section>
  );
}
