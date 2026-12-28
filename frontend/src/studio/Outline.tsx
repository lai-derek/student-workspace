// The editable outline: sections, entries and bullets of one version, in page order.
import { useState } from "react";
import { api, type Bullet, type Entry, type Evidence, type ResumeSection, type Version } from "../api";
import { Badge, Button, Field, Menu } from "../kit";
import { formatted } from "../markup";
import MarkupEditor, { forgetLine, hasUnsavedLine } from "./MarkupEditor";
import ProjectEvidence from "./ProjectEvidence";

/** Saves a change and tells whether it was saved: a form closes only then, so nothing typed is lost. */
export type Run = (action: () => Promise<Version>) => Promise<boolean>;

interface Props {
  version: Version;
  selected: string | null;
  onSelect: (id: string | null) => void;
  run: Run;
  editingEntry: string | null;
  setEditingEntry: (id: string | null) => void;
}

const SECTIONS = [["Education", "education"], ["Experience", "experience"], ["Projects", "project"], ["Leadership", "leadership"]];

function Controls({
  onUp,
  onDown,
  hidden,
  onToggle,
  name,
  extra,
  children,
}: {
  onUp?: () => void;
  onDown?: () => void;
  hidden: boolean;
  onToggle: () => void;
  name: string;
  /** Less-used actions, last in the menu. */
  extra?: React.ReactNode;
  /** The row's main action. */
  children?: React.ReactNode;
}) {
  return (
    <span className="controls" onClick={(e) => e.stopPropagation()}>
      {children}
      <Menu label={`More for ${name}`}>
        <button type="button" onClick={onUp} disabled={!onUp}>Move up</button>
        <button type="button" onClick={onDown} disabled={!onDown}>Move down</button>
        <button type="button" onClick={onToggle}>{hidden ? "Show" : "Hide"}</button>
        {extra}
      </Menu>
    </span>
  );
}

export default function Outline(props: Props) {
  const { version, run } = props;
  const [adding, setAdding] = useState(false);
  // The name of a section that isn't one of the usual ones.
  const [title, setTitle] = useState<string | null>(null);
  const sections = version.sections;
  const add = (name: string, kind: string) => run(() => api.addSection(version.id, name, kind)).then((saved) => { if (saved) { setAdding(false); setTitle(null); } });

  return (
    <div>
      {sections.map((section, i) => (
        <SectionBlock
          key={section.id}
          {...props}
          section={section}
          onUp={i > 0 ? () => run(() => api.move(version.id, "section", section.id, i - 1)) : undefined}
          onDown={i < sections.length - 1 ? () => run(() => api.move(version.id, "section", section.id, i + 1)) : undefined}
        />
      ))}
      {adding || !sections.length ? (
        <div className="details">
          {title === null ? (
            <>
              <p>Which section do you want to add?</p>
              <div className="row">
                {SECTIONS.filter(([, kind]) => !sections.some((section) => section.kind === kind)).map(([name, kind]) => (
                  <Button key={kind} size="small" onClick={() => void add(name, kind)}>{name}</Button>
                ))}
                <Button size="small" onClick={() => setTitle("")}>Something else</Button>
                {adding && <Button size="small" variant="ghost" onClick={() => setAdding(false)}>Cancel</Button>}
              </div>
            </>
          ) : (
            <form onSubmit={(event) => { event.preventDefault(); if (title.trim()) void add(title.trim(), "other"); }}>
              <Field label="Section title">
                <input type="text" value={title} autoFocus onChange={(e) => setTitle(e.target.value)} placeholder="Awards" />
              </Field>
              <div className="row">
                <Button type="submit" variant="primary" size="small" disabled={!title.trim()}>Add section</Button>
                <Button size="small" onClick={() => setTitle(null)}>Cancel</Button>
              </div>
            </form>
          )}
        </div>
      ) : (
        <Button size="small" onClick={() => setAdding(true)}>
          + Section
        </Button>
      )}
    </div>
  );
}

function SectionBlock(props: Props & { section: ResumeSection; onUp?: () => void; onDown?: () => void }) {
  const { version, section, run } = props;
  const [adding, setAdding] = useState(false);
  return (
    <div className={`outline-section ${section.hidden ? "hidden-item" : ""}`}>
      <div className="outline-section-title">
        <span className="grow">{section.title}</span>
        <Controls
          onUp={props.onUp}
          onDown={props.onDown}
          hidden={section.hidden}
          onToggle={() => run(() => api.hide(version.id, "section", section.id, !section.hidden))}
          name={section.title}
        >
          <Button size="small" variant="ghost" onClick={() => setAdding(!adding)}>
            + Entry
          </Button>
        </Controls>
      </div>
      {adding && (
        <EntryForm
          title="New entry"
          kind={section.kind}
          entry={{ title: "", subtitle: "", location: "", dates: "", tech: "", details: "", note: "", url: null }}
          onCancel={() => setAdding(false)}
          onSave={(fields) =>
            run(() => api.addEntry(version.id, section.id, { ...fields, kind: section.kind })).then((saved) => { if (saved) setAdding(false); })
          }
        />
      )}
      {section.entries.map((entry, i) => (
        <EntryBlock
          key={entry.id}
          {...props}
          entry={entry}
          onUp={i > 0 ? () => run(() => api.move(version.id, "entry", entry.id, i - 1)) : undefined}
          onDown={
            i < section.entries.length - 1 ? () => run(() => api.move(version.id, "entry", entry.id, i + 1)) : undefined
          }
        />
      ))}
    </div>
  );
}

type EntryFields = Pick<Entry, "title" | "subtitle" | "location" | "dates" | "tech" | "details" | "note" | "url">;

/** What the first two lines of an entry are called in each kind of section. */
const NAMES: Record<string, [string, string]> = {
  education: ["School", "Degree"],
  experience: ["Role", "Organization"],
  leadership: ["Role", "Organization"],
  project: ["Project name", "Subtitle"],
};

function EntryForm({
  title,
  kind,
  entry,
  onSave,
  onCancel,
}: {
  title: string;
  kind: string;
  entry: EntryFields;
  onSave: (fields: EntryFields) => void;
  onCancel: () => void;
}) {
  const [fields, setFields] = useState<EntryFields>(entry);
  const set = (key: keyof EntryFields) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setFields({ ...fields, [key]: key === "url" && !e.target.value ? null : e.target.value });
  const [name, second] = NAMES[kind] ?? ["Title", "Subtitle"];
  return (
    <form className="details" onSubmit={(event) => event.preventDefault()}>
      <h3>{title}</h3>
      <Field label={name}>
        <input type="text" value={fields.title} autoFocus onChange={set("title")} />
      </Field>
      <div className="row">
        <Field label={second}>
          <input type="text" value={fields.subtitle} onChange={set("subtitle")} />
        </Field>
        <Field label="Dates">
          <input type="text" value={fields.dates} onChange={set("dates")} placeholder="2025 – Present" />
        </Field>
      </div>
      <div className="row">
        <Field label="Location">
          <input type="text" value={fields.location} onChange={set("location")} />
        </Field>
      </div>
      <details open={Boolean(entry.tech || entry.details || entry.note || entry.url) || undefined}>
        <summary className="small">More: technologies, a link, extra text</summary>
        <Field label="Technologies">
          <input type="text" value={fields.tech} onChange={set("tech")} />
        </Field>
        <Field label="Link (https://…)">
          <input type="text" value={fields.url ?? ""} onChange={set("url")} />
        </Field>
        <Field label="Details after the title" hint="Shown after a | on the title line">
          <input type="text" value={fields.details} onChange={set("details")} />
        </Field>
        <Field label="Extra line">
          <input type="text" value={fields.note} onChange={set("note")} />
        </Field>
      </details>
      <div className="row">
        <Button type="submit" variant="primary" size="small" disabled={!fields.title.trim()} onClick={() => onSave(fields)}>
          Save
        </Button>
        <Button size="small" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function EntryBlock(props: Props & { entry: Entry; onUp?: () => void; onDown?: () => void }) {
  const { version, entry, run, selected, onSelect, editingEntry, setEditingEntry } = props;
  const newLine = `${version.id}/${entry.id}/new`;
  const [adding, setAdding] = useState(() => hasUnsavedLine(newLine));
  const [evidence, setEvidence] = useState(false);
  const bullets = entry.bullets;
  return (
    <div className={`outline-entry ${entry.hidden ? "hidden-item" : ""}`}>
      <div
        className={`outline-entry-title ${selected === entry.id ? "selected" : ""}`}
        onClick={() => onSelect(entry.id)}
        data-entry={entry.id}
      >
        <span className="grow">
          {entry.title}
          {entry.dates && <span className="muted small"> · {entry.dates}</span>}
        </span>
        <Controls
          onUp={props.onUp}
          onDown={props.onDown}
          hidden={entry.hidden}
          onToggle={() => run(() => api.hide(version.id, "entry", entry.id, !entry.hidden))}
          name={entry.title}
          extra={entry.kind === "project" && (
            <button type="button" aria-expanded={evidence} onClick={() => setEvidence(!evidence)}>GitHub evidence</button>
          )}
        >
          <Button size="small" variant="ghost" onClick={() => setAdding(true)}>
            + Bullet
          </Button>
          <Button size="small" variant="ghost" onClick={() => setEditingEntry(entry.id)}>
            Edit
          </Button>
        </Controls>
      </div>
      {evidence && <ProjectEvidence projectId={entry.id} />}
      {editingEntry === entry.id && (
        <EntryForm
          title="Edit entry (changes every résumé that uses it)"
          kind={entry.kind}
          entry={entry}
          onCancel={() => setEditingEntry(null)}
          onSave={(fields) => run(() => api.updateEntry(version.id, entry.id, fields)).then((saved) => { if (saved) setEditingEntry(null); })}
        />
      )}
      {bullets.map((bullet, i) => (
        <BulletRow
          key={bullet.id}
          {...props}
          bullet={bullet}
          onUp={i > 0 ? () => run(() => api.move(version.id, "bullet", bullet.id, i - 1)) : undefined}
          onDown={i < bullets.length - 1 ? () => run(() => api.move(version.id, "bullet", bullet.id, i + 1)) : undefined}
        />
      ))}
      {adding && (
        <div className="details">
          <MarkupEditor
            initial=""
            draftKey={newLine}
            saveLabel="Add bullet"
            onCancel={() => setAdding(false)}
            onSave={(text) => run(() => api.addBullet(version.id, entry.id, text)).then((saved) => { if (saved) { forgetLine(newLine); setAdding(false); } })}
          />
        </div>
      )}
    </div>
  );
}

function BulletRow(props: Props & { bullet: Bullet; onUp?: () => void; onDown?: () => void }) {
  const { version, bullet, run, selected, onSelect } = props;
  const line = `${version.id}/${bullet.id}`;
  const [editing, setEditing] = useState(() => hasUnsavedLine(line));
  const isSelected = selected === bullet.id;
  return (
    <>
      <div
        className={`bullet ${isSelected ? "selected" : ""} ${bullet.hidden ? "hidden-item" : ""}`}
        data-bullet={bullet.id}
        onClick={() => onSelect(bullet.id)}
      >
        <span>•</span>
        {editing ? (
          <div className="grow" onClick={(e) => e.stopPropagation()}>
            <MarkupEditor
              initial={bullet.text}
              draftKey={line}
              onCancel={() => setEditing(false)}
              onSave={(text) => run(() => api.editBullet(version.id, bullet.id, text)).then((saved) => { if (saved) { forgetLine(line); setEditing(false); } })}
            />
          </div>
        ) : (
          <span className="bullet-text" onDoubleClick={() => setEditing(true)}>
            {bullet.raw_typst ? <code>{bullet.raw_typst}</code> : formatted(bullet.text)}{" "}
            {bullet.override_text && <span className="edited-mark">edited here</span>}
            {bullet.variants.length > 0 && <Badge tone="neutral">{bullet.variants.length} {bullet.variants.length === 1 ? "other wording" : "other wordings"}</Badge>}
          </span>
        )}
        {!editing && (
          <Controls
            onUp={props.onUp}
            onDown={props.onDown}
            hidden={bullet.hidden}
            onToggle={() => run(() => api.hide(version.id, "bullet", bullet.id, !bullet.hidden))}
            name="this bullet"
            extra={<button type="button" className="danger" onClick={() => run(() => api.removeBullet(version.id, bullet.id))}>Remove</button>}
          >
            <Button size="small" variant="ghost" onClick={() => setEditing(true)}>
              Edit
            </Button>
          </Controls>
        )}
      </div>
      {isSelected && !editing && <BulletDetails version={version} bullet={bullet} run={run} />}
    </>
  );
}

function BulletDetails({ version, bullet, run }: { version: Version; bullet: Bullet; run: Run }) {
  const [variantText, setVariantText] = useState("");
  const [allEvidence, setAllEvidence] = useState<Evidence[] | null>(null);
  const [raw, setRaw] = useState(bullet.raw_typst ?? "");
  const [showRaw, setShowRaw] = useState(Boolean(bullet.raw_typst));
  const linked = new Set(bullet.evidence.map((e) => e.id));

  async function link(noteId: string, linkIt: boolean) {
    await api.linkEvidence(noteId, "bullet", bullet.id, linkIt);
    await run(() => api.version(version.id));
  }

  return (
    <div className="details" onClick={(e) => e.stopPropagation()}>
      {bullet.override_text && (
        <div className="row small" style={{ marginBottom: 8 }}>
          <span className="grow muted">Edited for this version only. Other résumés keep the original wording.</span>
          <Button size="small" onClick={() => run(() => api.saveToLibrary(version.id, bullet.id))}>
            Use everywhere
          </Button>
          <Button size="small" onClick={() => run(() => api.editBullet(version.id, bullet.id, bullet.library_text))}>
            Undo edit
          </Button>
        </div>
      )}
      <details open={bullet.variants.length > 0 || Boolean(bullet.raw_typst)}>
      <summary className="small muted">Other wordings and evidence</summary>
      <h3>Other wordings</h3>
      {bullet.variants.map((variant) => (
        <div className="variant" key={variant.id}>
          <span className="grow">
            {formatted(variant.text)} {variant.source === "ai" && <Badge tone="neutral">AI</Badge>}
          </span>
          {bullet.variant_id === variant.id ? (
            <Button size="small" onClick={() => run(() => api.chooseVariant(version.id, bullet.id, null))}>
              Using · undo
            </Button>
          ) : (
            <Button size="small" onClick={() => run(() => api.chooseVariant(version.id, bullet.id, variant.id))}>
              Use
            </Button>
          )}
        </div>
      ))}
      <div className="row" style={{ marginTop: 6 }}>
        <input
          type="text"
          placeholder="Add an alternative wording"
          value={variantText}
          onChange={(e) => setVariantText(e.target.value)}
        />
        <Button
          size="small"
          disabled={!variantText.trim()}
          onClick={() => run(() => api.addVariant(version.id, bullet.id, variantText.trim())).then((saved) => { if (saved) setVariantText(""); })}
        >
          Add
        </Button>
      </div>

      <h3 style={{ marginTop: 12 }}>Evidence</h3>
      {bullet.evidence.length === 0 && null}
      {bullet.evidence.map((note) => (
        <div key={note.id} className="small" style={{ marginBottom: 6 }}>
          <strong>{note.title}</strong>{" "}
          <Button size="small" variant="ghost" onClick={() => link(note.id, false)}>
            Unlink
          </Button>
          <div className="muted" style={{ whiteSpace: "pre-wrap" }}>
            {note.body}
          </div>
        </div>
      ))}
      {allEvidence === null ? (
        <Button size="small" onClick={() => api.evidence().then(setAllEvidence)}>
          Link evidence…
        </Button>
      ) : (
        <select defaultValue="" onChange={(e) => e.target.value && link(e.target.value, true)}>
          <option value="">Choose an evidence note…</option>
          {allEvidence
            .filter((n) => !linked.has(n.id))
            .map((n) => (
              <option key={n.id} value={n.id}>
                {n.title}
              </option>
            ))}
        </select>
      )}

      <div className="row" style={{ marginTop: 12 }}>
        <Button size="small" variant="ghost" onClick={() => setShowRaw(!showRaw)}>
          {showRaw ? "Hide advanced" : "Advanced: raw Typst"}
        </Button>
      </div>
      {showRaw && (
        <div>
          <Field label="Raw Typst for this bullet" hint="Inserted as written. Leave empty to use the normal text.">
            <textarea value={raw} onChange={(e) => setRaw(e.target.value)} />
          </Field>
          <Button size="small" onClick={() => run(() => api.setRaw(version.id, bullet.id, raw.trim() || null))}>
            Apply
          </Button>
        </div>
      )}
      </details>
    </div>
  );
}
