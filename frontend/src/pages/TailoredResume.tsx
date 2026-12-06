import { lazy, Suspense, useEffect, useState } from "react";
import { Link } from "react-router";
import { request } from "../api";
import { Button, Card, ErrorNote, Field } from "../kit";

const PdfView = lazy(() => import("../PdfView"));

interface TailoringView {
  starting_points: { id: string; label: string }[];
  binding: string | null;
  proposal: {
    starting_point: string;
    preview: boolean;
    reader_rounds: number;
    stop: string;
    plan: { questions: string[] };
    checks: { errors: string[]; pages: number; coverage: { covered: number; missing: number } };
    findings: { id: string; reader: string; quote: string; comment: string }[];
    saved?: { version: string; wording_reviews: string[] };
  } | null;
}

export default function TailoredResume({ endpoint, source, model }: {
  endpoint: string;
  source: "chatgpt" | "api_key";
  model: string;
}) {
  const [view, setView] = useState<TailoringView>();
  const [starter, setStarter] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState(false);

  async function perform(action: () => Promise<TailoringView>) {
    setError(null);
    setBusy(true);
    try { setView(await action()); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "The résumé proposal could not be loaded."); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    request<TailoringView>("GET", endpoint).then(setView, (reason: Error) => setError(reason.message));
  }, [endpoint]);

  const proposal = view?.proposal;
  return (
    <Card title="Tailor résumé">
      <ErrorNote error={error} />
      {view?.starting_points.length ? (
        <>
          <Field label="Pinned starting point">
            <select value={starter} onChange={(event) => setStarter(event.target.value)}>
              <option value="">Suggest a starting point</option>
              {view.starting_points.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </Field>
          <Button disabled={!model || busy} onClick={() => void perform(async () => {
            setPreview(false);
            return request<TailoringView>("POST", endpoint, { source, model, starting_point: starter || null });
          })}>{busy ? "Working…" : "Build résumé proposal"}</Button>
        </>
      ) : <p>Choose a pinned starting point in <Link to="/resumes">Resumes</Link>.</p>}
      {proposal && (
        <>
          <p>Starting point {view?.starting_points.find((item) => item.id === proposal.starting_point)?.label ?? proposal.starting_point}</p>
          <p>{proposal.stop}. Reader rounds {proposal.reader_rounds}.</p>
          <p>Pages {proposal.checks.pages}. Posting terms covered {proposal.checks.coverage.covered}. Missing {proposal.checks.coverage.missing}.</p>
          {proposal.checks.errors.length > 0 && <ul>{proposal.checks.errors.map((item) => <li key={item}>{item}</li>)}</ul>}
          {proposal.findings.map((finding, index) => (
            <section key={index}><p><strong>{finding.reader} reader</strong></p>
              <blockquote>{finding.quote}</blockquote><p>{finding.comment}</p></section>
          ))}
          {proposal.plan.questions.length > 0 && <ul>{proposal.plan.questions.map((item, index) => <li key={index}>{item}</li>)}</ul>}
          {proposal.preview && <Button onClick={() => setPreview(!preview)}>{preview ? "Hide PDF" : "Show proposed PDF"}</Button>}
          {preview && <Suspense fallback={<p>Loading PDF…</p>}>
            <PdfView url={endpoint + "/preview?" + view?.binding} />
          </Suspense>}
          {proposal.preview && !proposal.saved && (
            <Button disabled={busy || !view?.binding} onClick={() => void perform(async () => {
              await request("POST", endpoint + "/save", { binding: view!.binding });
              return request<TailoringView>("GET", endpoint);
            })}>Save structure as a new version</Button>
          )}
          {proposal.saved && <div>
            <p><Link to={"/resumes/" + proposal.saved.version}>Open the new version</Link></p>
            {proposal.saved.wording_reviews.map((url, index) => <p key={url}><Link to={url}>Review suggested wording {index + 1}</Link></p>)}
          </div>}
        </>
      )}
    </Card>
  );
}
