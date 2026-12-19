import { useEffect, useState } from "react";
import { Link } from "react-router";
import { Button, ErrorNote, Field } from "../kit";
import { notify } from "../notifications";
import { emptyIdea, finder, openingLabels, type FitItem, type Idea, type Result, type SavedItem } from "./client";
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

/** One result with its sources, the evidence it was matched on, the gap question and the save actions. */
export default function ResultDetail({ result }: { result: Result }) {
  const { runId } = useFinder();
  const [projects, setProjects] = useState<{ id: string; title: string }[] | null>(null);
  const [idea, setIdea] = useState<Idea>({ ...emptyIdea, skill: result.fit?.gap ?? "" });
  const [saved, setSaved] = useState<SavedItem | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const company = result.kind === "company";

  useEffect(() => {
    let live = true;
    finder.projects().then((list) => live && setProjects(list), () => live && setProjects([]));
    return () => {
      live = false;
    };
  }, []);

  const change = (next: Partial<Idea>) => setIdea((current) => ({ ...current, ...next, origin: next.origin ?? "manual" }));

  async function suggest() {
    if (!runId) return;
    setBusy(true);
    setError(null);
    setNote("");
    try {
      const answer = await finder.propose({
        run_id: runId,
        result_id: result.id,
        requirement: idea.skill || result.fit?.gap || "a skill this role asks for",
        project_id: idea.project_id,
      });
      if (answer.status === "proposed" && answer.idea) setIdea(answer.idea);
      else setNote(answer.message ?? "Write the experiment yourself.");
    } catch (e) {
      setError(`${(e as Error).message} You can write the experiment yourself.`);
    } finally {
      setBusy(false);
    }
  }

  async function save(withIdea: boolean) {
    if (!runId || busy) return;
    setBusy(true);
    setError(null);
    try {
      const answer = await finder.save(runId, result.id, withIdea ? idea : null);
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
        {result.observed_at && ` · Read ${result.observed_at.slice(0, 10)}`}
        {" · "}
        {openingLabels[result.opening]}
        {result.stale_since && (
          <span className="muted">
            {" · "}The latest read failed, so this is from the read on{" "}
            {(result.last_success ?? result.stale_since).slice(0, 10)}
          </span>
        )}
      </p>
      <dl className="finder-facts small">
        <dt>Location</dt>
        <dd>{result.evidence.location.value}</dd>
        <dt>Size</dt>
        <dd>{result.evidence.size.value}</dd>
        <dt>Work</dt>
        <dd>{result.evidence.work.value}</dd>
        {!company && (
          <>
            <dt>Term</dt>
            <dd>{result.term ?? "unknown"}</dd>
            <dt>Pay</dt>
            <dd>{result.pay ? result.pay.text : "unknown"}</dd>
            <dt>Deadline</dt>
            <dd>{result.deadline ?? "unknown"}</dd>
          </>
        )}
        {result.contact && (
          <>
            <dt>Public contact</dt>
            <dd>
              {result.contact.email} (<External href={result.contact.source}>where it's listed</External>)
            </dd>
          </>
        )}
      </dl>
      {fit && (
        <>
          <h4>How it matches what you've shown</h4>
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
        </>
      )}
      <fieldset className="finder-idea">
        <legend>Could I build that skill into a project I already have?</legend>
        <Field label="Skill">
          <input value={idea.skill} onChange={(e) => change({ skill: e.target.value })} />
        </Field>
        <Field label="Project">
          <select
            value={idea.project_id}
            onChange={(e) => {
              const project = projects?.find((item) => item.id === e.target.value);
              change({ project_id: project?.id ?? "", project_title: project?.title ?? "" });
            }}
          >
            <option value="">{projects?.length ? "A standalone experiment" : "No projects in your résumé library yet"}</option>
            {projects?.map((project) => (
              <option key={project.id} value={project.id}>{project.title}</option>
            ))}
          </select>
        </Field>
        <Button size="small" disabled={busy} onClick={() => void suggest()}>Suggest an experiment</Button>
        <Field label="Experiment">
          <textarea rows={3} value={idea.experiment} onChange={(e) => change({ experiment: e.target.value })} />
        </Field>
        <Field label="Deliverable">
          <input value={idea.deliverable} onChange={(e) => change({ deliverable: e.target.value })} />
        </Field>
        <Field label="How you'll check it">
          <input value={idea.validation} onChange={(e) => change({ validation: e.target.value })} />
        </Field>
        <Field label="Notes">
          <textarea rows={2} value={idea.notes} onChange={(e) => change({ notes: e.target.value })} />
        </Field>
        <p className="small muted">This is a plan. It isn't added to your résumé or profile as experience.</p>
      </fieldset>
      <div className="row">
        <Button variant="primary" disabled={busy || !idea.experiment.trim()} onClick={() => void save(true)}>
          {company ? "Save company and idea" : "Save opportunity and idea"}
        </Button>
        <Button disabled={busy} onClick={() => void save(false)}>
          {company ? "Save company only" : "Save opportunity only"}
        </Button>
        <Button variant="ghost" disabled={busy} onClick={() => void dismiss()}>Not interested</Button>
      </div>
      {note && <p className="small" role="status">{note}</p>}
      <ErrorNote error={error} onClose={() => setError(null)} />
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
          {item.target.observed_at && ` · read ${item.target.observed_at.slice(0, 10)}`}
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
