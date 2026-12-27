// Adding a posting by link, text or image. Text and images are saved before anything else is asked.
import { useCallback, useEffect, useState, type ClipboardEvent, type FormEvent } from "react";
import { Button, Card, ErrorNote, Field, words } from "../kit";
import { request } from "../api";
import { discovery, type AddResult, type Draft, type Options } from "./client";
import FoundElsewhere from "./FoundElsewhere";

type Mode = "link" | "text" | "image";

export function base64(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

type Read = Partial<Record<"title" | "employer" | "location" | "deadline" | "posting_type", string>>;

async function readPosting(draft: Draft): Promise<Read> {
  let given: { text: string } | { image: string } = { text: draft.text ?? "" };
  if (draft.kind === "image") {
    const image = await fetch(discovery.draftOriginalUrl(draft.draft_id));
    given = { image: base64(new Uint8Array(await image.arrayBuffer())) };
  }
  const run = await request<{ output?: { fields?: Read } | null }>("POST", "/api/ai/runs", { kind: "posting", ...given });
  return run.output?.fields ?? {};
}

/** A stated deadline as the date input wants it; empty unless the posting gives the whole date. */
export function statedDay(text = ""): string {
  const iso = text.match(/\b\d{4}-\d{2}-\d{2}(?!\d)/);
  if (iso) return iso[0];
  const written = text.match(/\b[A-Za-z]{3,9}\.? \d{1,2}(?:st|nd|rd|th)?,? \d{4}\b|\b\d{1,2}\/\d{1,2}\/\d{4}\b/);
  const day = written ? new Date(written[0].replace(/(\d)(?:st|nd|rd|th)/, "$1")) : null;
  if (!day || Number.isNaN(day.getTime())) return "";
  return [day.getFullYear(), day.getMonth() + 1, day.getDate()].map((n) => String(n).padStart(2, "0")).join("-");
}

function typeOf(text = "", types: string[]): string {
  const said = text.toLowerCase().replace(/[^a-z]+/g, " ");
  return types.find((value) => value !== "unknown" && said.includes(value.replace(/[^a-z]+/g, " ").replace("internship", "intern"))) ?? "";
}

export default function AddPosting({ options, onAdded }: { options: Options | null; onAdded: (id: string) => void }) {
  const [mode, setMode] = useState<Mode>("link");
  const [link, setLink] = useState("");
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const [image, setImage] = useState<File | null>(null);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const loadDrafts = useCallback(() => discovery.drafts().then(setDrafts, () => setDrafts([])), []);
  useEffect(() => {
    void loadDrafts();
  }, [loadDrafts]);

  function finished(result: AddResult) {
    if (result.opportunity_id) onAdded(result.opportunity_id);
    else {
      setMode("text");
      setNotice(`This posting could not be read: ${result.reason}. Paste its text or add an image of it.`);
    }
  }

  /** The posting itself pasted where its link goes: put it in the text box instead. */
  function pasted(event: ClipboardEvent) {
    const given = event.clipboardData.getData("text").trim();
    if (mode !== "link" || !/\s/.test(given)) return;
    event.preventDefault();
    setText(given);
    setMode("text");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (mode === "link") finished(await discovery.addLink(link.trim(), name.trim() || undefined));
      else {
        const saved = await discovery.saveOriginal({
          link: link.trim() || undefined,
          ...(mode === "text" ? { text } : { image_base64: base64(new Uint8Array(await image!.arrayBuffer())) }),
        });
        setDraft(saved);
        await loadDrafts();
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Add a posting">
      <ErrorNote error={error} onClose={() => setError(null)} />
      {notice && (
        <p className="small" role="status">
          {notice}
        </p>
      )}
      {draft ? (
        <DraftForm
          draft={draft}
          options={options}
          initialName={name}
          onDone={finished}
          onError={setError}
          onClose={() => {
            setDraft(null);
            void loadDrafts();
          }}
        />
      ) : (
        <form onSubmit={submit}>
          <p className="small muted">
            If the site needs a sign-in, paste the text or add a screenshot instead.
          </p>
          <div className="tabs" role="tablist" aria-label="How to add it">
            {(["link", "text", "image"] as const).map((value) => (
              <button key={value} type="button" role="tab" aria-selected={mode === value} className={`tab ${mode === value ? "active" : ""}`} onClick={() => setMode(value)}>
                {value === "link" ? "Link" : value === "text" ? "Text" : "Image"}
              </button>
            ))}
          </div>
          <Field label={mode === "link" ? "Link" : "Link (optional)"}>
            <input type="text" value={link} autoFocus onChange={(e) => setLink(e.target.value)} onPaste={pasted} placeholder="https://" required={mode === "link"} />
          </Field>
          {mode === "link" && (
            <Field label="Name (optional)" hint="Leave empty to use the name on the page.">
              <input type="text" value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
          )}
          {mode === "text" && (
            <Field label="Posting text">
              <textarea value={text} onChange={(e) => setText(e.target.value)} style={{ minHeight: 140 }} required />
            </Field>
          )}
          {mode === "image" && (
            <Field label="Image (PNG, JPEG, WebP or GIF)">
              <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" required onChange={(e) => setImage(e.target.files?.[0] ?? null)} />
            </Field>
          )}
          <Button type="submit" variant="primary" disabled={busy || (mode === "image" && !image)}>
            {busy ? "Saving…" : mode === "link" ? "Add posting" : "Read the posting"}
          </Button>
        </form>
      )}
      {!draft && (
        <FoundElsewhere
          onAdded={(result) => {
            if (result.status === "existing") setNotice(`Already on your board; also found on ${result.origins?.join(", ")}.`);
            finished(result);
          }}
          onError={setError}
        />
      )}
      {!draft && drafts.length > 0 && (
        <>
          <h3 style={{ marginTop: 16 }}>Saved, not finished</h3>
          {drafts.map((row) => (
            <div className="row small" key={row.draft_id}>
              <span className="grow">
                {row.kind === "text" ? row.text?.slice(0, 80) : "Image"}
              </span>
              <Button size="small" onClick={() => setDraft(row)}>
                Continue
              </Button>
              <Button
                size="small"
                variant="danger"
                onClick={() => {
                  if (window.confirm("Discard this saved original?"))
                    discovery.discardDraft(row.draft_id).then(loadDrafts, (e: Error) => setError(e.message));
                }}
              >
                Discard
              </Button>
            </div>
          ))}
        </>
      )}
    </Card>
  );
}

function DraftForm({
  draft,
  options,
  initialName,
  onDone,
  onError,
  onClose,
}: {
  draft: Draft;
  options: Options | null;
  initialName: string;
  onDone: (result: AddResult) => void;
  onError: (message: string) => void;
  onClose: () => void;
}) {
  const [fields, setFields] = useState({
    name: initialName,
    organization: "",
    location: "",
    deadline: "",
    deadline_time_zone: "",
    engagement_type: "",
    link: draft.link ?? "",
  });
  const [reading, setReading] = useState(true);
  const set = (key: keyof typeof fields) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setFields({ ...fields, [key]: e.target.value });

  // AI reads the saved posting and fills the empty fields. Without a connection the student fills them.
  const types = options?.engagement_types;
  useEffect(() => {
    let open = true;
    readPosting(draft)
      .then((found) => {
        if (!open) return;
        const read = {
          name: found.title,
          organization: found.employer,
          location: found.location,
          deadline: statedDay(found.deadline),
          engagement_type: typeOf(found.posting_type, types ?? []),
        };
        setFields((now) => {
          const next = { ...now };
          for (const [key, value] of Object.entries(read) as [keyof typeof read, string | undefined][])
            if (value && !next[key]) next[key] = value.slice(0, 300);
          return next;
        });
      })
      .catch(() => undefined)
      .finally(() => open && setReading(false));
    return () => {
      open = false;
    };
  }, [draft, types]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const given = Object.fromEntries(Object.entries(fields).filter(([, value]) => value.trim()));
    discovery.finishDraft(draft.draft_id, given).then(onDone, (e: Error) => onError(e.message));
  }

  return (
    <div className="studio">
      <form onSubmit={submit}>
        <p className="small muted" role="status">
          {reading ? "Reading the posting…" : "Check the details, then add it. Leave anything unknown empty."}
        </p>
        <Field label="Name">
          <input type="text" value={fields.name} onChange={set("name")} required />
        </Field>
        <Field label="Organization">
          <input type="text" value={fields.organization} onChange={set("organization")} />
        </Field>
        <Field label="Location">
          <input type="text" value={fields.location} onChange={set("location")} />
        </Field>
        <div className="row">
          <Field label="Deadline">
            <input type="date" value={fields.deadline} onChange={set("deadline")} />
          </Field>
          {fields.deadline && (
            <Field label="Time zone (optional)">
              <input type="text" value={fields.deadline_time_zone} onChange={set("deadline_time_zone")} />
            </Field>
          )}
        </div>
        <Field label="Type">
          <select value={fields.engagement_type} onChange={set("engagement_type")}>
            <option value="">Unknown</option>
            {options?.engagement_types
              .filter((value) => value !== "unknown")
              .map((value) => (
                <option key={value} value={value}>
                  {value.charAt(0).toUpperCase() + words(value).slice(1)}
                </option>
              ))}
          </select>
        </Field>
        <Field label="Link">
          <input type="text" value={fields.link} onChange={set("link")} />
        </Field>
        <div className="row">
          <Button type="submit" variant="primary" disabled={!fields.name.trim()}>
            Add to your board
          </Button>
          <Button onClick={onClose}>Finish later</Button>
        </div>
      </form>
      <div>
        {draft.kind === "text" ? (
          <p className="small prewrap">{draft.text}</p>
        ) : (
          <img src={discovery.draftOriginalUrl(draft.draft_id)} alt="The posting you saved" style={{ maxWidth: "100%" }} />
        )}
      </div>
    </div>
  );
}
