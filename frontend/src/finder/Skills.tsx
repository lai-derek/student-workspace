// Skills that recur in this search's roles or across recent searches, and the student's private
// list of skills to explore. With AI connected, the skill names come from the AI's reading of
// each posting, checked against its words; counting happens in the workspace.
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { Button, ErrorNote } from "../kit";
import { finder, type SkillCount, type SkillsSummary, type TrackedSkill } from "./client";

const EXCLUDED: Record<string, string> = {
  prospect: "companies without a posting",
  closed: "closed",
  stale: "from an earlier read",
  duplicate: "duplicates",
  "no-requirements": "no stated requirements",
};

let tracked: TrackedSkill[] | null = null;
const listeners = new Set<(list: TrackedSkill[]) => void>();
function setTracked(list: TrackedSkill[]) {
  tracked = list;
  listeners.forEach((listener) => listener(list));
}
export function resetSkillsForTests() {
  tracked = null;
  listeners.clear();
}

function useTracked(): [TrackedSkill[] | null, (list: TrackedSkill[]) => void] {
  const [list, setList] = useState<TrackedSkill[] | null>(tracked);
  useEffect(() => {
    listeners.add(setList);
    if (tracked === null) finder.trackedSkills().then(setTracked, () => setTracked([]));
    return () => {
      listeners.delete(setList);
    };
  }, []);
  return [list, setTracked];
}

export function SkillsInResults({ runId, viewing, onShowRoles }: { runId: string; viewing: number | null; onShowRoles: (ids: string[] | null) => void }) {
  const [summary, setSummary] = useState<SkillsSummary | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [scope, setScope] = useState<"run" | "recent">("run");
  const [list] = useTracked();

  useEffect(() => {
    const controller = new AbortController();
    const load = scope === "run" ? finder.runSkills(runId, viewing, controller.signal) : finder.recentSkills(controller.signal);
    load.then(setSummary, () => setSummary(null));
    return () => controller.abort();
  }, [runId, viewing, scope]);

  if (!summary?.excluded || summary.roles === 0) return null;
  const excluded = Object.entries(summary.excluded).filter(([, count]) => count > 0);

  async function track(entry: SkillCount) {
    setError(null);
    try {
      const item = await finder.trackSkill(entry.skill, entry.sources);
      setTracked([...(list ?? []).filter((row) => row.skill !== item.skill), item]);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <div className="finder-skills small" aria-label="Skills in these results">
      <h4>{scope === "run" ? "Skills in these results" : "Skills across your recent searches"}</h4>
      <div className="row" role="group" aria-label="Count skills in">
        <Button size="small" variant={scope === "run" ? "primary" : "ghost"} aria-pressed={scope === "run"} onClick={() => setScope("run")}>
          This search
        </Button>
        <Button size="small" variant={scope === "recent" ? "primary" : "ghost"} aria-pressed={scope === "recent"} onClick={() => setScope("recent")}>
          Recent searches
        </Button>
      </div>
      <p className="muted">
        {summary.usable} of {summary.roles} roles state their requirements.
        {summary.read_by_ai ? ` The AI read the skills of ${summary.read_by_ai}; the rest use a fixed list.` : ""}
        {excluded.length > 0 && ` Not counted: ${excluded.map(([key, count]) => `${count} ${EXCLUDED[key] ?? key}`).join(", ")}.`}{" "}
        {summary.scope}
      </p>
      {summary.note && <p>{summary.note}</p>}
      <ul className="plain">
        {summary.skills.map((entry) => {
          const isTracked = list?.some((row) => row.skill === entry.skill);
          return (
            <li key={entry.skill}>
              <button type="button" className="link" aria-expanded={open === entry.skill} onClick={() => setOpen(open === entry.skill ? null : entry.skill)}>
                {entry.skill} · {entry.roles} of {summary.usable} roles
              </button>
              {open === entry.skill && (
                <div className="finder-skill-detail">
                  <p>
                    Required in {entry.required}, preferred in {entry.preferred} of these {summary.usable} roles
                    {entry.mentioned ? `, and only mentioned in the description of ${entry.mentioned} more` : ""}.{" "}
                    {entry.profile_evidence
                      ? `Demonstrated: your ${entry.profile_evidence.title} mentions it.`
                      : "Not enough evidence yet: your profile and projects don't show it, which isn't the same as not having it."}
                  </p>
                  <ul className="plain">
                    {entry.sources.map((source) => (
                      <li key={source.role_id}>
                        {source.url ? (
                          <a href={source.url} target="_blank" rel="noreferrer noopener">
                            {source.title ?? "Role"}
                          </a>
                        ) : (
                          source.title
                        )}
                        {source.employer && ` · ${source.employer}`} · {source.level}
                        {source.observed_at && ` · read ${source.observed_at.slice(0, 10)}`}
                        {source.excerpt && <span className="muted"> · “{source.excerpt}”</span>}
                      </li>
                    ))}
                  </ul>
                  {(entry.if_developed ?? []).length > 0 && (
                    <details>
                      <summary>What if you developed it? (a comparison only)</summary>
                      <p className="muted">{summary.hypothetical_note}</p>
                      <ul className="plain">
                        {(entry.if_developed ?? []).map((row) => (
                          <li key={row.role_id}>
                            {row.title ?? "Role"} ({row.level}):{" "}
                            {!row.checked
                              ? "its other requirements weren't checked against your profile."
                              : row.blockers.length === 0 && row.other_missing_count === 0
                                ? "nothing else without evidence."
                                : [
                                    row.blockers.length > 0 && `still blocked by ${row.blockers.join(", ")}`,
                                    row.other_missing_count > 0 &&
                                      `${row.other_missing_count} other required ${row.other_missing_count === 1 ? "item has" : "items have"} no evidence yet (${row.other_missing.join("; ")})`,
                                  ]
                                    .filter(Boolean)
                                    .join("; ") + "."}
                            {row.unknown.length > 0 && <span className="muted"> Unknown: {row.unknown.join(", ")}.</span>}
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                  <div className="row">
                    {scope === "run" && (
                      <Button size="small" onClick={() => onShowRoles(entry.sources.filter((source) => source.level !== "mentioned").map((source) => source.role_id))}>
                        View related opportunities
                      </Button>
                    )}
                    <Button size="small" disabled={isTracked} onClick={() => void track(entry)}>
                      {isTracked ? "Tracked" : "Track skill"}
                    </Button>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      <ErrorNote error={error} onClose={() => setError(null)} />
    </div>
  );
}

export function SkillsToExplore() {
  const [list] = useTracked();
  const [error, setError] = useState<string | null>(null);
  if (!list || list.length === 0) return null;
  return (
    <details className="finder-manual" open>
      <summary>Skills to explore</summary>
      <p className="small muted">
        A private list. It isn't experience and doesn't change your ranking, profile or résumé. Want ideas for exploring
        one? <Link to="/assistant?ask=Suggest+project+ideas+for+the+skills+I+want+to+explore.">Ask the Assistant for project ideas</Link>.
      </p>
      <ul className="plain small">
        {list.map((item) => (
          <li key={item.skill}>
            <strong>{item.skill}</strong>
            {item.sources.length > 0 && (
              <span className="muted">
                {" · from "}
                {item.sources.map((source, index) => (
                  <span key={source.role_id}>
                    {index > 0 && ", "}
                    {source.url ? (
                      <a href={source.url} target="_blank" rel="noreferrer noopener">
                        {source.title ?? "a role"}
                      </a>
                    ) : (
                      source.title ?? "a role"
                    )}
                  </span>
                ))}
              </span>
            )}{" "}
            <Button
              size="small"
              variant="ghost"
              onClick={() => finder.untrackSkill(item.skill).then(setTracked, (e: Error) => setError(e.message))}
            >
              Remove
            </Button>
          </li>
        ))}
      </ul>
      <ErrorNote error={error} onClose={() => setError(null)} />
    </details>
  );
}
