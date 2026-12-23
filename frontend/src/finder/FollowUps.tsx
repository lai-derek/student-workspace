// Follow-ups on a Find's result: "more like the second one", "smaller companies", "why not this
// one?". The AI answers from the results, chooses again or searches more; the result updates in
// place and every earlier result stays one click away.
import { useState, type FormEvent } from "react";
import { Button, ErrorNote } from "../kit";
import { finder, type Result, type Review, type Run } from "./client";
import { showRun } from "./store";

const ACTION_NOTES: Record<string, string> = {
  review: "The AI chose again from what was found.",
  search: "The AI searched again and chose from everything found.",
};

export default function FollowUps({ run, viewing, onView }: {
  run: Run;
  viewing: number | null;
  onView: (index: number | null) => void;
}) {
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const answered = run.follow_ups ?? [];
  const rounds = run.rounds ?? [];
  const pending = run.follow_up_pending ?? null;
  const busy = sending || run.status === "running" || Boolean(pending);

  async function send(event: FormEvent) {
    event.preventDefault();
    const message = text.trim();
    if (!message || busy) return;
    setError(null);
    setSending(true);
    try {
      showRun(await finder.followUp(run.id, message));
      setText("");
      onView(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="finder-follow-ups" aria-label="Follow-ups">
      {answered.length > 0 && (
        <ol className="plain small finder-conversation">
          {answered.map((item, index) => (
            <li key={`${item.at}-${index}`}>
              <p><strong>You:</strong> {item.text}</p>
              <p>
                {item.reply}
                {ACTION_NOTES[item.action] && <span className="muted"> {ACTION_NOTES[item.action]}</span>}
                {item.searches && item.searches.sent > 0 && (
                  <span className="muted"> {item.searches.sent} more {item.searches.sent === 1 ? "search" : "searches"}, {item.searches.found} new.</span>
                )}
              </p>
            </li>
          ))}
        </ol>
      )}
      {pending && <p className="small muted" role="status">Answering “{pending.text}”…</p>}
      <form className="row" onSubmit={send}>
        <input
          aria-label="Ask about these results"
          value={text}
          maxLength={500}
          placeholder="For example: more like the second one, or why not this one?"
          onChange={(e) => setText(e.target.value)}
        />
        <Button type="submit" size="small" disabled={busy || !text.trim()}>{sending ? "Sending…" : "Ask"}</Button>
      </form>
      {rounds.length > 0 && (
        <div className="row small" role="group" aria-label="Earlier results">
          <span className="muted">Earlier results:</span>
          {rounds.map((round, index) => (
            <Button
              key={`${round.at}-${index}`}
              size="small"
              variant={viewing === index ? "primary" : "ghost"}
              aria-pressed={viewing === index}
              onClick={() => onView(viewing === index ? null : index)}
            >
              {index === 0 ? "Your request" : `“${round.label}”`}
            </Button>
          ))}
          {viewing !== null && (
            <Button size="small" variant="ghost" onClick={() => onView(null)}>Back to the latest</Button>
          )}
        </div>
      )}
      <ErrorNote error={error} onClose={() => setError(null)} />
    </div>
  );
}

/** The review to show: the latest, or an earlier one the student opened. */
export function reviewShown(run: Run, viewing: number | null): Review | undefined {
  if (viewing === null) return run.review;
  return run.rounds?.[viewing]?.review ?? run.review;
}

/** What the results below a review cover: the latest run, or an earlier result the student opened. */
export interface Scope {
  results: Result[];
  /** The total to show, or null when an earlier result didn't keep one. */
  count: number | null;
  leftOut: Record<string, number>;
  duplicates: number;
  /** "earlier": an earlier result's own list; "so-far": everything found, including later searches. */
  kind: "latest" | "earlier" | "so-far";
}

export function scopeShown(run: Run, viewing: number | null): Scope {
  const round = viewing === null ? undefined : run.rounds?.[viewing];
  if (!round) {
    return { results: run.results, count: run.results.length, leftOut: run.left_out ?? {}, duplicates: run.duplicates ?? 0, kind: "latest" };
  }
  if (!round.result_ids) {
    // An earlier result kept before its list was: its shortlist shows, its total doesn't.
    return { results: run.results, count: null, leftOut: {}, duplicates: 0, kind: "so-far" };
  }
  const byId = new Map(run.results.map((result) => [result.id, result]));
  const results = round.result_ids.flatMap((id) => byId.get(id) ?? []);
  return { results, count: round.count ?? results.length, leftOut: round.left_out ?? {}, duplicates: round.duplicates ?? 0, kind: "earlier" };
}
