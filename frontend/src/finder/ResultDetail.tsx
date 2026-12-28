import { Fragment, useState } from "react";
import { Link } from "react-router";
import { Button, ErrorNote } from "../kit";
import { shortPay } from "../opportunities/cardFormat";
import { notify } from "../notifications";
import { day } from "../opportunities/parts";
import { finder, openingLabels, type Fit, type FitItem, type Result, type SavedItem } from "./client";
import { useStartFromResults } from "./startApplication";
import { useFinder } from "./store";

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
          ["Work", /^\W*(requirements|qualifications)\b/i.test(result.evidence.work.value) ? null : workLine(result.evidence.work.value)],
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
      {result.fit && <WhatItAsks fit={result.fit} />}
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

/** What the posting asks for, in its words, and what conflicts with the search. The AI's reason is on the card. */
export function WhatItAsks({ fit }: { fit: Fit }) {
  const asks = fit.items.filter((item, index, all) => (item.kind === "requirement" || item.kind === "preferred")
    && item.status !== "unknown" && all.findIndex((other) => other.requirement === item.requirement) === index);
  const conflicts = fit.answers?.disqualifiers.confirmed ?? [];
  const reference = fit.answers?.verified.reference_only ? fit.answers.verified.statement : null;
  const line = (item: FitItem) => (
    <li key={item.requirement}>
      {item.requirement.replace(/[.;]\s*$/, "")}
      {!item.mandatory && !/\b(prefer|bonus|a plus|nice to have)/i.test(item.requirement) && <span className="muted"> (preferred)</span>}
    </li>
  );
  return (
    <div className="finder-asks small">
      {conflicts.length > 0 && (
        <>
          <strong>Conflicts with your search</strong>
          <ul>{conflicts.map((row) => <li key={row.requirement}>{row.requirement.replace(/[.;]\s*$/, "")}</li>)}</ul>
        </>
      )}
      {asks.length > 0 && (
        <>
          <strong>What it asks for</strong>
          {/* A page's perks and legal text follow its requirements, so the rest is left to the posting. */}
          <ul>{asks.slice(0, 8).map(line)}</ul>
          {asks.length > 8 && <p className="muted">The rest is in the posting.</p>}
        </>
      )}
      {reference && <p>{reference}</p>}
    </div>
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
