// Studio side panels for screening checks, earlier agent requests, and the header and skills.
import { useCallback, useEffect, useRef, useState } from "react";
import { moment } from "../opportunities/parts";
import { Link } from "react-router";
import { api, type Checks, type Contact, type HandoffRequest, type SkillLine, type Version } from "../api";
import { Badge, Button, ErrorNote, Field } from "../kit";
import type { Run } from "./Outline";

/** Whether software reads the PDF as written. What a role asks for is a question for the Assistant. */
export function ChecksPanel({ version, active = true }: { version: Version; active?: boolean }) {
  const [checks, setChecks] = useState<Checks | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const seqRef = useRef(0);

  const load = useCallback(() => {
    const seq = ++seqRef.current;
    setLoading(true);
    setError(null);
    api
      .checks(version.id)
      .then(
        (next) => {
          if (seq === seqRef.current) setChecks(next);
        },
        (e: Error) => {
          if (seq === seqRef.current) setError(e.message);
        },
      )
      .finally(() => {
        if (seq === seqRef.current) setLoading(false);
      });
  }, [version.id]);

  useEffect(() => {
    if (active) load();
  }, [active, load, version]);

  return (
    <div>
      <div className="row" style={{ marginBottom: 8 }}>
        <h3 className="grow" style={{ margin: 0 }}>Can software read it?</h3>
        <Button size="small" onClick={load} disabled={loading}>
          {loading ? "Checking…" : "Check again"}
        </Button>
      </div>
      <ErrorNote error={error && `Could not run the checks. ${error}`} />
      <ul className="findings">
        {checks?.parse.findings.map((f) => (
          <li key={f.code}>
            <Badge tone={f.level}>{f.level === "ok" ? "✓" : f.level === "error" ? "Fix" : "Check"}</Badge> {f.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

const requestStatus: Record<string, string> = {
  "awaiting-response": "Waiting for agent",
  "needs-input": "Agent needs input",
  "invalid-response": "Invalid response",
  drafted: "Ready to import",
};

/** Requests saved for an outside agent before the assistant was built in. They stay readable. */
export function EarlierRequests({ version }: { version: Version }) {
  const [requests, setRequests] = useState<HandoffRequest[] | null>(null);
  useEffect(() => {
    api.requests(version.id).then(setRequests, () => setRequests([]));
  }, [version.id]);
  if (!requests?.length) return null;
  return (
    <details className="small" style={{ marginTop: 16 }}>
      <summary>Earlier agent requests ({requests.length})</summary>
      {requests.map((r) => (
        <div className="row" key={r.request_id} style={{ padding: "4px 0" }}>
          <span className="grow">
            {r.section} <span className="muted">{moment(r.created_at)}</span>
          </span>
          <Badge tone={r.status === "drafted" ? "ok" : r.status.startsWith("invalid") ? "error" : "neutral"}>
            {requestStatus[r.status] ?? r.status}
          </Badge>
          {r.status === "drafted" && (
            <Link
              className="btn btn-secondary btn-small"
              to={`/review/wording?request=${encodeURIComponent(r.request_path)}&version=${encodeURIComponent(version.id)}`}
            >
              Review wording
            </Link>
          )}
        </div>
      ))}
    </details>
  );
}

export function HeaderPanel({ version, run }: { version: Version; run: Run }) {
  const [name, setName] = useState(version.header.name);
  const [contact, setContact] = useState<Contact[]>(version.header.contact);
  const [skills, setSkills] = useState<SkillLine[]>(version.skills);

  // Rows left empty are dropped.
  const header = { name: name.trim(), contact: contact.filter((c) => c.text.trim()) };
  const lines = skills.filter((s) => s.label.trim() && s.value.trim());
  const headerChanged = JSON.stringify(header) !== JSON.stringify(version.header);
  const skillsChanged = JSON.stringify(lines) !== JSON.stringify(version.skills);
  // A half-filled skills row isn't lost: Save waits until it's finished.
  const unfinished = skills.some((s) => !s.label.trim() !== !s.value.trim());

  async function save() {
    let saved = version;
    if (headerChanged) saved = await api.setHeader(version.id, header);
    if (skillsChanged) saved = await api.setSkills(version.id, lines);
    return saved;
  }

  const updateContact = (i: number, patch: Partial<Contact>) =>
    setContact(contact.map((c, j) => (j === i ? { ...c, ...patch } : c)));
  const updateSkill = (i: number, patch: Partial<SkillLine>) =>
    setSkills(skills.map((s, j) => (j === i ? { ...s, ...patch } : s)));

  return (
    <form onSubmit={(event) => event.preventDefault()}>
      <Field label="Name">
        <input type="text" value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <h3>Contact</h3>
      {contact.map((c, i) => (
        <div className="pair" key={i}>
          <input type="text" value={c.text} placeholder="Email, phone or website" onChange={(e) => updateContact(i, { text: e.target.value })} />
          <input
            type="text"
            value={c.url ?? ""}
            placeholder="Link (optional)"
            onChange={(e) => updateContact(i, { url: e.target.value || null })}
          />
          <Button size="small" variant="ghost" onClick={() => setContact(contact.filter((_, j) => j !== i))}>
            ×
          </Button>
        </div>
      ))}
      <Button size="small" onClick={() => setContact([...contact, { text: "", url: null }])}>
        + Contact item
      </Button>
      <h3 style={{ marginTop: 16 }}>Skills</h3>
      {skills.map((s, i) => (
        <div className="pair" key={i}>
          <input type="text" value={s.label} placeholder="Languages" style={{ maxWidth: 160 }} onChange={(e) => updateSkill(i, { label: e.target.value })} />
          <input type="text" value={s.value} placeholder="Python, C++, SQL" onChange={(e) => updateSkill(i, { value: e.target.value })} />
          <Button size="small" variant="ghost" onClick={() => setSkills(skills.filter((_, j) => j !== i))}>
            ×
          </Button>
        </div>
      ))}
      <Button size="small" onClick={() => setSkills([...skills, { label: "", value: "" }])}>
        + Skills line
      </Button>
      <div style={{ marginTop: 8 }}>
        <Button type="submit" variant="primary" disabled={!header.name || unfinished || !(headerChanged || skillsChanged)} onClick={() => run(save)}>
          Save
        </Button>
      </div>
    </form>
  );
}
