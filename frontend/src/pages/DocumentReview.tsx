// One document's review: changes between versions, automatic checks, and agent comments.
// Accepting a suggestion never changes the original.
import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { api, type ChangeRow, type DocumentReview as Review, type ReviewComment } from "../api";
import { Badge, Button, Card, ErrorNote, Field, sentence, words } from "../kit";
import { requestStatus } from "./ApplicationPage";
import { ChoiceButtons } from "./WordingReview";
import ChangeView, { Diff } from "./ChangeView";

const STATE = {
  current: null,
  outdated: "outdated: the passage was edited since",
  "not-found": "the quoted passage isn't in the document the agent read",
} as const;

function Changes({ rows }: { rows: ChangeRow[] }) {
  return (
    <div className="changes small">
      {rows.map((row, i) => {
        if (row.change === "same")
          return (
            <div key={i} className="muted">
              {row.lines === 1 ? row.text[0] : `… ${row.lines} unchanged lines …`}
            </div>
          );
        if (row.change === "changed")
          return (
            <div key={i}>
              <Diff parts={row.words} />
            </div>
          );
        if (row.change === "removed")
          return (
            <div key={i}>
              <del>{row.old || " "}</del>
            </div>
          );
        return (
          <div key={i}>
            <ins>{row.new || " "}</ins>
          </div>
        );
      })}
    </div>
  );
}

export default function DocumentReview() {
  const { applicationId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const document = params.get("document") ?? "";
  const compareWith = params.get("compare") ?? "";
  const requestPath = params.get("request") ?? "";
  const [limits, setLimits] = useState({ words: "", characters: "" });
  const [review, setReview] = useState<Review | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [instruction, setInstruction] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    api
      .documentReview(applicationId, {
        document,
        compare_with: compareWith || undefined,
        request_path: requestPath || undefined,
        words: limits.words ? Number(limits.words) : undefined,
        characters: limits.characters ? Number(limits.characters) : undefined,
      })
      .then(setReview, (e: Error) => setError(e.message));
  }, [applicationId, document, compareWith, requestPath, limits]);
  useEffect(load, [load]);

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
  };

  async function choose(comment: ReviewComment, choice: string) {
    if (!review?.request_path) return;
    setBusy(true);
    setError(null);
    try {
      if (choice === "accept" && comment.accept === "copy" && comment.suggestion) {
        await navigator.clipboard?.writeText(comment.suggestion).catch(() => undefined);
      }
      setReview(await api.chooseComment(applicationId, { document, request_path: review.request_path, key: comment.key, choice }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function ask() {
    setBusy(true);
    setError(null);
    try {
      const made = await api.requestReview(applicationId, document, instruction);
      setMessage(`Request saved. Give your agent ${made.request_path}/HANDOFF.md, then select Refresh.`);
      setInstruction("");
      set("request", made.request_path);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const back = <Link to={`/applications/${applicationId}`}>Back to the application</Link>;
  if (!review) {
    return (
      <>
        <h1>Review</h1>
        <ErrorNote error={error} />
        {error ? back : <p className="muted">Loading the document…</p>}
      </>
    );
  }

  return (
    <>
      <h1>
        Review: {review.document.name} <Badge tone="neutral">{review.document.kind === "studio" ? "Studio resume" : review.document.kind}</Badge>
      </h1>
      <p className="small">{back}</p>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {review.unreadable ? (
        <Card>
          <p role="alert">{review.unreadable}</p>
        </Card>
      ) : (
        <>
          <Card title="Changes">
            <Field label="Compare with">
              <select value={compareWith} onChange={(e) => set("compare", e.target.value)}>
                <option value="">Choose a version…</option>
                {review.compare_options.map((option) => (
                  <option key={option.ref} value={option.ref}>
                    {option.name}
                    {option.source && option.source !== "folder" ? ` (${option.source})` : ""}
                  </option>
                ))}
              </select>
            </Field>
            {(review.document.kind === "word" || review.document.kind === "pdf") && (
              <p className="small muted">Word and PDF files are compared by their text only.</p>
            )}
            {review.changes && (
              <>
                <p className="small muted">Changes from {review.changes.with} to this document:</p>
                <Changes rows={review.changes.rows} />
              </>
            )}
          </Card>
          <Card title="Automatic checks">
            <div className="row">
              <Field label="Word limit (optional)">
                <input type="number" min={1} value={limits.words} onChange={(e) => setLimits({ ...limits, words: e.target.value })} />
              </Field>
              <Field label="Character limit (optional)">
                <input
                  type="number"
                  min={1}
                  value={limits.characters}
                  onChange={(e) => setLimits({ ...limits, characters: e.target.value })}
                />
              </Field>
            </div>
            <ul className="findings small">
              {review.checks.map((finding, i) => (
                <li key={i}>
                  <Badge tone={finding.level === "ok" ? "ok" : finding.level}>{finding.level}</Badge> {finding.message}
                </li>
              ))}
            </ul>
            <p className="small muted">Links are checked for form and local files; web pages are not visited.</p>
          </Card>
          <Card title="Agent comments" actions={<Button size="small" onClick={load}>Refresh</Button>}>
            {review.requests.length > 1 && (
              <Field label="Review request">
                <select value={review.request_path ?? ""} onChange={(e) => set("request", e.target.value)}>
                  {review.requests.map((row) => (
                    <option key={row.path} value={row.path}>
                      {row.created_at?.slice(0, 16).replace("T", " ")} · {requestStatus[row.response_status] ?? row.response_status}
                    </option>
                  ))}
                </select>
              </Field>
            )}
            <Field label="Ask your agent to comment on" hint="Saves a request in requests/. Your agent quotes each passage it comments on.">
              <textarea
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                maxLength={1500}
                placeholder="Unclear claims, weak evidence, generic writing, or not answering the prompt"
              />
            </Field>
            <Button size="small" variant="primary" disabled={busy || !instruction.trim()} onClick={ask}>
              Save request
            </Button>
            <Link to={"/assistant?" + new URLSearchParams({ task: "comments", application: applicationId, document })}
              state={{ instruction }}>Use the in-app assistant</Link>
            {message && <p className="small" role="status" style={{ overflowWrap: "anywhere" }}>{message}</p>}
            {review.revision && (
              <p className="small" role="status">
                Accepted suggestions are in <code>{review.revision}</code>. The original is unchanged.
              </p>
            )}
            {review.comment_problems.map((problem) => (
              <p key={problem} className="small muted">
                {problem}
              </p>
            ))}
            {review.comments.map((comment) => (
              <div key={comment.key} className="comment">
                <div className="row">
                  <Badge tone="neutral">{sentence(words(comment.kind))}</Badge>
                  {!comment.decision && STATE[comment.state] && <Badge tone="warning">{STATE[comment.state]}</Badge>}
                  {comment.decision && <Badge tone="ok">{comment.decision.choice}</Badge>}
                </div>
                {comment.suggestion !== null ? (
                  // A suggestion reads proposed-first: the suggested text, then the agent's reason, then the
                  // quoted passage it would replace, folded.
                  <ChangeView
                    proposedLabel="Suggestion"
                    proposed={<span className="prewrap">{comment.proposed || comment.suggestion}</span>}
                    why={<p>{comment.comment}</p>}
                    originalLabel="Quoted passage"
                    original={<blockquote>{comment.quote}</blockquote>}
                  />
                ) : (
                  <>
                    <blockquote>{comment.quote}</blockquote>
                    <p>{comment.comment}</p>
                  </>
                )}
                {comment.accept === "choose" && (
                  <ChoiceButtons chosen={comment.decision?.choice} disabled={busy} onChoose={(choice) => choose(comment, choice)} />
                )}
                {comment.accept === "revision" && (
                  <Button size="small" disabled={busy} onClick={() => choose(comment, "accept")}>
                    Accept as a new revision
                  </Button>
                )}
                {comment.accept === "copy" && (
                  <Button size="small" disabled={busy} onClick={() => choose(comment, "accept")}>
                    Copy the suggested text
                  </Button>
                )}
                {comment.accept !== "choose" && !comment.decision && (
                  <Button size="small" variant="ghost" disabled={busy} onClick={() => choose(comment, "dismiss")}>
                    Dismiss
                  </Button>
                )}
              </div>
            ))}
          </Card>
        </>
      )}
    </>
  );
}
