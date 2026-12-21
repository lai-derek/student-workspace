import { lazy, Suspense, useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router";
import { api, request, type FullApplication, type ReadinessIssue } from "../api";

const PdfView = lazy(() => import("../PdfView"));

/** Sticky links to the application page's sections, with what each still needs. */
const LINKS: { id: string; label: string; counts?: (issues: ReadinessIssue[]) => number }[] = [
  { id: "overview", label: "Overview" },
  { id: "prepare", label: "Answers", counts: (issues) => openQuestions(issues) },
  { id: "resume", label: "Résumé", counts: (issues) => issues.filter((row) => row.key === "resume_stale").length },
  { id: "attachments", label: "Documents", counts: (issues) => issues.filter((row) => row.severity === "blocking" && row.key.startsWith("file:")).length },
  { id: "confirm", label: "Confirm" },
  { id: "files", label: "Files" },
  { id: "submissions", label: "Submissions" },
  { id: "posting", label: "Posting" },
];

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

export function useReadiness(applicationId: string, revision: unknown) {
  return useReadinessResult(applicationId, revision).issues;
}

/** Questions on the form still waiting for an answer (the Answers link's count). */
export function openQuestions(issues: ReadinessIssue[]) {
  return issues.filter((row) => row.severity === "blocking" && row.key.startsWith("field:")).length;
}

/**
 * Section links: they scroll to the section in place (the page is never re-mounted) and show
 * how many items each section still needs from the student.
 */
export function WorkbenchNav({ issues }: { issues: ReadinessIssue[] }) {
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  return (
    <nav className="workbench-nav" aria-label="Application sections">
      {LINKS.map((link) => {
        const count = link.counts?.(issues) ?? 0;
        return (
          <a key={link.id} href={"#" + link.id} onClick={(event) => {
            event.preventDefault();
            // Changing only the hash keeps every section mounted and opens a folded one.
            navigate({ pathname, search, hash: link.id }, { replace: true });
            document.getElementById(link.id)?.scrollIntoView?.({ block: "start" });
          }}>
            {link.label}{count > 0 && <span className="badge badge-warning" aria-label={`${count} to do`}>{count}</span>}
          </a>
        );
      })}
    </nav>
  );
}

type Tab = "resume" | "posting" | "documents";
const TAB_FOR: Record<string, Tab> = { resume: "resume", prepare: "documents", attachments: "documents", posting: "posting" };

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

/**
 * The selected reference beside the work: the working résumé PDF, the posting or the documents.
 * It follows major section changes until the student picks a tab, then stays on their choice.
 */
export function ReferencePane({ application }: { application: FullApplication }) {
  const [tab, setTab] = useState<Tab>("resume");
  const [manual, setManual] = useState(false);
  useEffect(() => {
    if (manual || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      const top = entries.filter((entry) => entry.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
      const next = top && TAB_FOR[top.target.id];
      if (next) setTab(next);
    }, { rootMargin: "-20% 0px -60% 0px" });
    for (const id of Object.keys(TAB_FOR)) {
      const element = document.getElementById(id);
      if (element) observer.observe(element);
    }
    return () => observer.disconnect();
  }, [manual]);
  const version = application.resume && !application.resume.deleted ? application.resume.version_id : null;
  const pick = (next: Tab) => { setTab(next); setManual(true); };
  return (
    <section className="reference-pane" aria-label="Reference">
      <div className="tabs" role="tablist" aria-label="Reference">
        {([["resume", "Résumé"], ["posting", "Posting"], ["documents", "Documents"]] as [Tab, string][]).map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} className={`tab ${tab === key ? "active" : ""}`}
            onClick={() => pick(key)}>{label}</button>
        ))}
      </div>
      {tab === "resume" && (version ? (
        <Suspense fallback={<p className="muted">Loading PDF…</p>}>
          <p className="small muted">{application.resume?.label} · working version</p>
          <PdfView url={api.downloadUrl(version, "pdf")} />
        </Suspense>
      ) : <p className="muted">No résumé is linked yet.</p>)}
      {tab === "posting" && (application.posting
        ? <div className="prewrap small">{application.posting.text}</div>
        : <p className="muted">No posting text is saved.</p>)}
      {tab === "documents" && (application.files.length ? (
        <ul className="file-list small">{application.files.map((file) => <li key={file.path}>{file.path.split("/").pop()}</li>)}</ul>
      ) : <p className="muted">No documents in this application yet.</p>)}
    </section>
  );
}
