import { useState } from "react";
import { Badge, Button, ErrorNote } from "../kit";
import { discovery, type ExploreItem } from "./client";
import { Facts, FitNotes, SafeLink, ScreeningDetails, Sources, SourceSays } from "./parts";

export default function ExploreDetail({ item, onBoard }: { item: ExploreItem; onBoard: (id: string) => void }) {
  const [error, setError] = useState<string | null>(null);

  async function add() {
    setError(null);
    try {
      if (!item.on_board) await discovery.addCollected(item.opportunity_id);
      onBoard(item.opportunity_id);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <section aria-label="Opportunity detail">
      <div className="row">
        <h2 className="grow">{item.title ?? "Untitled opportunity"}</h2>
        <Badge tone="neutral">{item.review_status}</Badge>
      </div>
      <p>{item.organization ?? <span className="muted">Unknown</span>}</p>
      <p className="muted small">{item.opportunity_id}</p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      <FitNotes item={item} />
      <p className="small">
        Collector text and links are unverified. A route, score, or stated deadline does not establish availability,
        applicant eligibility, or fit. An unreviewed lead has no imported AI decision.
      </p>
      <div className="row">
        <Button size="small" variant="primary" onClick={add}>
          {item.on_board ? "Open on your board" : "Add to your board"}
        </Button>
        <SafeLink href={item.canonical_url}>Open collected lead</SafeLink>
      </div>
      <Facts
        rows={[
          ["Review record", item.review_status === "reviewed" ? "Imported" : "None imported"],
          ["Collector route", item.routing_state],
          ["First found", item.first_seen],
          ["Public score", item.generic_score],
          ["Source-stated deadline", item.stated_deadline && `${item.stated_deadline} (unverified)`],
        ]}
      />
      {item.screening && (
        <ScreeningDetails
          screening={item.screening}
          saved={item.screening_saved}
          research={item.research_status}
          reasons={item.investigation_reasons}
        />
      )}
      <SourceSays candidate={item} />
      <h3>Collector provenance</h3>
      <Sources rows={item.provenance} />
    </section>
  );
}
