import type { ReactNode } from "react";
import type { Deadline } from "../api";
import { words } from "../kit";
import { reliablePay, workSummary } from "./cardFormat";
import type { Candidate, Overlap, Screening } from "./client";

/** Label and value rows; a missing value is shown as Unknown, never left out. */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="facts small">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt className="muted">{label}</dt>
          <dd>{value === null || value === undefined || value === "" ? <span className="muted">Unknown</span> : value}</dd>
        </div>
      ))}
    </dl>
  );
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
  if (!rows?.length) return <p className="muted small">No collector provenance recorded.</p>;
  return (
    <ul className="small">
      {rows.map((row, i) => (
        <li key={i}>
          {row.source_id ?? "Unidentified source"} <SafeLink href={row.url ?? row.source_url}>Open source</SafeLink>
        </li>
      ))}
    </ul>
  );
}

export function ScreeningDetails({ screening, saved, research, reasons }: {
  screening: Screening;
  saved?: boolean;
  research?: string;
  reasons?: string[];
}) {
  return (
    <>
      <h3>Personal screening</h3>
      <Facts
        rows={[
          ["Screening result", words(screening.state)],
          ["Screening recorded", saved ? screening.screened_at : "Preview, not saved"],
          ["Screening method", screening.origin ?? "deterministic"],
          ["Opportunity focus", screening.focus.mode ?? "No stage preference"],
          ["Stage match", screening.focus.match],
          ["Official-page research", research],
        ]}
      />
      <p className="small">
        Screening interprets collected statements. It does not verify the official page or establish eligibility.
      </p>
      <ul className="small">
        {screening.reasons.length === 0 && <li>No positive match recorded.</li>}
        {screening.reasons.map((reason, i) => (
          <li key={i}>
            {reason.message} <span className="muted">{reason.evidence}</span>
          </li>
        ))}
      </ul>
      <h3>Unresolved questions</h3>
      <ul className="small">
        {screening.questions.length === 0 && (
          <li>No screening question recorded. Availability still needs official checking.</li>
        )}
        {screening.questions.map((question) => (
          <li key={question}>{question}</li>
        ))}
      </ul>
      {reasons && (
        <p className="small">Investigation: {reasons.map(words).join(", ") || "Findings carried forward"}</p>
      )}
    </>
  );
}

export function SourceSays({ candidate }: { candidate: Candidate & { raw_compensation_text?: string | null } }) {
  return (
    <>
      <h3>What the source says</h3>
      <p className="small prewrap">{candidate.description_excerpt || <span className="muted">Unknown</span>}</p>
      <h3>Captured requirements</h3>
      <p className="small prewrap">{candidate.requirements_text || <span className="muted">Unknown</span>}</p>
      <Facts
        rows={[
          ["Location", candidate.location_text],
          ["Graduation rule", candidate.graduation_window_language],
          ["Major language", candidate.major_language],
          ["Compensation", candidate.raw_compensation_text ?? candidate.compensation_text],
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
  const deadlineText = deadline ? `due ${deadline.date}${deadline.source === "stated" ? " (unverified)" : ""}` : null;
  const meta = [organization || "Employer unknown", location_text, pay, deadlineText].filter(Boolean).join(" · ");
  return (
    <>
      <span className="muted small">{meta}</span>
      {work && <span className="small card-work">{work}</span>}
    </>
  );
}
