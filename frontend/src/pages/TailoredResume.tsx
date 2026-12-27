import { lazy, Suspense, useEffect, useState } from "react";
import { Link } from "react-router";
import { request } from "../api";
import { inlineWordingHref, resumePickerHref } from "../inlineLinks";
import { Badge, Button, ErrorNote, Field, Section, versionLabel } from "../kit";
import AppliedChanges, { type AppliedChange } from "./AppliedChanges";

const PdfView = lazy(() => import("../PdfView"));

interface BulletClaim {
  claim_id: string;
  how: "cited" | "inferred";
  project: string | null;
  text: string;
  caveats: string | null;
  scope: string | null;
  source: string | null;
  commit: string | null;
  changed: string[];
  notes: Record<string, string>;
}
interface BulletEvidence { bullet_id: string | null; text: string; claims: BulletClaim[] }

const NOTE_LABELS: Record<string, string> = {
  decisions: "Decisions you made",
  implementation: "What you built yourself",
  collaboration: "Who else worked on it",
  ai_assistance: "Where AI helped",
  interview: "How you'd explain it",
  do_not_claim: "What you must not claim",
};

/** The approved project claims behind each proposed bullet, with their pinned source and any later change. */
export function BulletEvidenceList({ rows }: { rows: BulletEvidence[] }) {
  if (rows.length === 0) return null;
  return (
    <details className="small">
      <summary>Evidence behind the bullets</summary>
      <p className="muted small">
        Cited means the draft named the claim; inferred means the bullet shares a figure with it but didn't name it. Your
        private notes appear here only, on this device.
      </p>
      <ul>
        {rows.map((row, index) => (
          <li key={row.bullet_id ?? index}>
            <p>{row.text}</p>
            <ul>
              {row.claims.map((claim) => (
                <li key={claim.claim_id}>
                  <Badge tone={claim.how === "cited" ? "ok" : "neutral"}>{claim.how === "cited" ? "Cited" : "Inferred match"}</Badge>{" "}
                  {claim.text}
                  {claim.project && <span className="muted"> · {claim.project}</span>}
                  {claim.caveats && claim.caveats !== "unknown" && <span className="muted"> · caveat: {claim.caveats}</span>}
                  {claim.source && (
                    <>
                      {" · "}
                      <a href={claim.source} target="_blank" rel="noreferrer noopener">
                        source{claim.commit ? ` at ${claim.commit.slice(0, 7)}` : ""}
                      </a>
                    </>
                  )}
                  {claim.changed.length > 0 && (
                    <p role="note">
                      <Badge tone="warning">Changed since</Badge> {claim.changed.join(" ")} The saved draft wasn't changed.
                    </p>
                  )}
                  {Object.keys(claim.notes).length > 0 && (
                    <details>
                      <summary>Your notes on this project (private)</summary>
                      <ul>
                        {Object.entries(claim.notes).map(([key, value]) => (
                          <li key={key}>{NOTE_LABELS[key] ?? key}: {value}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </details>
  );
}

interface TailoringView {
  starting_points: { id: string; label: string }[];
  binding: string | null;
  bullet_evidence?: BulletEvidence[];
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
    <Section id="tailoring" title="Tailor a résumé" note={proposal && !proposal.saved ? "A proposal is waiting" : undefined} done={!proposal || Boolean(proposal.saved)}>
      <ErrorNote error={error} />
      {view?.starting_points?.length ? (
        <>
          <Field label="Start from">
            <select value={starter} onChange={(event) => setStarter(event.target.value)}>
              <option value="">Let AI choose</option>
              {view.starting_points.map((item) => <option key={item.id} value={item.id}>{versionLabel(item.label)}</option>)}
            </select>
          </Field>
          <Button disabled={!model || busy} onClick={() => void perform(async () => {
            setPreview(false);
            return request<TailoringView>("POST", endpoint, { starting_point: starter || null });
          })}>{busy ? "Working…" : "Tailor with AI"}</Button>
        </>
      ) : (
        <p>
          <Link to={applicationId ? resumePickerHref(applicationId) : "/resumes"}>Choose a résumé</Link> to start from.
        </p>
      )}
      {proposal && (
        <>
          <p className="small muted">Started from {versionLabel(view?.starting_points?.find((item) => item.id === proposal.starting_point)?.label ?? "a pinned résumé")}
            {" · "}{proposal.checks.pages} {proposal.checks.pages === 1 ? "page" : "pages"}
            {" · "}{proposal.checks.coverage.covered} of {proposal.checks.coverage.covered + proposal.checks.coverage.missing} posting terms</p>
          {highlights.length > 0 && (
            <section aria-label="Key changes">
              <p><strong>Key changes</strong></p>
              <ul>{highlights.map((item, index) => <li key={index}>{item}</li>)}</ul>
            </section>
          )}
          {errors.length > 0 && (
            <section role="alert" aria-label="Blocking issues">
              <p><strong>This draft can’t be saved. Tailor again to get a new one.</strong></p>
              <ul>{errors.map((item, index) => <li key={index}>{item}</li>)}</ul>
            </section>
          )}
          <BulletEvidenceList rows={view?.bullet_evidence ?? []} />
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
            }}>Save as a new version</Button>
          )}
          {/* None of this blocks saving, so it stays folded. */}
          {warnings.length + findings.length > 0 && (
            <details className="small">
              <summary>Review comments ({warnings.length + findings.length})</summary>
              {warnings.length > 0 && <ul>{warnings.map((item, index) => <li key={index}>{item}</li>)}</ul>}
              {findings.map((finding, index) => (
                <section key={finding.id || index}>
                  <p><strong>{finding.reader === "audience" ? "As a recruiter" : "As a specialist"}</strong></p>
                  <blockquote>{finding.quote}</blockquote><p>{finding.comment}</p>
                </section>
              ))}
            </details>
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
            ) : null}
          </div>}
        </>
      )}
    </Section>
  );
}
