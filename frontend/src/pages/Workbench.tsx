import { savedPosting } from "../opportunities/cardFormat";
import { PostingText } from "../opportunities/parts";
import { lazy, Suspense, useEffect, useState } from "react";
import { api, request, type FullApplication, type ReadinessIssue } from "../api";
import { versionLabel } from "../kit";

const PdfView = lazy(() => import("../PdfView"));

/** Where the package stands, from the same readiness result the final check uses. */
export interface Readiness {
  /** unscanned, needs_input, ready or confirmed; empty until the first answer. */
  state: string;
  issues: ReadinessIssue[];
}

export function useReadinessResult(applicationId: string, revision: unknown): Readiness {
  const [result, setResult] = useState<Readiness>({ state: "", issues: [] });
  useEffect(() => {
    let active = true;
    request<{ state?: string; issues?: ReadinessIssue[] }>("GET", `/api/applications/${encodeURIComponent(applicationId)}/drafting/readiness`)
      .then((value) => {
        if (active) setResult({ state: typeof value?.state === "string" ? value.state : "", issues: Array.isArray(value?.issues) ? value.issues : [] });
      }, () => undefined);
    return () => { active = false; };
  }, [applicationId, revision]);
  return result;
}

type Tab = "resume" | "posting";
/** Whether the window is wide enough to show the reference beside the work. */
export function useWide(query = "(min-width: 1400px)") {
  const read = () => typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  const [wide, setWide] = useState(read);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(query);
    const change = () => setWide(media.matches);
    media.addEventListener?.("change", change);
    return () => media.removeEventListener?.("change", change);
  }, [query]);
  return wide;
}

/** The résumé or the posting, beside the work. */
export function ReferencePane({ application }: { application: FullApplication }) {
  const [tab, setTab] = useState<Tab>("resume");
  const version = application.resume && !application.resume.deleted ? application.resume.version_id : null;
  return (
    <section className="reference-pane" aria-label="Reference">
      <div className="tabs" role="tablist" aria-label="Reference">
        {([["resume", "Résumé"], ["posting", "Posting"]] as [Tab, string][]).map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} className={`tab ${tab === key ? "active" : ""}`}
            onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>
      {tab === "resume" && (version ? (
        <Suspense fallback={<p className="muted">Loading PDF…</p>}>
          <p className="small muted">{versionLabel(application.resume?.label ?? "")}</p>
          <PdfView url={api.downloadUrl(version, "pdf")} />
        </Suspense>
      ) : <p className="muted">No résumé is linked yet.</p>)}
      {tab === "posting" && (application.posting
        ? <div className="prewrap small"><PostingText text={savedPosting(application.posting.text)} /></div>
        : <p className="muted">No posting text is saved.</p>)}
    </section>
  );
}
