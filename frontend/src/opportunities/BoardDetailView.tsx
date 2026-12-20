import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api } from "../api";
import { Badge, Button, ConfirmWord, ErrorNote, Field, StatusBadge, words } from "../kit";
import { discovery, type BoardDetail, type Options, type PurgePlan } from "./client";
import { useOnSectionReturn } from "../sectionVisibility";
import { ForgetDetails, requestStatus } from "../pages/ApplicationPage";
import { useFolderChoice } from "../pages/Applications";
import { Facts, FitNotes, SafeLink, ScreeningDetails, Sources, SourceSays } from "./parts";

const ORIGINS: Record<string, string> = {
  "google-jobs": "Google job search",
  handshake: "Handshake",
  wellfound: "Wellfound",
  "work-at-a-startup": "YC Work at a Startup",
  other: "somewhere else",
};

const VIEW_LABELS: Record<string, string> = {
  recommended: "Recommended",
  active: "Saved",
  waiting: "Waiting",
  dismissed: "Dismissed",
  history: "History",
  explore: "Explore",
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

  const { start, dialog, error: startError, setError: setStartError } = useFolderChoice((application) =>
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
            {item.lane === "active" ? "Saved on your board (Saved)." : `Moved to ${locationLabel}.`}
          </span>
          {onOpenLocation && (
            <Button size="small" onClick={() => onOpenLocation(item.lane, item.opportunity_id)}>
              Open in {locationLabel}
            </Button>
          )}
        </div>
      )}
      <div className="row">
        <h2 className="grow">{item.title ?? "Untitled opportunity"}</h2>
        {aiRun && <Link to={`/assistant/runs/${aiRun}`}>
          {item.board_state === "active" ? "AI pick" : "AI deferral"} · View run
        </Link>}
        {item.added && <Badge tone="neutral">added by you</Badge>}
        <Badge tone="neutral">{item.lane}</Badge>
      </div>
      <p>{item.organization ?? <span className="muted">Unknown</span>}</p>
      <p className="muted small">{item.opportunity_id}</p>
      <ErrorNote error={error ?? startError} onClose={() => (setError(null), setStartError(null))} />
      {message && (
        <p className="small" role="status">
          {message}
        </p>
      )}
      <FitNotes item={item} />

      <h3>Application</h3>
      {item.application_error && <ErrorNote error={item.application_error} />}
      {dialog}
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

      <h3>Official page</h3>
      <p>
        {item.official_url ? (
          <SafeLink href={item.official_url}>Open official application / program page</SafeLink>
        ) : (
          <span className="muted">No verified official link recorded</span>
        )}
        <span className="muted small"> Destination reported by the reviewer. Check the page again before acting.</span>
      </p>
      <h3>Review-reported facts</h3>
      <Facts
        rows={[
          ["Reported availability", words(item.availability)],
          ["Exact deadline", item.exact_deadline],
          [
            "Source-stated deadline",
            item.deadline?.source === "stated" ? `${item.deadline.date} (unverified)` : item.snapshot?.stated_deadline,
          ],
          ["Reported eligibility", item.eligibility.conclusion],
          ["Board state", item.board_state && words(item.board_state)],
          ["Application status", words(item.application_status)],
          ["Last updated", item.updated_at],
        ]}
      />
      <h3>Evidence & provenance</h3>
      <Facts
        rows={[
          ["Reported official source type", item.review.verification?.source_kind],
          ["Official page checked (reported)", item.verified_facts.checked_at],
          ["Reviewer disposition", item.review.disposition],
          ["Collector route", item.routing_state],
          ["Review completed", item.review.reviewed_at],
          ["Eligibility basis", (item.eligibility.basis_codes ?? []).join(", ")],
          ["Official evidence note", evidence.notes_excerpt],
          ["Review reasons", (item.review.reason_codes ?? []).join(", ")],
        ]}
      />
      <p>
        <SafeLink href={item.canonical_url}>Open collected lead</SafeLink>
      </p>
      <h3>Collected from</h3>
      <Sources rows={item.provenance} />
      {item.snapshot && !item.added_text && (
        <details style={{ marginTop: 8 }}>
          <summary>View posting</summary>
          <SourceSays candidate={item.snapshot} />
        </details>
      )}
      {item.added && (
        <>
          <h3>Added by you</h3>
          <p className="small">
            {item.added.at.slice(0, 10)}, by {item.added.method === "collected" ? "choosing it in Explore" : item.added.method}.{" "}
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

      <h3>Your board</h3>
      <Facts
        rows={[
          ["Your status", item.user_status],
          ["Waiting reason", item.waiting.active ? item.waiting.reason : null],
          ["Waiting until", item.waiting.active ? item.waiting.until : null],
          ["Duplicate of", item.duplicate_of],
        ]}
      />
      <BoardActions item={item} options={options} run={run} />
      <Requests
        item={item}
        options={options}
        run={run}
        onMessage={setMessage}
      />
      <Forget item={item} onForgotten={onForgotten} />
    </section>
  );
}

function StartRow({ item, start }: { item: BoardDetail; start: ReturnType<typeof useFolderChoice>["start"] }) {
  const [on, setOn] = useState(() => new Date().toLocaleDateString("en-CA"));
  const blocked = Boolean(item.application_error);
  return (
    <div className="row" style={{ flexWrap: "wrap" }}>
      {item.application && <StatusBadge status={item.application.status} archived={item.application.archived} />}
      {item.application && <Link to={`/applications/${item.application.application_id}`}>{item.application.title}</Link>}
      <Button
        variant="primary"
        size="small"
        disabled={blocked}
        onClick={() => start((folder) => api.startApplication({ opportunity_id: item.opportunity_id, folder }))}
      >
        Start application
      </Button>
      <Button
        size="small"
        disabled={blocked}
        onClick={() =>
          start((folder) => api.startApplication({ opportunity_id: item.opportunity_id, folder, applied_on: on }))
        }
      >
        I already applied
      </Button>
      <label className="small">
        on <input type="date" value={on} onChange={(e) => setOn(e.target.value)} />
      </label>
    </div>
  );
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
    <div className="row">
      <Link className="btn btn-primary btn-small" to={`/applications/${id}`}>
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
              {words(value)}
            </option>
          ))}
        </select>
      </label>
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
  return (
    <>
      {hidden ? (
        <Button size="small" onClick={() => run(() => discovery.act(id, "restore"))}>
          Restore to board
        </Button>
      ) : (
        <>
          <div className="row">
            <Field label="Reason (optional)">
              <select value={code} onChange={(e) => setCode(e.target.value)}>
                <option value="">Choose a reason</option>
                {options.reason_codes.map((value) => (
                  <option key={value} value={value}>
                    {words(value)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Additional context (optional)">
              <input type="text" value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} placeholder="What informed your decision?" />
            </Field>
          </div>
          <div className="row">
            <Button size="small" onClick={() => mark("done")}>
              Done
            </Button>
            <Button size="small" onClick={() => mark("delete")}>
              Delete
            </Button>
          </div>
          <p className="small muted">
            Done removes this from active work. Delete dismisses it while retaining a rediscovery record. Neither changes
            an application.
          </p>
        </>
      )}
      {item.waiting.active ? (
        <Button size="small" onClick={() => run(() => discovery.act(id, "resume"))}>
          Resume
        </Button>
      ) : (
        <>
          <div className="row">
            <Field label="Wait reason">
              <input type="text" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Next application cycle" />
            </Field>
            <Field label="Until (optional)">
              <input type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
            </Field>
          </div>
          <Button
            size="small"
            disabled={!reason.trim()}
            onClick={() => run(() => discovery.act(id, "wait", { wait_reason: reason, wait_until: until || undefined }))}
          >
            Set waiting
          </Button>
        </>
      )}
    </>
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
      <h3 style={{ marginTop: 16 }}>Application preparation</h3>
      <p className="small muted">
        Create a request for your chosen agent. This creates a private request folder; it does not write a draft or
        submit anything.
      </p>
      <Field label="Artifact">
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          {options.artifact_types.map((value) => (
            <option key={value} value={value}>
              {words(value)}
            </option>
          ))}
        </select>
      </Field>
      <Field label="What should the agent prepare?">
        <textarea
          value={text}
          maxLength={5000}
          onChange={(e) => setText(e.target.value)}
          placeholder="Describe the artifact, target audience, and any constraints."
        />
      </Field>
      <Field label="Private source or knowledge paths (optional; one per line)">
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
      <h3 style={{ marginTop: 12 }}>Recent requests</h3>
      <ul className="small">
        {item.requests.length === 0 && <li>No requests yet.</li>}
        {item.requests.map((row) => (
          <li key={row.request_id}>
            <b>{words(row.artifact_type)}</b> · {row.created_at?.slice(0, 16).replace("T", " ")} <code>{row.path}</code>{" "}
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
      <summary>Forget Completely</summary>
      <ErrorNote error={error} />
      {plan && (
        <>
          <p className="small">
            This permanently removes the board record and its board history. It may be rediscovered later. Backups and
            older reports remain. It also removes:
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
            word="FORGET"
            label="Forget Completely"
            onConfirm={() => discovery.forget(id, "FORGET").then(onForgotten, (x: Error) => setError(x.message))}
          />
        </>
      )}
    </details>
  );
}
