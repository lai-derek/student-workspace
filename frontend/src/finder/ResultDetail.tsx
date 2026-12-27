import { Fragment, useState } from "react";
import { Link } from "react-router";
import { Button, ErrorNote } from "../kit";
import { shortPay } from "../opportunities/cardFormat";
import { notify } from "../notifications";
import { day } from "../opportunities/parts";
import { finder, openingLabels, type Answers, type FitItem, type Result, type SavedItem } from "./client";
import { useStartFromResults } from "./startApplication";
import { useFinder } from "./store";

const FIT_LABELS: Record<FitItem["status"], string> = {
  supported: "Supported",
  "missing-evidence": "No evidence yet",
  mismatch: "Conflict",
  unknown: "Unknown",
};

function External({ href, children }: { href: string | null | undefined; children: string }) {
  if (!href) return null;
  return (
    <a href={href} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  );
}

export function savedHref(item: SavedItem) {
  if (item.target.kind === "company" && item.links.outreach_id) {
    return `/opportunities?view=outreach&company=${encodeURIComponent(item.links.outreach_id)}`;
  }
  return `/opportunities?view=all&item=${encodeURIComponent(item.links.board_id ?? item.id)}`;
}

/** "- Design boards - Test them - Co" as "Design boards · Test them …", without the part that was cut. */
export function workLine(text: string | null | undefined): string | null {
  const parts = (text ?? "").split(/(?:^|\s)[-•*]\s+/).map((part) => part.trim()).filter(Boolean);
  if (parts.length < 2) {
    // A long excerpt is cut at a fixed length, often inside a word.
    const whole = text?.trim() ?? "";
    return whole.length > 200 && !/[.!?)]$/.test(whole) ? whole.replace(/\s+\S*$/, " …") : whole || null;
  }
  const cut = !/[.!?]$/.test(parts[parts.length - 1]);
  return parts.slice(0, cut ? -1 : undefined).join(" · ") + (cut ? " …" : "");
}

/** "summer-2027" as "Summer 2027". */
function termLabel(term: string | null | undefined): string | null {
  if (!term || term === "not-specified") return null;
  return term[0].toUpperCase() + term.slice(1).replace(/-/g, " ");
}

/** One result with its sources, the evidence it was matched on and the save actions. */
export default function ResultDetail({ result, actions = true }: { result: Result; actions?: boolean }) {
  const { runId } = useFinder();
  const starter = useStartFromResults(actions && result.kind === "role" ? runId : null, true);
  const links = starter.links[result.id];
  const [saved, setSaved] = useState<SavedItem | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const company = result.kind === "company";

  async function save() {
    if (!runId || busy) return;
    setBusy(true);
    setError(null);
    try {
      // Saving never asks for or makes a project idea; ideas come only from an explicit Assistant request.
      const answer = await finder.save(runId, result.id, null);
      setSaved(answer.item);
      notify(company ? "Company saved to Outreach." : "Opportunity saved.", { key: `finder-save-${result.id}`, href: savedHref(answer.item) });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function undo() {
    if (!saved) return;
    setBusy(true);
    try {
      const answer = await finder.undo(saved.id, saved.revision);
      setSaved(null);
      setNote(["Save undone.", ...answer.kept].join(" "));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function dismiss() {
    try {
      await finder.dismiss(result.id);
      setNote("Hidden from later searches.");
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (saved) return <SavedView item={saved} busy={busy} onUndo={() => void undo()} />;
  const fit = result.fit;
  return (
    <div className="finder-detail">
      <p className="small">
        <External href={result.official_url}>{company ? "Company's own site" : "Employer's posting"}</External>
        {result.source_url && result.source_url !== result.official_url && (
          <>
            {" · "}
            <External href={result.source_url}>Source</External>
          </>
        )}
        {result.observed_at && ` · Checked ${day(result.observed_at)}`}
        {result.opening !== "listed" && ` · ${openingLabels[result.opening]}`}
        {result.stale_since && (
          <span className="muted">
            {" · "}The latest read failed, so this is from the read on{" "}
            {day((result.last_success ?? result.stale_since))}
          </span>
        )}
      </p>
      <dl className="finder-facts small">
        {/* Only what the posting says; a list of "unknown" says nothing. */}
        {([
          ["Location", result.evidence.location.value],
          ["Work", workLine(result.evidence.work.value)],
          ["Company size", result.evidence.size.value],
          ["Term", company ? null : termLabel(result.term)],
          ["Pay", company ? null : result.pay?.text && shortPay(result.pay.text)],
          ["Deadline", company ? null : day(result.deadline)],
        ] as const).filter(([, value]) => value && value !== "unknown").map(([label, value]) => (
          <Fragment key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </Fragment>
        ))}
        {result.contact && (
          <>
            <dt>Public contact</dt>
            <dd>
              {result.contact.email} (<External href={result.contact.source}>where it's listed</External>)
            </dd>
          </>
        )}
      </dl>
      {fit?.answers && <WhyThisResult answers={fit.answers} />}
      {fit && (
        <details className="finder-requirements">
          <summary>{company ? "How it relates to your interests" : "Compare each requirement with your records"}</summary>
          <ul className="finder-fit plain">
            {fit.items.map((item, index) => (
              <li key={`${item.requirement}-${index}`} className={`fit-${item.status}`}>
                <strong>{FIT_LABELS[item.status]}</strong>
                {item.kind !== "relevance" && item.kind !== "interest" && ` · ${item.mandatory ? "Required" : "Preferred"}`}: {item.requirement}
                {item.profile_evidence && item.status === "supported" && (
                  <span className="muted"> · from {item.profile_evidence.title}</span>
                )}
              </li>
            ))}
          </ul>
          <p className="small muted">
            {company
              ? "This shows how the company relates to your interests, not whether you'd qualify for a job there."
              : "No evidence yet means your profile and projects don't show it, not that you can't do it."}
          </p>
        </details>
      )}
      {actions && (
        <div className="row">
          {!company && (
            <Button variant="primary" disabled={busy || starter.busy !== null} onClick={() => void starter.start(result)}>
              {links?.application_id ? "Open application" : starter.busy === result.id ? "Starting…" : "Start application"}
            </Button>
          )}
          <Button variant={company ? "primary" : undefined} disabled={busy || links?.saved} onClick={() => void save()}>
            {links?.saved ? "Saved" : company ? "Save company" : "Save opportunity"}
          </Button>
          <Button variant="ghost" disabled={busy} onClick={() => void dismiss()}>Not interested</Button>
        </div>
      )}
      {starter.tried === result.id && starter.error && starter.busy === null && (
        <div className="error-note" role="alert">
          <span>{starter.error}{links?.saved ? " The role is saved." : ""}</span>
          <Button size="small" onClick={() => void starter.start(result)}>Retry</Button>
        </div>
      )}
      {note && <p className="small" role="status">{note}</p>}
      <ErrorNote error={error} onClose={() => setError(null)} />
    </div>
  );
}

/** The first few, and how many more there are; the full list is one click away. */
function brief(items: string[], size = 3) {
  const more = items.length - size;
  return items.slice(0, size).map((item) => item.replace(/[.;\s]+$/, "")).join("; ") + (more > 0 ? `; and ${more} more.` : ".");
}

/** How the posting compares with what the student has shown. */
export function WhyThisResult({ answers }: { answers: Answers }) {
  const { confirmed, uncertain } = answers.disqualifiers;
  return (
    <dl className="finder-why small" aria-label="About this result">
      <dt>What matches your records</dt>
      <dd>
        {answers.matches.length === 0
          ? "None of its stated requirements is shown in your profile or approved projects yet."
          : brief(answers.matches.map((row) => row.requirement))}
      </dd>
      <dt>What could rule you out</dt>
      <dd>
        {confirmed.length === 0 && uncertain.length === 0 && "Nothing found."}
        {confirmed.length > 0 && <span className="block">Confirmed: {confirmed.map((row) => row.requirement).join("; ")}.</span>}
        {uncertain.length > 0 && (
          <span className="block">Not shown in your records: {brief(uncertain.map((row) => row.requirement))}</span>
        )}
      </dd>
      {answers.verified.reference_only && (
        <>
          <dt>Saved reference</dt>
          <dd>{answers.verified.statement}</dd>
        </>
      )}
    </dl>
  );
}

export function SavedView({ item, busy, onUndo }: { item: SavedItem; busy?: boolean; onUndo?: () => void }) {
  const company = item.target.kind === "company";
  return (
    <div className="finder-detail finder-saved" aria-label="Saved">
      <p>
        <strong>Saved.</strong> {company ? "The company is in Outreach." : "The role is in Opportunities."}
      </p>
      <dl className="finder-facts small">
        <dt>{company ? "Company" : "Role"}</dt>
        <dd>{item.target.title ? `${item.target.title} · ${item.target.employer}` : item.target.employer}</dd>
        <dt>Source</dt>
        <dd>
          <External href={item.target.source_url}>{item.target.source}</External>
          {item.target.observed_at && ` · read ${day(item.target.observed_at)}`}
        </dd>
        {item.idea.skill && (
          <>
            <dt>Skill</dt>
            <dd>{item.idea.skill}</dd>
          </>
        )}
        <dt>Project</dt>
        <dd>{item.idea.project_title || "Standalone"}</dd>
        {item.idea.experiment && (
          <>
            <dt>Next experiment</dt>
            <dd>{item.idea.experiment}{item.idea.validation && ` Check: ${item.idea.validation}`}</dd>
          </>
        )}
      </dl>
      <p className="small muted">{item.label}</p>
      <div className="row">
        <Link to={savedHref(item)}>{company ? "Open in Outreach" : "Open in Opportunities"}</Link>
        {onUndo && <Button size="small" variant="ghost" disabled={busy} onClick={onUndo}>Undo</Button>}
      </div>
    </div>
  );
}
