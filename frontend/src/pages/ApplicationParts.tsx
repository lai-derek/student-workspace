// The application page's files and submissions.
import { lazy, Suspense, useEffect, useState } from "react";
import { Link } from "react-router";
import { api, type AppFile, type FormMap, type FormMapField, type FullApplication, type Submission } from "../api";
import { updateAppDraft } from "../draftStore";
import { saveFile } from "../download";
import { Badge, Button, ErrorNote, Field, Section } from "../kit";
import { ResumePractice } from "./ResumePractice";

// Loaded only when a PDF is shown: pdf.js is large.
const PdfView = lazy(() => import("../PdfView"));

type Run = (action: () => Promise<FullApplication>) => Promise<boolean>;
const today = () => new Date().toLocaleDateString("en-CA");
const name = (path: string) => path.slice(path.lastIndexOf("/") + 1);
const REVIEWABLE = new Set(["pdf", "markdown", "text", "word"]);

function Preview({ application, file }: { application: FullApplication; file: AppFile }) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const id = application.application_id;
  useEffect(() => {
    if (file.kind !== "pdf") api.previewText(id, file.path).then((shown) => setText(shown.text), (e: Error) => setError(e.message));
  }, [id, file.path, file.kind]);
  if (file.kind === "pdf")
    return (
      <Suspense fallback={<p className="muted">Loading…</p>}>
        <PdfView url={api.previewUrl(id, file.path)} />
      </Suspense>
    );
  return (
    <>
      <ErrorNote error={error} />
      <div className="prewrap file-text">{text ?? "Loading…"}</div>
    </>
  );
}

export function CopyDebugContextButton({
  applicationId,
  size = "small",
}: {
  applicationId: string;
  size?: "normal" | "small";
}) {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [manualText, setManualText] = useState<string | null>(null);

  async function copyText(markdown: string): Promise<boolean> {
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(markdown);
        return true;
      } catch {
        // Fall through to execCommand fallback and explicit manual copy UI.
      }
    }
    try {
      const box = document.createElement("textarea");
      box.value = markdown;
      box.setAttribute("readonly", "true");
      box.style.position = "fixed";
      box.style.opacity = "0";
      document.body.appendChild(box);
      box.select();
      const copied = typeof document.execCommand === "function" && document.execCommand("copy");
      document.body.removeChild(box);
      return copied;
    } catch {
      return false;
    }
  }

  async function onCopy() {
    setBusy(true);
    setStatus(null);
    setError(null);
    setManualText(null);
    try {
      const report = await api.applicationDiagnosticsReport(applicationId);
      const copied = await copyText(report.markdown);
      if (copied) {
        setStatus(
          report.enabled || report.event_count > 0
            ? `Copied debug context to clipboard (${report.event_count} event(s)).`
            : "Copied application summary to clipboard (local diagnostics recording is off).",
        );
      } else {
        setError("Could not copy debug context to the clipboard automatically. Copy the text below manually.");
        setManualText(report.markdown);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not load debug context.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: "inline-flex", flexDirection: "column", gap: 6 }}>
      <div className="row">
        <Button size={size} disabled={busy} onClick={() => void onCopy()}>
          {busy ? "Preparing debug context…" : "Copy debug context"}
        </Button>
        {status && (
          <span className="small" role="status">
            {status}
          </span>
        )}
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {manualText !== null && (
        <div>
          <textarea
            readOnly
            aria-label="Debug context Markdown"
            rows={8}
            style={{ width: "100%", fontFamily: "monospace" }}
            value={manualText}
            onFocus={(event) => event.currentTarget.select()}
          />
        </div>
      )}
    </div>
  );
}

export function FilesCard({ application }: { application: FullApplication }) {
  const [shown, setShown] = useState<string | null>(null);
  const id = application.application_id;
  const resume = application.resume && !application.resume.deleted ? application.resume : null;
  return (
    // Folded on arrival: the files are reference, reached from the Files section link.
    <Section
      id="files"
      title="Drafts and files"
      note={`${application.files.length} file${application.files.length === 1 ? "" : "s"}`}
      done
    >
      {resume && (
        <p className="small">
          <Link
            to={`/applications/${id}/review?document=${encodeURIComponent(`studio:${resume.version_id}`)}`}
            onClick={() =>
              updateAppDraft(id, {
                lastStep: {
                  label: `Review ${resume.label}`,
                  to: `/applications/${id}/review?document=${encodeURIComponent(`studio:${resume.version_id}`)}`,
                },
              })
            }
          >
            Review the resume ({resume.label})
          </Link>
        </p>
      )}
      {application.files.length === 0 && <p className="muted small">No files yet.</p>}
      <ul className="small file-list">
        {application.files.map((file) => (
          <li key={file.path}>
            <div className="row">
              <span className="grow" style={{ overflowWrap: "anywhere" }}>
                {name(file.path)}{" "}
                {file.source !== "folder" && <Badge tone="neutral">agent {file.source === "drafts" ? "draft" : "revision"}</Badge>}
              </span>
              {["pdf", "markdown", "text"].includes(file.kind) && (
                <Button size="small" variant="ghost" onClick={() => setShown(shown === file.path ? null : file.path)}>
                  {shown === file.path ? "Hide" : "Preview"}
                </Button>
              )}
              {REVIEWABLE.has(file.kind) && (
                <Link
                  className="btn btn-ghost btn-small"
                  to={`/applications/${id}/review?document=${encodeURIComponent(file.path)}`}
                  onClick={() =>
                    updateAppDraft(id, {
                      lastStep: {
                        label: `Review ${name(file.path)}`,
                        to: `/applications/${id}/review?document=${encodeURIComponent(file.path)}`,
                      },
                    })
                  }
                >
                  Review
                </Link>
              )}
            </div>
            {shown === file.path && <Preview application={application} file={file} />}
          </li>
        ))}
      </ul>
    </Section>
  );
}

function SubmissionRecord({ application, submission, onAddCopy }: { application: FullApplication; submission: Submission; onAddCopy: (id: string) => void }) {
  const [error, setError] = useState<string | null>(null);
  const [practicing, setPracticing] = useState(false);
  const files = submission.files ?? [];
  const date = submission.submitted_on ?? submission.folder.slice(0, 10);
  const resumeLabel = submission.resume?.label || submission.resume?.file;
  const canReviewUnavailable = !resumeLabel && submission.problems.length > 0;
  return (
    <li className="submission">
      <div className="row">
        <b className="grow">
          {submission.method === "manual" ? "Submitted manually" : submission.method === "student"
            ? "Submitted by you in the browser" : submission.method === "automated" ? "Submitted by the app" : "Sent"}{" "}
          {date}
          {submission.corrects && <span className="muted"> · corrects {submission.corrects}</span>}
        </b>
        {submission.problems.length === 0 && files.length > 0 && <Badge tone="ok">copies unchanged</Badge>}
      </div>
      {submission.confirmation_source === "student" && (
        <div className="muted">Receipt confirmed by you. Saved values were checked before handover.</div>
      )}
      {submission.note && <div>{submission.note}</div>}
      {!submission.interrupted && (resumeLabel || canReviewUnavailable) && submission.submission_id && (
        <div className="toolbar submission-practice">
          {resumeLabel && <span className="muted">{resumeLabel}</span>}
          <Button
            size="small"
            aria-label={`${resumeLabel ? "Practice this résumé" : "Review practice notes"} · ${date} · ${resumeLabel ?? "Archive unavailable"} · ${submission.submission_id}`}
            onClick={() => setPracticing(true)}
          >
            {resumeLabel ? "Practice this résumé" : "Review practice notes"}
          </Button>
          {practicing && (
            <ResumePractice
              applicationId={application.application_id}
              submissionId={submission.submission_id}
              label={resumeLabel ?? "Archive unavailable"}
              date={date}
              notesOnly={!resumeLabel}
              onClose={() => setPracticing(false)}
            />
          )}
        </div>
      )}
      {!resumeLabel && files.length > 0 && <div className="muted">No résumé was identified in this submission.</div>}
      {submission.problems.map((problem) => (
        <div key={problem} role="alert" className="warning-text">
          {problem}
        </div>
      ))}
      {files.length === 0 && submission.submission_id ? (
        <div>
          No copy saved.{" "}
          <Button size="small" variant="ghost" onClick={() => onAddCopy(submission.submission_id!)}>
            Add a copy
          </Button>
        </div>
      ) : (
        <ul>
          {files.map((file) => (
            <li key={file.name}>
              <Button
                size="small"
                variant="ghost"
                onClick={() =>
                  saveFile(api.submissionFileUrl(application.application_id, submission.folder, file.name), file.name).catch((e: Error) =>
                    setError(e.message),
                  )
                }
              >
                {file.name}
              </Button>{" "}
              <span className="muted">from {file.from.startsWith("studio") ? "Studio" : file.from}</span>
            </li>
          ))}
        </ul>
      )}
      <ErrorNote error={error} onClose={() => setError(null)} />
    </li>
  );
}

export function SubmissionsCard({ application, run }: { application: FullApplication; run: Run }) {
  const id = application.application_id;
  const resume = application.resume && !application.resume.deleted ? application.resume : null;
  const [open, setOpen] = useState(false);
  const [corrects, setCorrects] = useState<string | null>(null);
  const [on, setOn] = useState(today());
  const [note, setNote] = useState("");
  const [useResume, setUseResume] = useState(Boolean(resume));
  const [files, setFiles] = useState<string[]>([]);
  const [answers, setAnswers] = useState([{ prompt: "", text: "" }]);
  const [elsewhere, setElsewhere] = useState("");
  const [lines, setLines] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pdfs = application.files.filter((file) => file.kind === "pdf");
  // Sent but nothing recorded: that asks for action, so the section stays open.
  const needsCopy =
    application.submissions.length === 0 && application.status !== "not-started" && application.status !== "in-progress";

  function start(correcting: string | null) {
    setCorrects(correcting);
    setOpen(true);
  }

  async function getLines() {
    setError(null);
    try {
      setLines((await api.extractedLines(id, elsewhere)).lines.join("\n"));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function record() {
    const sent = [...files, ...(elsewhere && !files.includes(elsewhere) ? [elsewhere] : [])];
    const saved = await run(() =>
      api.recordSubmission(id, {
        on: on || undefined,
        note: note.trim() || undefined,
        files: sent,
        answers: answers.filter((row) => row.text.trim()),
        version_id: useResume && resume ? resume.version_id : undefined,
        resume_file: elsewhere || undefined,
        resume_lines: elsewhere && lines !== null ? lines.split("\n") : undefined,
        corrects: corrects ?? undefined,
      }),
    );
    if (saved) {
      setOpen(false);
      setFiles([]);
      setNote("");
      setAnswers([{ prompt: "", text: "" }]);
      setElsewhere("");
      setLines(null);
    }
  }

  return (
    // The history is folded behind the Submissions link; recording one opens the section.
    <Section
      id="submissions"
      title="Submissions"
      note={application.submissions.length ? `${application.submissions.length} recorded` : "None recorded"}
      done={!open && !needsCopy}
    >
      {!open && (
        <div className="row" style={{ marginBottom: 8 }}>
          <Button size="small" variant="primary" onClick={() => start(null)}>Record submission</Button>
        </div>
      )}
      {open && (
        <div className="submission-form">
          <p className="small muted">
            A record is never edited; a correction is a new record. Nothing is sent from here.
          </p>
          {corrects && <p className="small">Adds a copy for the submission {corrects}.</p>}
          <div className="row">
            <Field label="Date sent">
              <input type="date" value={on} onChange={(e) => setOn(e.target.value)} />
            </Field>
            <Field label="Note (optional)">
              <input type="text" value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} />
            </Field>
          </div>
          {resume && (
            <label className="small">
              <input type="checkbox" checked={useResume} onChange={(e) => setUseResume(e.target.checked)} /> Resume PDF from{" "}
              {resume.label} (frozen now, with its structure)
            </label>
          )}
          {application.files.length > 0 && (
            <fieldset className="small">
              <legend>Files you sent</legend>
              {application.files.map((file) => (
                <label key={file.path} style={{ display: "block" }}>
                  <input
                    type="checkbox"
                    checked={files.includes(file.path)}
                    onChange={(e) => setFiles(e.target.checked ? [...files, file.path] : files.filter((path) => path !== file.path))}
                  />{" "}
                  {file.source === "folder" ? name(file.path) : file.path}
                </label>
              ))}
            </fieldset>
          )}
          {pdfs.length > 0 && (
            <div className="row">
              <Field label="Resume made elsewhere (optional)" hint="Its text is saved with it; correct the line breaks first.">
                <select value={elsewhere} onChange={(e) => { setElsewhere(e.target.value); setLines(null); }}>
                  <option value="">None</option>
                  {pdfs.map((file) => (
                    <option key={file.path} value={file.path}>
                      {name(file.path)}
                    </option>
                  ))}
                </select>
              </Field>
              {elsewhere && lines === null && (
                <Button size="small" onClick={getLines}>
                  Get its text
                </Button>
              )}
            </div>
          )}
          {lines !== null && (
            <Field label="Resume text, one line per line">
              <textarea value={lines} onChange={(e) => setLines(e.target.value)} style={{ minHeight: 160 }} />
            </Field>
          )}
          {answers.map((row, i) => (
            <div key={i} className="row">
              <Field label={`Question ${i + 1} (optional)`}>
                <input type="text" value={row.prompt} onChange={(e) => setAnswers(answers.map((a, j) => (j === i ? { ...a, prompt: e.target.value } : a)))} />
              </Field>
              <Field label="Answer you pasted">
                <textarea value={row.text} onChange={(e) => setAnswers(answers.map((a, j) => (j === i ? { ...a, text: e.target.value } : a)))} />
              </Field>
            </div>
          ))}
          <Button size="small" variant="ghost" onClick={() => setAnswers([...answers, { prompt: "", text: "" }])}>
            Add another answer
          </Button>
          <ErrorNote error={error} onClose={() => setError(null)} />
          <div className="row">
            <Button size="small" variant="primary" onClick={record}>
              Record submission
            </Button>
            <Button size="small" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {application.submissions.length === 0 ? (
        <p className="muted small">
          {application.status === "not-started" || application.status === "in-progress"
            ? "Nothing recorded yet."
            : "No copy saved. Record what you sent to keep a copy."}
        </p>
      ) : (
        <ul className="small submissions">
          {application.submissions.map((submission) => (
            <SubmissionRecord key={submission.folder} application={application} submission={submission} onAddCopy={start} />
          ))}
        </ul>
      )}
    </Section>
  );
}

const UPLOAD_KIND: Record<string, string> = {
  resume: "résumé",
  cover_letter: "cover letter",
  transcript: "transcript",
  portfolio: "portfolio",
  other: "file",
};

function fieldNotes(field: FormMapField): string {
  const notes: string[] = [];
  if (field.upload) notes.push(`Upload: ${UPLOAD_KIND[field.upload] ?? "file"}`);
  else if (field.consent) notes.push("Consent");
  else if (field.type === "checkbox_group") notes.push("Select all that apply");
  else if (field.type) notes.push(field.type.replace("select-one", "choice").replace("select-multiple", "choices"));
  if (field.options.length) notes.push(`Options: ${field.options.join(", ")}`);
  if (field.max_words) notes.push(`up to ${field.max_words} words`);
  if (field.max_length) notes.push(`up to ${field.max_length} characters`);
  return notes.join(" · ");
}

/** The form the scout mapped: its steps, and each field with whether it is required. */
export function FormMapCard({ application }: { application: FullApplication }) {
  const id = application.application_id;
  const [map, setMap] = useState<FormMap | null>(null);
  const [error, setError] = useState<string | null>(null);
  const stamp = application.preparation?.updated_at ?? "";
  useEffect(() => {
    let live = true;
    api.formMap(id).then(
      (view) => {
        if (live) setMap(view.map && Array.isArray(view.map.steps) ? view.map : null);
      },
      (e: Error) => {
        if (live) setError(e.message);
      },
    );
    return () => {
      live = false;
    };
  }, [id, stamp]);
  if (!map && !error) return null;
  return (
    <Section
      id="form-map"
      title="Application form"
      note={map ? `${map.steps.length} step${map.steps.length === 1 ? "" : "s"} read` : undefined}
      done={Boolean(map && !map.stopped && !error)}
    >
      <ErrorNote error={error} />
      {map && (
        <>
          <p className="small muted" style={{ overflowWrap: "anywhere" }}>
            Read from {map.form_url}
            {map.steps.length > 1 ? ` · ${map.steps.length} steps` : ""}
            {map.autofill?.offered
              ? map.autofill.uploaded
                ? ` · the site's autofill filled ${map.autofill.fields.length} field(s) from your résumé`
                : " · the site offers autofill from a résumé"
              : ""}
          </p>
          {map.stopped && <p className="small">{map.stopped.message}</p>}
          {map.steps.map((step) => (
            <section key={step.index} aria-label={`Step ${step.index}`}>
              <h3>
                {map.steps.length > 1 ? `Step ${step.index}` : "Fields"}
                {step.title ? `: ${step.title}` : ""}
              </h3>
              {step.reached_by && step.index > 1 && (
                <p className="small muted">Reached with “{step.reached_by.label}”.</p>
              )}
              <ul className="prep-steps">
                {step.fields.map((field, index) => (
                  <li key={`${field.label}-${index}`} className="prep-step">
                    <div className="row">
                      <span className="grow">
                        <strong>{field.label}</strong>
                      </span>
                      <Badge tone={field.required ? "warning" : "neutral"}>
                        {field.required ? "Required" : "Optional"}
                      </Badge>
                    </div>
                    <div className="small muted">{fieldNotes(field)}</div>
                    {field.description && <div className="small muted">{field.description}</div>}
                  </li>
                ))}
              </ul>
            </section>
          ))}
          {map.final_submit && (
            <p className="small muted">The last control is “{map.final_submit.label}”. The scout never presses it.</p>
          )}
        </>
      )}
    </Section>
  );
}
