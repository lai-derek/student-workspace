import { lazy, Suspense, useEffect, useState } from "react";
import { Link } from "react-router";
import { request } from "../api";
import { inlineWordingHref, resumePickerHref } from "../inlineLinks";
import { Badge, Button, ErrorNote, Field, Section } from "../kit";
import AppliedChanges, { type AppliedChange } from "./AppliedChanges";

const PdfView = lazy(() => import("../PdfView"));

interface TailoringView {
  starting_points: { id: string; label: string }[];
  binding: string | null;
  proposal: {
    starting_point: string;
    preview: boolean;
    reader_rounds: number;
    stop: string;
    plan: { questions?: string[]; highlights?: string[] };
    checks: {
      errors: string[];
      warnings?: string[];
      pages: number;
      coverage: { covered: number; missing: number };
    };
    findings: { id: string; reader: string; quote: string; comment: string }[];
    saved?: { version: string; wording_reviews?: string[]; applied?: AppliedChange[] };
  } | null;
}

export default function TailoredResume({ applicationId, endpoint, model, onSaved }: {
  applicationId?: string;
  endpoint: string;
  model: string;
  onSaved?: () => void;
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
  const errors = proposal?.checks?.errors ?? [];
  const warnings = proposal?.checks?.warnings ?? [];
  const highlights = proposal?.plan?.highlights ?? [];
  const questions = proposal?.plan?.questions ?? [];
  const findings = proposal?.findings ?? [];
  const wordingReviews = proposal?.saved?.wording_reviews ?? [];
  const canSave = Boolean(proposal?.preview && view?.binding && errors.length === 0);

  return (
    <Section id="tailoring" title="Tailor résumé" note={proposal?.saved ? "Saved as a new version" : undefined} done={!proposal || Boolean(proposal.saved)}>
      <ErrorNote error={error} />
      {view?.starting_points?.length ? (
        <>
          <Field label="Pinned starting point">
            <select value={starter} onChange={(event) => setStarter(event.target.value)}>
              <option value="">Suggest a starting point</option>
              {view.starting_points.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </Field>
          <Button disabled={!model || busy} onClick={() => void perform(async () => {
            setPreview(false);
            return request<TailoringView>("POST", endpoint, { starting_point: starter || null });
          })}>{busy ? "Working…" : "Build résumé proposal"}</Button>
        </>
      ) : (
        <p>
          Choose a pinned starting point in{" "}
          <Link to={applicationId ? resumePickerHref(applicationId) : "/resumes"}>Resumes</Link>.
        </p>
      )}
      {proposal && (
        <>
          <p>Starting point {view?.starting_points?.find((item) => item.id === proposal.starting_point)?.label ?? proposal.starting_point}</p>
          <p>{proposal.stop}. Reader rounds {proposal.reader_rounds}.</p>
          <p>Pages {proposal.checks.pages}. Posting terms covered {proposal.checks.coverage.covered}. Missing {proposal.checks.coverage.missing}.</p>
          {highlights.length > 0 && (
            <section aria-label="Key changes">
              <p><strong>Key changes</strong></p>
              <ul>{highlights.map((item, index) => <li key={index}>{item}</li>)}</ul>
            </section>
          )}
          {errors.length > 0 && (
            <section role="alert" aria-label="Blocking issues">
              <p><Badge tone="error">Blocked</Badge> <strong>Fix before saving</strong></p>
              <ul>{errors.map((item, index) => <li key={index}>{item}</li>)}</ul>
            </section>
          )}
          {warnings.length > 0 && (
            <section aria-label="Advisory warnings">
              <p>
                <Badge tone="warning">Advisory</Badge>{" "}
                <strong>{errors.length > 0 ? "Warnings" : "Warnings (save still allowed)"}</strong>
              </p>
              <ul>{warnings.map((item, index) => <li key={index}>{item}</li>)}</ul>
            </section>
          )}
          {findings.map((finding, index) => (
            <section key={finding.id || index}><p><strong>{finding.reader} reader</strong></p>
              <blockquote>{finding.quote}</blockquote><p>{finding.comment}</p></section>
          ))}
          {questions.length > 0 && (
            <section aria-label="Open questions">
              <p><strong>Questions</strong></p>
              <ul>{questions.map((item, index) => <li key={index}>{item}</li>)}</ul>
            </section>
          )}
          {proposal.preview && <Button onClick={() => setPreview(!preview)}>{preview ? "Hide PDF" : "Show proposed PDF"}</Button>}
          {preview && proposal.preview && <Suspense fallback={<p>Loading PDF…</p>}>
            <PdfView url={endpoint + "/preview?" + view?.binding} />
          </Suspense>}
          {proposal.preview && !proposal.saved && (
            <Button disabled={busy || !canSave} onClick={() => {
              if (!canSave || !view?.binding) return;
              void perform(async () => {
                await request("POST", endpoint + "/save", { binding: view.binding });
                onSaved?.();
                return request<TailoringView>("GET", endpoint);
              });
            }}>Save structure as a new version</Button>
          )}
          {proposal.saved?.applied && (
            <AppliedChanges endpoint={endpoint} version={proposal.saved.version} changes={proposal.saved.applied}
              onChanged={() => {
                void perform(() => request<TailoringView>("GET", endpoint));
                onSaved?.();
              }} />
          )}
          {proposal.saved && <div>
            {!proposal.saved.applied && <p><Link to={"/resumes/" + proposal.saved.version}>Open the new version</Link></p>}
            {wordingReviews.length > 0 ? (
              <section aria-label="Wording reviews">
                <p>
                  <Badge tone="neutral">Wording reviews</Badge>{" "}
                  Review or revisit suggested wording created with this version:
                </p>
                <ul>
                  {wordingReviews.map((url, index) => (
                    <li key={url}><Link to={applicationId ? inlineWordingHref(applicationId, url) : url}>Review suggested wording {index + 1}</Link></li>
                  ))}
                </ul>
              </section>
            ) : <p className="muted small">No wording reviews were created.</p>}
          </div>}
        </>
      )}
    </Section>
  );
}
