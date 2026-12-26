// Reviewing an agent's wording for one Studio section. Nothing is saved before Use or Keep.
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api, type WordingReview as Review, type WordingRow } from "../api";
import { Badge, Button, Card, ErrorNote, versionLabel } from "../kit";
import { formatted } from "../markup";
import ChangeView, { Diff } from "./ChangeView";

// The inline diff now lives with ChangeView; kept here for existing imports.
export { Diff };

const CHOICES = [
  { choice: "use", label: "Use", hint: "Save it and use it in this version" },
  { choice: "keep", label: "Save for later", hint: "Keep it without using it here" },
  { choice: "reject", label: "No", hint: "Leave the wording as it is" },
] as const;

export function ChoiceButtons({ chosen, onChoose, disabled }: { chosen?: string; onChoose: (choice: string) => void; disabled?: boolean }) {
  return (
    <div className="row" role="group" aria-label="Choice">
      {CHOICES.map(({ choice, label, hint }) => (
        <Button
          key={choice}
          variant={chosen === choice ? "primary" : "secondary"}
          aria-pressed={chosen === choice}
          title={hint}
          disabled={disabled}
          onClick={() => onChoose(choice)}
        >
          {label}
        </Button>
      ))}
    </div>
  );
}

export default function WordingReview() {
  const [params] = useSearchParams();
  return <WordingReviewPanel requestPath={params.get("request") ?? ""} versionId={params.get("version") ?? undefined} />;
}

/** Review one request's wording. On its own page it has a title; inside the application page it doesn't. */
export function WordingReviewPanel({
  requestPath,
  versionId,
  embedded = false,
  onLoaded,
  onChosen,
}: {
  requestPath: string;
  versionId?: string;
  embedded?: boolean;
  /** Called with how many suggestions still need a choice (1 when they could not be read). */
  onLoaded?: (left: number) => void;
  onChosen?: () => void;
}) {
  const [review, setReview] = useState<Review | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const onLoadedRef = useRef(onLoaded);
  onLoadedRef.current = onLoaded;
  useEffect(() => {
    if (review) onLoadedRef.current?.(review.rows.filter((row) => !row.problem && !row.decision).length);
    else if (error) onLoadedRef.current?.(1);
  }, [review, error]);

  const load = useCallback(() => {
    setError(null);
    api.wordingReview(requestPath, versionId).then(setReview, (e: Error) => setError(e.message));
  }, [requestPath, versionId]);
  useEffect(load, [load]);

  const waiting = (review?.rows ?? []).filter((row) => !row.problem && !row.decision && row.in_version && !row.conflict);
  /** Use every suggestion still waiting that fits this version, one after another. */
  async function useAll() {
    setBusy(true);
    setError(null);
    try {
      let latest = review;
      for (const row of waiting) {
        latest = await api.chooseWording({ request_path: requestPath, key: row.key, choice: "use", version_id: versionId });
        setReview(latest);
      }
      onChosen?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function choose(row: WordingRow, choice: string) {
    setBusy(true);
    setError(null);
    try {
      setReview(await api.chooseWording({ request_path: requestPath, key: row.key, choice, version_id: versionId }));
      onChosen?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!review) {
    return (
      <>
        {!embedded && <h1>Suggested wording</h1>}
        <ErrorNote error={error} />
        {!error && <p className="muted">Loading suggestions…</p>}
      </>
    );
  }
  const reviewed = review.rows.filter((row) => row.decision).length;
  return (
    <>
      {embedded ? (
        <p>
          <Link to={`/resumes/${review.version_id}`}>
            {review.resume_name} · {versionLabel(review.version)}
          </Link>
        </p>
      ) : (
        <h1>
          <Link to={`/resumes/${review.version_id}`}>
            {review.resume_name} · {versionLabel(review.version)}
          </Link>{" "}
          / Suggested wording
        </h1>
      )}
      <div className="row">
        <p className="small muted grow" role="status" style={{ margin: 0 }}>
          {review.section && `${review.section} · `}
          {reviewed} of {review.rows.length} reviewed
          {review.pages_now > 1 && ` · the résumé is ${review.pages_now} pages now`}
          {busy && " · Saving…"}
        </p>
        {waiting.length > 1 && (
          <Button size="small" variant="primary" disabled={busy} onClick={() => void useAll()}>Use all {waiting.length}</Button>
        )}
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {review.rows.map((row) =>
        row.problem ? (
          <Card key={row.index}>
            <p role="alert">Suggestion {row.index + 1}: {row.problem}</p>
          </Card>
        ) : (
          <Card
            key={row.key}
            title={
              <>
                {row.entry} {row.decision && <Badge tone="neutral">{row.decision.choice}</Badge>}
              </>
            }
          >
            {!row.in_version && <p className="warning-text">This bullet is no longer in this version; Use isn't available.</p>}
            <ChangeView
              notice={
                row.conflict && (
                  <p role="alert" className="warning-text">
                    This bullet changed after the request. The suggestion was based on: “{formatted(row.based_on)}”
                  </p>
                )
              }
              proposedLabel="Suggested"
              proposed={formatted(row.proposed)}
              changes={<Diff parts={row.diff} />}
              why={(row.evidence.length > 0 || row.unknown_evidence.length > 0) &&
                <div className="small">
                  <b>Evidence:</b>{" "}
                  {row.evidence.length > 0 &&
                    row.evidence.map((note) => (
                      <div key={note.id}>
                        <Badge tone="ok">cited</Badge> {note.title}
                        {note.body && <span className="muted"> · {note.body}</span>}
                      </div>
                    ))}
                  {row.unknown_evidence.length > 0 && (
                    <div>
                      <Badge tone="error">not given to the agent</Badge> {row.unknown_evidence.join(", ")}
                    </div>
                  )}
                </div>
              }
              originalLabel={row.conflict ? "Current wording" : "Original wording"}
              original={formatted(row.current ?? row.based_on)}
            />
            {row.pages_if_used !== null && row.pages_if_used > 1 && (
              <p className="warning-text" role="alert">
                Using this makes the résumé {row.pages_if_used} pages.
              </p>
            )}
            <ChoiceButtons chosen={row.decision?.choice} disabled={busy} onChoose={(choice) => choose(row, choice)} />
          </Card>
        ),
      )}
      {review.rows.length === 0 && <p className="muted">No suggestions.</p>}
    </>
  );
}
