import { Fragment, useState, type ReactNode } from "react";
import type { Deadline } from "../api";
import { Button } from "../kit";
import { plain, reasonsAgainst, reasonsToFit, reliablePay, requirementLines, bulletLines, isHeading, roleExcerpt, thingsToCheck, workSummary } from "./cardFormat";
import type { Candidate, Overlap, Screening } from "./client";

/** Label and value rows. What isn't known is left out: a list of "Unknown" says nothing. */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  const known = rows.filter(([, value]) => value !== null && value !== undefined && value !== "" && value !== false && !(typeof value === "string" && /^unknown$/i.test(value)));
  if (!known.length) return null;
  return (
    <dl className="facts small">
      {known.map(([label, value]) => (
        <div key={label}>
          <dt className="muted">{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A stored date or time as a plain date. */
export function day(value: string | null | undefined): string | null {
  const date = value ? new Date(value.length === 10 ? value + "T12:00:00" : value) : null;
  if (!date || Number.isNaN(date.getTime())) return value ?? null;
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

/** A stored moment in the student's own time. */
export function moment(value: string | null | undefined): string | null {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return value ?? null;
  return `${day(value)}, ${date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}`;
}

/** A deadline, and whether anyone checked it. */
export function deadlineText(deadline: { date: string; source: string } | null | undefined, stated?: string | null): string | null {
  if (deadline) return day(deadline.date) + (deadline.source === "stated" ? " (from the posting)" : "");
  return stated ? `${day(stated)} (from the posting)` : null;
}

/** Where the student's plans overlap this opportunity, and whether a confirmed rule leaves it out. */
export function FitNotes({ item }: { item: { plan_overlaps?: Overlap[]; excluded_by?: { title: string } | null } }) {
  return (
    <>
      {item.plan_overlaps?.map((overlap) => (
        <span key={overlap.title + overlap.plan_dates} className="small warning-text">
          Overlaps your {overlap.status} plan: {overlap.title} ({overlap.plan_dates})
          {overlap.certain ? "" : "; dates are approximate or incomplete"}
        </span>
      ))}
      {item.excluded_by && (
        <span className="small warning-text">Not recommended under your rule: {item.excluded_by.title}</span>
      )}
    </>
  );
}

/** Only http(s) links are opened; collected text can contain anything. */
export function SafeLink({ href, children }: { href: string | null | undefined; children: ReactNode }) {
  if (!href || !/^https?:\/\/[^\s]+$/i.test(href)) return null;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

export function Sources({ rows }: { rows: { source_id?: string; url?: string; source_url?: string }[] }) {
  // One link a site: a role is often seen there more than once.
  const sites = new Map<string, string>();
  for (const row of rows ?? []) {
    const url = row.url ?? row.source_url ?? "";
    const host = /^https?:\/\/(?:www\.)?([^/\s?#]+)[^\s]*$/i.exec(url)?.[1];
    if (host && !sites.has(host)) sites.set(host, url);
  }
  if (!sites.size) return null;
  return (
    <p className="small">
      Found on{" "}
      {[...sites].map(([host, url], i) => (
        <Fragment key={host}>{i > 0 && ", "}<SafeLink href={url}>{host}</SafeLink></Fragment>
      ))}
    </p>
  );
}

/** What the student's own preferences say about a role: why it could fit, and what to check. */
export function ScreeningDetails({ screening }: { screening: Screening }) {
  const reasons = reasonsToFit(screening.reasons);
  const checks = [...new Set([...reasonsAgainst(screening.reasons), ...thingsToCheck(screening.questions)])];
  return (
    <>
      {reasons.length > 0 && (
        <>
          <h3>Why it could fit</h3>
          <ul className="small">{reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
        </>
      )}
      {checks.length > 0 && (
        <>
          <h3>Worth checking</h3>
          <ul className="small">{checks.map((check) => <li key={check}>{check}</li>)}</ul>
        </>
      )}
    </>
  );
}

/** Posting text with its headings in bold, so a long one can be skimmed. */
export function PostingText({ text }: { text: string }) {
  const lines = text.split("\n");
  return lines.map((line, i) => (
    <Fragment key={i}>
      {isHeading(line, lines[i + 1]) ? <strong className="posting-heading">{line}</strong> : line}
      {"\n"}
    </Fragment>
  ));
}

const SHOWN_CHARACTERS = 700;

/** Posting text, cut at a line or sentence when it is long, with the rest one press away. */
function LongText({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > SHOWN_CHARACTERS * 1.3;
  const head = text.slice(0, SHOWN_CHARACTERS);
  // "U.S. citizens" is not the end of a sentence.
  const sentence = [...head.matchAll(/(?<![A-Z]|\be\.g|\bi\.e)\. /g)].at(-1)?.index ?? -1;
  const end = Math.max(head.lastIndexOf("\n"), sentence + 1);
  const cut = end > SHOWN_CHARACTERS / 2 ? head.slice(0, end) : head.slice(0, head.lastIndexOf(" "));
  return (
    <>
      <p className="small prewrap"><PostingText text={long && !open ? cut.trimEnd() : text} /></p>
      {long && (
        <Button size="small" variant="ghost" onClick={() => setOpen(!open)}>{open ? "Show less" : "Show all"}</Button>
      )}
    </>
  );
}

export function SourceSays({ candidate }: { candidate: Candidate & { raw_compensation_text?: string | null } }) {
  const about = roleExcerpt(candidate.description_excerpt, candidate.requirements_text);
  // A line the requirements already have isn't said again below them.
  const flat = (text: string) => text.replace(/\s+/g, " ").trim().toLowerCase();
  const said = flat(`${candidate.requirements_text ?? ""}`);
  const fresh = (text: string | null | undefined) =>
    (text ?? "").split("\n").filter((line) => line.trim() && !said.includes(flat(line))).join("\n") || null;
  return (
    <>
      {about && (
        <>
          <h3>About the role</h3>
          <LongText text={plain(bulletLines(about))} />
        </>
      )}
      {candidate.requirements_text && (
        <>
          <h3>Requirements</h3>
          <LongText text={plain(requirementLines(candidate.requirements_text))} />
        </>
      )}
      <Facts
        rows={[
          ["Graduation", fresh(candidate.graduation_window_language)],
          ["Major", fresh(candidate.major_language)],
          // Only when the pay shown above couldn't be read from it.
          ["Pay, as posted", reliablePay(candidate.compensation_text) ? null : fresh(candidate.raw_compensation_text ?? candidate.compensation_text)],
        ]}
      />
    </>
  );
}

export function CardSummary({
  organization,
  location_text,
  compensation_text,
  deadline,
  work_summary,
  description_excerpt,
  requirements_text,
}: {
  organization?: string | null;
  location_text?: string | null;
  compensation_text?: string | null;
  deadline?: Deadline | null;
  work_summary?: string | null;
  description_excerpt?: string | null;
  requirements_text?: string | null;
}) {
  const pay = reliablePay(compensation_text);
  const work = workSummary({ work_summary, description_excerpt, requirements_text });
  const deadlineText = deadline ? `due ${day(deadline.date)}${deadline.source === "stated" ? " (unverified)" : ""}` : null;
  const meta = [organization || "Employer unknown", location_text, pay, deadlineText].filter(Boolean).join(" · ");
  return (
    <>
      <span className="muted small">{meta}</span>
      {work && <span className="small card-work">{work}</span>}
    </>
  );
}
