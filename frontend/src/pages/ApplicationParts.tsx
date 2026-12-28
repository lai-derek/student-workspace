// The application page's files and submissions.
import { lazy, Suspense, useEffect, useState } from "react";
import { Link } from "react-router";
import { api, type AppFile, type FullApplication, type Submission } from "../api";
import { saveFile } from "../download";
import { Badge, Button, Card, ErrorNote, Field, today, versionLabel } from "../kit";
import { day } from "../opportunities/parts";
import { ResumePractice } from "./ResumePractice";

// Loaded only when a PDF is shown: pdf.js is large.
const PdfView = lazy(() => import("../PdfView"));

type Run = (action: () => Promise<FullApplication>) => Promise<boolean>;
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
            ? `Copied debug context to clipboard (${report.event_count} ${report.event_count === 1 ? "event" : "events"}).`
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
          {busy ? "Copying…" : "Copy details for a bug report"}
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
  // The files the app keeps for itself beside a draft are not documents to read.
  const files = application.files.filter((file) => file.source === "folder" || REVIEWABLE.has(file.kind));
  return (
    <Card title="Files">
      <div id="files" tabIndex={-1} />
      {resume && (
        <p className="small">
          <Link
            to={`/applications/${id}/review?document=${encodeURIComponent(`studio:${resume.version_id}`)}`}
          >
            Review the résumé ({versionLabel(resume.label)})
          </Link>
        </p>
      )}
      {files.length === 0 && <p className="muted small">No files yet.</p>}
      <ul className="small file-list">
        {files.map((file) => (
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
                >
                  Review
                </Link>
              )}
            </div>
            {shown === file.path && <Preview application={application} file={file} />}
          </li>
        ))}
      </ul>
    </Card>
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
          {day(date)}
          {submission.corrects && <span className="muted"> · corrects {submission.corrects}</span>}
        </b>
      </div>
      {submission.note && <div>{submission.note}</div>}
      {!submission.interrupted && (resumeLabel || canReviewUnavailable) && submission.submission_id && (
        <div className="toolbar submission-practice">
          {resumeLabel && <span className="muted">{versionLabel(resumeLabel)}</span>}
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
          {/* The app's own records are kept with the copy; they aren't something the student sent. */}
          {files.filter((file) => ![submission.resume?.structure, "confirmed-package.json", "private-answers.bin"].includes(file.name)).map((file) => (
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
                {file.name === "answers.md" ? "Your answers" : file.name}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <ErrorNote error={error} onClose={() => setError(null)} />
    </li>
  );
}

/** `asked` opens the form each time it goes up. */
export function SubmissionsCard({ application, run, asked = 0 }: { application: FullApplication; run: Run; asked?: number }) {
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
  useEffect(() => {
    if (asked) setOpen(true);
  }, [asked]);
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
    <Card title="What you sent" actions={!open &&
      <Button size="small" onClick={() => start(null)}>Record something I sent myself</Button>}>
      <div id="submissions" tabIndex={-1} />
      {open && (
        <div className="submission-form">
          <p className="small muted">
            This only keeps a copy for you. Nothing is sent from here.
          </p>
          {corrects && <p className="small">Adds a copy for the submission {corrects}.</p>}
          <div className="row field-row">
            <Field label="Date sent">
              <input type="date" value={on} onChange={(e) => setOn(e.target.value)} />
            </Field>
            <Field label="Note (optional)">
              <input type="text" value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} />
            </Field>
          </div>
          {resume && (
            <label className="small">
              <input type="checkbox" checked={useResume} onChange={(e) => setUseResume(e.target.checked)} /> The résumé:{" "}
              {versionLabel(resume.label)}
            </label>
          )}
          {application.files.length > 0 && (
            <fieldset className="small plain-fieldset">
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
              <Field label="A résumé made elsewhere (optional)" hint="Its text is saved with it, so you can fix the line breaks.">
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
            <Field label="Résumé text">
              <textarea value={lines} onChange={(e) => setLines(e.target.value)} style={{ minHeight: 160 }} />
            </Field>
          )}
          <details>
          <summary>Add answers you gave</summary>
          {answers.map((row, i) => (
            <div key={i}>
              <Field label={`Question ${i + 1}`}>
                <input type="text" value={row.prompt} onChange={(e) => setAnswers(answers.map((a, j) => (j === i ? { ...a, prompt: e.target.value } : a)))} />
              </Field>
              <Field label="Your answer">
                <textarea value={row.text} onChange={(e) => setAnswers(answers.map((a, j) => (j === i ? { ...a, text: e.target.value } : a)))} />
              </Field>
            </div>
          ))}
          <Button size="small" variant="ghost" onClick={() => setAnswers([...answers, { prompt: "", text: "" }])}>
            Add another answer
          </Button>
          </details>
          <ErrorNote error={error} onClose={() => setError(null)} />
          <div className="row">
            <Button size="small" variant="primary" onClick={record}>
              Save what I sent
            </Button>
            <Button size="small" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {application.submissions.length === 0 ? !open && (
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
    </Card>
  );
}
