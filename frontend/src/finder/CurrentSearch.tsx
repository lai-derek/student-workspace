import { useEffect } from "react";
import { Link } from "react-router";
import { Card } from "../kit";
import { openingLabels } from "./client";
import { ensureLoaded, useFinder } from "./store";

/** The search started in Opportunities or Outreach, shown in the Assistant with the same run. */
export default function CurrentSearch() {
  const { runId, run } = useFinder();
  useEffect(() => ensureLoaded(), []);
  if (!runId || !run) return null;
  const status = run.status === "running" ? "Searching…" : run.status === "partial" ? "Partial results" : run.status === "cancelled" ? "Stopped" : "Finished";
  // The review's matches first, so the Assistant talks about the same picks Find shows.
  const picked = new Set((run.review?.matches ?? []).map((row) => row.result_id));
  const ordered = run.review ? [...run.results.filter((r) => picked.has(r.id)), ...run.results.filter((r) => !picked.has(r.id))] : run.results;
  return (
    <Card title="Current search">
      <p className="small" role="status">
        {status} · {run.results.length} found
        {run.review && ` · ${run.review.matches.length} ${run.review.matches.length === 1 ? "match" : "matches"}`}
      </p>
      {run.review?.line && <p className="small muted">{run.review.line}</p>}
      <ul className="plain small">
        {ordered.slice(0, 5).map((result) => (
          <li key={result.id}>
            <strong>{result.title ?? result.employer}</strong>
            {result.title && ` · ${result.employer}`} · {openingLabels[result.opening]}
            {result.fit && <div className="muted">{result.fit.summary}</div>}
          </li>
        ))}
      </ul>
      <Link to="/opportunities?find=1">Open the search</Link>
    </Card>
  );
}
