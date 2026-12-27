import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../api";
import { Button, ConfirmWord, ErrorNote, Field, StatusBadge, sentence, words } from "../kit";
import { discovery, type BoardDetail, type Options, type PurgePlan } from "./client";
import { useOnSectionReturn } from "../sectionVisibility";
import { ForgetDetails, requestStatus } from "../pages/ApplicationPage";
import { useStart } from "../pages/Applications";
import { reliablePay } from "./cardFormat";
import { day, deadlineText, Facts, FitNotes, SafeLink, ScreeningDetails, Sources, SourceSays } from "./parts";

const ORIGINS: Record<string, string> = {
  "google-jobs": "Google job search",
  handshake: "Handshake",
  wellfound: "Wellfound",
  "work-at-a-startup": "YC Work at a Startup",
  other: "somewhere else",
};

const VIEW_LABELS: Record<string, string> = {
  recommended: "For you",
  active: "Saved",
  waiting: "Waiting",
  dismissed: "Dismissed",
  history: "Done",
  explore: "All roles",
};

export default function BoardDetailView({
  id,
  options,
  initialItem,
  currentView,
  onOpenLocation,
  onChanged,
  onForgotten,
}: {
  id: string;
  options: Options;
  initialItem?: BoardDetail | null;
  currentView?: string;
  onOpenLocation?: (location: string, id: string) => void;
  onChanged: () => void;
  onForgotten: () => void;
}) {
  const navigate = useNavigate();
  const [item, setItem] = useState<BoardDetail | null>(initialItem ?? null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => discovery.item(id).then(setItem, (e: Error) => setError(e.message)), [id]);
  useEffect(() => {
    if (initialItem && initialItem.opportunity_id === id) {
      setItem(initialItem);
      return;
    }
    let active = true;
    discovery.item(id).then(
      (next) => {
        if (active) setItem(next);
      },
      (e: Error) => {
        if (active) setError(e.message);
      },
    );
    return () => {
      active = false;
    };
  }, [id, initialItem]);
  useOnSectionReturn(() => void load());
  async function chooseDeadline(choice: "keep" | "use") {
    try {
      await discovery.resolveDeadline(id, choice);
      await load();
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const { start, error: startError, setError: setStartError } = useStart((application) =>
    navigate(`/applications/${application.application_id}`),
  );

  async function run(action: () => Promise<BoardDetail>) {
    setError(null);
    setMessage(null);
    try {
      setItem(await action());
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!item) return error ? <ErrorNote error={error} /> : <p className="muted">Loading opportunity…</p>;

  const evidence = item.review.official_evidence ?? {};
  const aiRun = item.review.custom?.assistant_run;
  const open = item.application?.open ? item.application : null;
  const movedElsewhere =
    currentView &&
    ["active", "waiting", "dismissed", "history", "recommended", "explore"].includes(currentView) &&
    item.lane !== currentView &&
    !(currentView === "recommended" && item.lane === "active" && !item.added && !item.application);
  const locationLabel = VIEW_LABELS[item.lane] ?? words(item.lane);

  return (
    <section aria-label="Opportunity detail">
      {movedElsewhere && (
        <div className="row small" role="status" style={{ marginBottom: 8 }}>
          <span>
            {item.lane === "active" ? "This is in Saved." : `Moved to ${locationLabel}.`}
          </span>
          {onOpenLocation && (
            <Button size="small" onClick={() => onOpenLocation(item.lane, item.opportunity_id)}>
              Open in {locationLabel}
            </Button>
          )}
        </div>
      )}
      <h2>{item.title ?? "Untitled opportunity"}</h2>
      <p>
        {item.organization ?? <span className="muted">Employer unknown</span>}
        {aiRun && <span className="small"> · <Link to={`/assistant/runs/${aiRun}`}>{item.board_state === "active" ? "Picked by AI" : "Set aside by AI"}</Link></span>}
      </p>
      <ErrorNote error={error ?? startError} onClose={() => (setError(null), setStartError(null))} />
      {message && (
        <p className="small" role="status">
          {message}
        </p>
      )}
      <FitNotes item={item} />

      {item.application_error && <ErrorNote error={item.application_error} />}
      {open ? (
        <ApplicationRow item={item} status={open.status} onSaved={() => load().then(onChanged)} onError={setError} options={options} />
      ) : (
        <StartRow item={item} start={start} />
      )}
      {item.earlier_applications.map((application) => (
        <p className="small" key={application.application_id}>
          Earlier: <Link to={`/applications/${application.application_id}`}>{application.title}</Link>{" "}
          <StatusBadge status={application.status} />
        </p>
      ))}

      <Facts
        rows={[
          ["Location", item.snapshot?.location_text],
          ["Pay", reliablePay(item.snapshot?.compensation_text)],
          ["Deadline", item.exact_deadline ? day(item.exact_deadline) : deadlineText(item.deadline, item.snapshot?.stated_deadline)],
          ["Availability", sentence(words(item.availability))],
          ["Eligibility", item.eligibility.conclusion && sentence(words(item.eligibility.conclusion))],
          ["Waiting until", item.waiting.active ? day(item.waiting.until) : null],
          ["Waiting for", item.waiting.active ? item.waiting.reason : null],
        ]}
      />
      {item.snapshot && !item.added_text && (
        <SourceSays candidate={item.snapshot} />
      )}
      {item.added && (
        <>
          <p className="small muted">
            Saved {day(item.added.at)}.{" "}
            {item.added.original && (
              <a href={discovery.originalUrl(item.opportunity_id)} target="_blank" rel="noopener noreferrer">
                Open what you saved
              </a>
            )}
          </p>
          {item.added_text && <p className="small prewrap">{item.added_text}</p>}
          {item.added.origins && item.added.origins.length > 0 && (
            <p className="small">Found on {item.added.origins.map((row) => ORIGINS[row.origin] ?? row.origin).join(", ")}.</p>
          )}
          {(item.added.notes_log ?? (item.added.notes ? [{ origin: null, text: item.added.notes, at: item.added.at }] : [])).map(
            (note) => (
              <p key={`${note.at}-${note.text}`} className="small prewrap">
                <span className="muted">Your note{note.origin ? ` (${ORIGINS[note.origin] ?? note.origin})` : ""}:</span> {note.text}
              </p>
            ),
          )}
          {item.added.deadline_conflict && (
            <div role="alert" className="small">
              <p>
                You saved two deadlines: {item.added.deadline_conflict.current} is shown, and{" "}
                {ORIGINS[item.added.deadline_conflict.origin] ?? item.added.deadline_conflict.origin} said{" "}
                {item.added.deadline_conflict.proposed}.
              </p>
              <Button size="small" onClick={() => void chooseDeadline("use")}>
                Use {item.added.deadline_conflict.proposed}
              </Button>{" "}
              <Button size="small" variant="ghost" onClick={() => void chooseDeadline("keep")}>
                Keep {item.added.deadline_conflict.current}
              </Button>
            </div>
          )}
          {item.screening && <ScreeningDetails screening={item.screening} />}
        </>
      )}

      <BoardActions item={item} options={options} run={run} />
      <details className="detail-more">
        <summary>More</summary>
        <Facts
          rows={[
            ["Official page checked", day(item.verified_facts.checked_at)],
            ["Evidence note", evidence.notes_excerpt],
            ["Duplicate of", item.duplicate_of],
            ["Updated", day(item.updated_at)],
          ]}
        />
        <Sources rows={item.provenance} />
        <Requests
          item={item}
          options={options}
          run={run}
          onMessage={setMessage}
        />
        <Forget item={item} onForgotten={onForgotten} />
      </details>
    </section>
  );
}

function StartRow({ item, start }: { item: BoardDetail; start: ReturnType<typeof useStart>["start"] }) {
  const [applied, setApplied] = useState(false);
  const [on, setOn] = useState(() => new Date().toLocaleDateString("en-CA"));
  const blocked = Boolean(item.application_error);
  return (
    <>
      <div className="row detail-actions">
        <Button
          variant="primary"
          disabled={blocked}
          onClick={() => start(() => api.startApplication({ opportunity_id: item.opportunity_id }))}
        >
          Start application
        </Button>
        <Button disabled={blocked} aria-expanded={applied} onClick={() => setApplied(!applied)}>I already applied</Button>
        <PostingLink item={item} />
      </div>
      {applied && (
        <form className="row" onSubmit={(event) => {
          event.preventDefault();
          void start(() => api.startApplication({ opportunity_id: item.opportunity_id, applied_on: on }));
        }}>
          <label>Applied on <input type="date" value={on} required autoFocus onChange={(e) => setOn(e.target.value)} /></label>
          <Button type="submit" size="small" variant="primary">Record it</Button>
        </form>
      )}
    </>
  );
}

function PostingLink({ item }: { item: BoardDetail }) {
  return <SafeLink href={item.official_url ?? item.canonical_url}>Open the posting</SafeLink>;
}

function ApplicationRow({
  item,
  status,
  options,
  onSaved,
  onError,
}: {
  item: BoardDetail;
  status: string;
  options: Options;
  onSaved: () => void;
  onError: (message: string) => void;
}) {
  const id = item.application!.application_id;
  return (
    <div className="row detail-actions">
      <Link className="btn btn-primary" to={`/applications/${id}`}>
        Open application
      </Link>
      <label className="small">
        Status{" "}
        <select
          value={status}
          style={{ width: "auto" }}
          onChange={(e) => api.setStatus(id, { status: e.target.value }).then(onSaved, (x: Error) => onError(x.message))}
        >
          {options.statuses.map((value) => (
            <option key={value} value={value}>
              {sentence(words(value))}
            </option>
          ))}
        </select>
      </label>
      <PostingLink item={item} />
    </div>
  );
}

type Run = (action: () => Promise<BoardDetail>) => Promise<void>;

function BoardActions({ item, options, run }: { item: BoardDetail; options: Options; run: Run }) {
  const [code, setCode] = useState("");
  const [text, setText] = useState("");
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const id = item.opportunity_id;
  const hidden = item.user_status === "done" || item.user_status === "delete";
  const mark = (action: string) =>
    run(() => discovery.act(id, action, { reason_code: code || undefined, reason_text: text.trim() || undefined }));
  if (hidden || item.waiting.active) {
    return (
      <div className="row detail-actions">
        {hidden && <Button onClick={() => run(() => discovery.act(id, "restore"))}>Move back to Saved</Button>}
        {item.waiting.active && <Button onClick={() => run(() => discovery.act(id, "resume"))}>Stop waiting</Button>}
      </div>
    );
  }
  return (
    <details className="detail-more">
      <summary>Dismiss, finish or wait</summary>
      <div className="row field-row">
        <Field label="Why (optional)">
          <select value={code} onChange={(e) => setCode(e.target.value)}>
            <option value="">No reason</option>
            {options.reason_codes.map((value) => (
              <option key={value} value={value}>
                {sentence(words(value))}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Note (optional)">
          <input type="text" value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} />
        </Field>
      </div>
      <div className="row">
        <Button size="small" onClick={() => mark("delete")}>Dismiss</Button>
        <Button size="small" onClick={() => mark("done")}>Mark done</Button>
      </div>
      <div className="row field-row">
        <Field label="Or wait for">
          <input type="text" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} placeholder="Next application cycle" />
        </Field>
        <Field label="Until (optional)">
          <input type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
        </Field>
        <Button
          disabled={!reason.trim()}
          onClick={() => run(() => discovery.act(id, "wait", { wait_reason: reason, wait_until: until || undefined }))}
        >
          Wait
        </Button>
      </div>
    </details>
  );
}

function Requests({
  item,
  options,
  run,
  onMessage,
}: {
  item: BoardDetail;
  options: Options;
  run: Run;
  onMessage: (message: string) => void;
}) {
  const [kind, setKind] = useState(options.artifact_types[0]);
  const [text, setText] = useState("");
  const [references, setReferences] = useState("");
  return (
    <>
      <h3 style={{ marginTop: 16 }}>Hand to an outside AI agent</h3>
      <p className="small muted">
        Writes a request folder for an agent such as Claude Code or Codex. Nothing is drafted or sent.
      </p>
      <Field label="Document">
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          {options.artifact_types.map((value) => (
            <option key={value} value={value}>
              {sentence(words(value))}
            </option>
          ))}
        </select>
      </Field>
      <Field label="What should it prepare?">
        <textarea
          value={text}
          maxLength={5000}
          onChange={(e) => setText(e.target.value)}
          />
      </Field>
      <Field label="Files to use (optional, one per line)">
        <textarea value={references} onChange={(e) => setReferences(e.target.value)} placeholder="sources/example.md" />
      </Field>
      <Button
        size="small"
        disabled={!text.trim()}
        onClick={() =>
          run(async () => {
            const created = await discovery.createRequest(item.opportunity_id, {
              artifact_type: kind,
              request_text: text,
              references: references.split("\n").map((line) => line.trim()).filter(Boolean),
            });
            setText("");
            // After run() has cleared the previous message.
            queueMicrotask(() =>
              onMessage(`Request created at ${created.request_path}. Open HANDOFF.md there with your agent.`),
            );
            return created.item;
          })
        }
      >
        Create request
      </Button>
      <ul className="small">
        {item.requests.map((row) => (
          <li key={row.request_id}>
            <b>{sentence(words(row.artifact_type))}</b> · {row.created_at?.slice(0, 16).replace("T", " ")} <code>{row.path}</code>{" "}
            {requestStatus[row.response_status] ?? row.response_status}
            {row.response_errors.map((message) => (
              <div key={message}>{message}</div>
            ))}
          </li>
        ))}
      </ul>
    </>
  );
}

function Forget({ item, onForgotten }: { item: BoardDetail; onForgotten: () => void }) {
  const [plan, setPlan] = useState<PurgePlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const id = item.opportunity_id;
  return (
    <details
      style={{ marginTop: 12 }}
      onToggle={(e) => {
        if (e.currentTarget.open) discovery.forgetPreview(id).then(setPlan, (x: Error) => setError(x.message));
      }}
    >
      <summary>Forget completely</summary>
      <ErrorNote error={error} />
      {plan && (
        <>
          <p className="small">
            This permanently removes the role and its history here. It can be found again later, and backups keep a copy.
            It also removes:
          </p>
          {plan.applications.map((application) => (
            <ForgetDetails key={application.folder} plan={application} />
          ))}
          <ul className="small">
            {[...plan.folders, ...plan.requests].map((path) => (
              <li key={path}>
                <code>{path}</code>
              </li>
            ))}
            {plan.applications.length + plan.folders.length + plan.requests.length === 0 && <li>No other files.</li>}
          </ul>
          <ConfirmWord
            word="DELETE"
            label="Forget completely"
            onConfirm={() => discovery.forget(id, "FORGET").then(onForgotten, (x: Error) => setError(x.message))}
          />
        </>
      )}
    </details>
  );
}
