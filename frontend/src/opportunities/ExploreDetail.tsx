import { useState } from "react";
import { Button, ErrorNote } from "../kit";
import { reliablePay } from "./cardFormat";
import { discovery, type ExploreItem } from "./client";
import { day, deadlineText, Facts, FitNotes, SafeLink, ScreeningDetails, Sources, SourceSays } from "./parts";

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
      <h2>{item.title ?? "Untitled opportunity"}</h2>
      <p>{item.organization ?? <span className="muted">Employer unknown</span>}</p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      <FitNotes item={item} />
      <div className="row detail-actions">
        <Button variant="primary" onClick={add}>
          {item.on_board ? "Open in Saved" : "Save"}
        </Button>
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
