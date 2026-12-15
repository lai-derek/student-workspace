// One application: status and deadline, next action, posting, resume, drafts and requests, submissions.
import { useCallback, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { api, type ForgetPlan, type FullApplication, type ResumeSummary, type Status } from "../api";
import { Badge, Button, Card, ConfirmWord, ErrorNote, Field, StatusBadge, words } from "../kit";
import { CopyDebugContextButton, FilesCard, SubmissionsCard } from "./ApplicationParts";

type Run = (action: () => Promise<FullApplication>) => Promise<boolean>;

const STATUSES: Status[] = ["not-started", "in-progress", "submitted", "interview", "offered", "rejected", "withdrawn"];
const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD in local time

export default function ApplicationPage() {
  const { applicationId = "" } = useParams();
  const navigate = useNavigate();
  const [application, setApplication] = useState<FullApplication | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setError(null);
    return api.application(applicationId).then(setApplication, (e: Error) => setError(e.message));
  }, [applicationId]);
  useEffect(() => {
    setApplication(null);
    void load();
  }, [load]);

  const run: Run = useCallback(async (action) => {
    setBusy(true);
    setError(null);
    try {
      setApplication(await action());
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  const { hash } = useLocation();
  useEffect(() => {
    if (application && hash === "#submissions") document.getElementById("submissions")?.scrollIntoView?.();
  }, [application, hash]);

  if (!application) {
    return (
      <>
        <ErrorNote error={error} />
        {error ? <Link to="/applications">Back to Applications</Link> : <p className="muted">Loading application…</p>}
      </>
    );
  }

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <h1 className="grow" style={{ margin: 0 }}>
          <Link to="/applications">Applications</Link> / {application.title}
        </h1>
        {busy && <span className="small muted" role="status">Saving…</span>}
        <StatusBadge status={application.status} archived={application.archived} />
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
      {application.notes.length > 0 && (
        <ul className="small" role="status">
          {application.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      <StatusCard key={`status-${application.updated_at}`} application={application} run={run} />
      <NextActionCard key={`next-${application.updated_at}`} application={application} run={run} />
      <PostingCard key={`posting-${application.updated_at}`} application={application} run={run} />
      <div className="row" style={{ marginBottom: 12 }}>
        <Link to={`/applications/${application.application_id}/drafting`}>Prepare application</Link>
        <CopyDebugContextButton applicationId={application.application_id} />
      </div>
      <ResumeCard application={application} run={run} />
      <FilesCard application={application} />
      <RequestsCard application={application} run={run} reload={load} />
      <div id="submissions">
        <SubmissionsCard key={`submissions-${application.updated_at}`} application={application} run={run} />
      </div>
      <ManageCard
        key={`manage-${application.updated_at}`}
        application={application}
        run={run}
        onForgotten={() => navigate("/applications")}
      />
    </>
  );
}

function StatusCard({ application, run }: { application: FullApplication; run: Run }) {
  const [status, setStatus] = useState<string>(application.status);
  const [on, setOn] = useState(today());
  const [interviewOn, setInterviewOn] = useState(application.interview_on ?? "");
  const [note, setNote] = useState("");
  const deadline = application.effective_deadline;
  const own = application.deadline?.source === "student" ? application.deadline : null;
  const [date, setDate] = useState(own?.date ?? "");
  const [time, setTime] = useState(own?.time ?? "");
  const [zone, setZone] = useState(own?.time_zone ?? Intl.DateTimeFormat().resolvedOptions().timeZone);
  const changed = status !== application.status || (status === "interview" && interviewOn !== (application.interview_on ?? ""));

  return (
    <Card title="Status and deadline">
      <div className="row">
        <Field label="Status">
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUSES.map((value) => (
              <option key={value} value={value}>
                {words(value)}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Date">
          <input type="date" value={on} onChange={(e) => setOn(e.target.value)} />
        </Field>
        {status === "interview" && (
          <Field label="Interview date (optional)">
            <input type="date" value={interviewOn} onChange={(e) => setInterviewOn(e.target.value)} />
          </Field>
        )}
        <Field label="Note (optional)">
          <input type="text" value={note} onChange={(e) => setNote(e.target.value)} />
        </Field>
      </div>
      <Button
        size="small"
        variant="primary"
        disabled={!changed && !note.trim()}
        onClick={() =>
          run(() =>
            api.setStatus(application.application_id, {
              status,
              on: on || undefined,
              interview_on: status === "interview" && interviewOn ? interviewOn : undefined,
              note: note.trim() || undefined,
            }),
          )
        }
      >
        Save status
      </Button>
      <details className="small" style={{ margin: "8px 0" }}>
        <summary>Status history</summary>
        <ul>
          {[...application.history].reverse().map((row, i) => (
            <li key={i}>
              {row.on}: {words(row.status)}
              {row.interview_on && `, interview on ${row.interview_on}`}
              {row.note && ` (${row.note})`}
            </li>
          ))}
        </ul>
      </details>
      <p>
        <b>Deadline:</b>{" "}
        {deadline ? (
          <>
            {[deadline.date, deadline.time, deadline.time_zone].filter(Boolean).join(" ")}{" "}
            <span className="muted">
              {{ student: "set by you", verified: "verified on the board", stated: "stated by the source, unverified" }[deadline.source]}
            </span>
          </>
        ) : (
          <span className="muted">none recorded</span>
        )}
      </p>
      <div className="row">
        <Field label="Your own deadline">
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
        <Field label="Time (optional)">
          <input type="time" value={time} onChange={(e) => setTime(e.target.value)} />
        </Field>
        <Field label="Time zone">
          <input type="text" value={zone} onChange={(e) => setZone(e.target.value)} />
        </Field>
      </div>
      <div className="row">
        <Button
          size="small"
          disabled={!date}
          onClick={() =>
            run(() =>
              api.setDetails(application.application_id, {
                deadline: { date, time: time || null, time_zone: zone.trim() || null },
              }),
            )
          }
        >
          Save deadline
        </Button>
        {own && (
          <Button size="small" variant="ghost" onClick={() => run(() => api.setDetails(application.application_id, { deadline: null }))}>
            Remove my deadline
          </Button>
        )}
      </div>
    </Card>
  );
}

function NextActionCard({ application, run }: { application: FullApplication; run: Run }) {
  const [text, setText] = useState(application.next_action?.text ?? "");
  const [date, setDate] = useState(application.next_action?.date ?? "");
  return (
    <Card title="Next action">
      {application.next_action ? (
        <p>
          <b>{application.next_action.text}</b>
          {application.next_action.date && ` by ${application.next_action.date}`}{" "}
          <span className="small muted">(yours; clear it to see the suggestion again)</span>
        </p>
      ) : (
        <p>
          <b>{application.suggested_action}</b> <span className="small muted">(suggested)</span>
        </p>
      )}
      <div className="row">
        <Field label="Your own next action">
          <input type="text" value={text} onChange={(e) => setText(e.target.value)} />
        </Field>
        <Field label="By (optional)">
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </Field>
      </div>
      <div className="row">
        <Button
          size="small"
          disabled={!text.trim()}
          onClick={() =>
            run(() => api.setDetails(application.application_id, { next_action: { text: text.trim(), date: date || null } }))
          }
        >
          Save next action
        </Button>
        {application.next_action && (
          <Button size="small" variant="ghost" onClick={() => run(() => api.setDetails(application.application_id, { next_action: null }))}>
            Clear
          </Button>
        )}
      </div>
    </Card>
  );
}

function PostingCard({ application, run }: { application: FullApplication; run: Run }) {
  const [text, setText] = useState(application.posting?.kind === "full" ? application.posting.text : "");
  const [editing, setEditing] = useState(false);
  const posting = application.posting;
  return (
    <Card
      title={
        <>
          Posting {posting && <Badge tone="neutral">{posting.kind === "excerpt" ? "excerpt" : "full text"}</Badge>}
        </>
      }
      actions={
        <Button size="small" onClick={() => setEditing(!editing)}>
          {editing ? "Cancel" : "Paste the full posting"}
        </Button>
      }
    >
      <p className="small muted">
        {application.link && (
          <>
            <a href={application.link} target="_blank" rel="noopener noreferrer">
              Open link
            </a>{" "}
            ·{" "}
          </>
        )}
        {posting ? `Copied ${posting.copied_at.slice(0, 10)}` : "No posting copied yet."}
      </p>
      {editing ? (
        <>
          <Field label="Posting text" hint="Replaces this application's one copy of the posting.">
            <textarea value={text} onChange={(e) => setText(e.target.value)} style={{ minHeight: 160 }} />
          </Field>
          <Button
            size="small"
            variant="primary"
            disabled={!text.trim()}
            onClick={() => run(() => api.setApplicationPosting(application.application_id, text))}
          >
            Save posting
          </Button>
        </>
      ) : (
        posting && <div style={{ whiteSpace: "pre-wrap", maxHeight: 260, overflow: "auto" }}>{posting.text}</div>
      )}
    </Card>
  );
}

function ResumeCard({ application, run }: { application: FullApplication; run: Run }) {
  const [resumes, setResumes] = useState<ResumeSummary[]>([]);
  const [choice, setChoice] = useState("");
  useEffect(() => {
    api.resumes().then(setResumes, () => setResumes([]));
  }, []);
  const resume = application.resume;
  const query = (copy?: string) =>
    `/resumes?application=${application.application_id}&name=${encodeURIComponent(application.title)}${copy ? `&copy=${copy}` : ""}`;
  return (
    <Card title="Resume">
      {resume ? (
        <p>
          {resume.deleted ? (
            <span role="alert">
              {resume.label} was deleted. Choose another resume. Copies already submitted are kept.
            </span>
          ) : (
            <Link to={`/resumes/${resume.version_id}`}>{resume.label}</Link>
          )}{" "}
          <Button size="small" variant="ghost" onClick={() => run(() => api.linkResume(application.application_id, null))}>
            Use none
          </Button>
        </p>
      ) : (
        <p className="muted">No resume linked.</p>
      )}
      <div className="row">
        <Field label="An existing version" hint="Reuse links that exact version. Copy makes a separate resume.">
          <select value={choice} onChange={(e) => setChoice(e.target.value)}>
            <option value="">Choose…</option>
            {resumes
              .filter((r) => !r.archived)
              .flatMap((r) =>
                r.versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    {r.name} · {v.name}
                    {v.used_by.length ? ` (used by ${v.used_by.length})` : ""}
                  </option>
                )),
              )}
          </select>
        </Field>
      </div>
      <div className="row">
        <Button size="small" disabled={!choice} onClick={() => run(() => api.linkResume(application.application_id, choice))}>
          Reuse
        </Button>
        {choice ? (
          <Link className="btn btn-secondary btn-small" to={query(choice)}>
            Copy
          </Link>
        ) : (
          <Button size="small" disabled>
            Copy
          </Button>
        )}
        <Link className="btn btn-secondary btn-small" to={query()}>
          New
        </Link>
      </div>
    </Card>
  );
}

export const requestStatus: Record<string, string> = {
  "awaiting-response": "Waiting for agent",
  "needs-input": "Agent needs input",
  "invalid-response": "Invalid response",
  drafted: "Answered",
};

const ARTIFACTS = ["resume", "cover-letter", "essay", "short-answer", "application-notes", "interview-prep", "other"];

function RequestsCard({ application, run, reload }: { application: FullApplication; run: Run; reload: () => void }) {
  const [kind, setKind] = useState("cover-letter");
  const [text, setText] = useState("");
  const [references, setReferences] = useState("");
  return (
    <Card title="Agent requests" actions={<Button size="small" onClick={reload}>Refresh</Button>}>
      <p className="small muted">
        Saves a request folder in <code>requests/</code>. Give its <code>HANDOFF.md</code> to your agent. Nothing is
        submitted.
      </p>
      <div className="row">
        <Field label="Kind">
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            {ARTIFACTS.map((value) => (
              <option key={value} value={value}>
                {words(value)}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field label="What should the agent prepare?">
        <textarea value={text} onChange={(e) => setText(e.target.value)} maxLength={5000} />
      </Field>
      <Field label="Source or knowledge files (optional, one per line)">
        <textarea value={references} onChange={(e) => setReferences(e.target.value)} placeholder="sources/example.md" />
      </Field>
      <Button
        size="small"
        variant="primary"
        disabled={!text.trim()}
        onClick={() =>
          run(() =>
            api.requestForApplication(application.application_id, {
              artifact_type: kind,
              request_text: text,
              references: references.split("\n").map((line) => line.trim()).filter(Boolean),
            }),
          ).then((saved) => {
            if (saved) setText("");
          })
        }
      >
        Save request
      </Button>
      {application.request_problems.map((problem) => (
        <ErrorNote key={problem.path} error={`${problem.path}: ${problem.error}`} />
      ))}
      <ul className="small">
        {application.requests.map((request) => (
          <li key={request.request_id}>
            {words(request.artifact_type)} · {request.created_at?.slice(0, 10)}{" "}
            <Badge tone={request.response_status === "drafted" ? "ok" : request.response_status === "invalid-response" ? "error" : "neutral"}>
              {requestStatus[request.response_status] ?? request.response_status}
            </Badge>{" "}
            <code>{request.path}</code>
            {request.response_errors.map((message) => (
              <div key={message}>{message}</div>
            ))}
            {request.artifacts.map((path) => (
              <div key={path}>
                <code>{path}</code>
              </div>
            ))}
            {request.response_status === "drafted" && request.target.kind === "studio-section" && (
              <Link
                to={`/review/wording?request=${encodeURIComponent(request.path)}${
                  typeof request.target.version_id === "string" ? `&version=${encodeURIComponent(request.target.version_id)}` : ""
                }`}
              >
                Review agent wording
              </Link>
            )}
            {request.target.kind === "document-review" && typeof request.target.document === "string" && (
              <Link
                to={`/applications/${application.application_id}/review?document=${encodeURIComponent(request.target.document)}&request=${encodeURIComponent(request.path)}`}
              >
                Review the agent's comments
              </Link>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function ForgetDetails({ plan }: { plan: ForgetPlan }) {
  return (
    <ul className="small">
      <li>
        <code>{plan.folder}</code> ({plan.files.length} files)
        {plan.submissions.map((name) => (
          <div key={name}>
            including submission <code>{name}</code>
          </div>
        ))}
      </li>
      {plan.requests.map((path) => (
        <li key={path}>
          <code>{path}</code>
        </li>
      ))}
      {plan.kept_requests.map((path) => (
        <li key={path}>
          <code>{path}</code> is kept: another application uses it too
        </li>
      ))}
      <li>Resumes and saved wording are kept{plan.resume_kept ? `, including ${plan.resume_kept}` : ""}.</li>
    </ul>
  );
}

function ManageCard({ application, run, onForgotten }: { application: FullApplication; run: Run; onForgotten: () => void }) {
  const [title, setTitle] = useState(application.title);
  const [link, setLink] = useState(application.link ?? "");
  const [opportunity, setOpportunity] = useState(application.opportunity_id ?? "");
  const [plan, setPlan] = useState<ForgetPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const id = application.application_id;

  return (
    <Card
      title="Details"
      actions={
        <Button size="small" onClick={() => run(() => api.archiveApplication(id, !application.archived))}>
          {application.archived ? "Unarchive" : "Archive"}
        </Button>
      }
    >
      <p className="small muted">
        Folder: <code>{application.path}</code>
      </p>
      <Field label="Title">
        <input type="text" value={title} onChange={(e) => setTitle(e.target.value)} />
      </Field>
      <Field label="Link">
        <input type="text" value={link} onChange={(e) => setLink(e.target.value)} />
      </Field>
      <Button size="small" disabled={!title.trim()} onClick={() => run(() => api.setDetails(id, { title, link: link.trim() || null }))}>
        Save details
      </Button>
      <Field label="Linked opportunity" hint="A board item's ID. Leave empty to unlink.">
        <input type="text" value={opportunity} onChange={(e) => setOpportunity(e.target.value)} />
      </Field>
      <Button size="small" onClick={() => run(() => api.linkOpportunity(id, opportunity.trim() || null))}>
        Save link
      </Button>{" "}
      {application.opportunity && (
        <Link to={`/opportunities?view=all&item=${application.opportunity.id}`}>{application.opportunity.title}</Link>
      )}
      <details
        style={{ marginTop: 12 }}
        onToggle={(e) => {
          if (e.currentTarget.open && !plan) api.forgetPreview(id).then(setPlan, (x: Error) => setError(x.message));
        }}
      >
        <summary>Forget Completely</summary>
        <ErrorNote error={error} />
        {plan && (
          <>
            <p className="small">This permanently removes:</p>
            <ForgetDetails plan={plan} />
            <ConfirmWord
              word="FORGET"
              label="Forget Completely"
              onConfirm={() => api.forgetApplication(id, "FORGET").then(onForgotten, (x: Error) => setError(x.message))}
            />
          </>
        )}
      </details>
    </Card>
  );
}
