// Adding a posting by link, text or image. Text and images are saved before anything else is asked.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { Button, Card, ErrorNote, Field, words } from "../kit";
import { discovery, type AddResult, type Draft, type Options } from "./client";
import FoundElsewhere from "./FoundElsewhere";

type Mode = "link" | "text" | "image";

export function base64(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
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
      <p><Link to="/assistant?task=posting">Read a posting with the assistant</Link></p>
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
            Saved only to your private board, marked as added by you. Sites that need a sign-in are not read; paste the
            text or add an image instead.
          </p>
          <div className="tabs" role="tablist" aria-label="How to add it">
            {(["link", "text", "image"] as const).map((value) => (
              <button key={value} type="button" role="tab" aria-selected={mode === value} className={`tab ${mode === value ? "active" : ""}`} onClick={() => setMode(value)}>
                {value === "link" ? "Link" : value === "text" ? "Text" : "Image"}
              </button>
            ))}
          </div>
          <Field label={mode === "link" ? "Link" : "Link (optional)"}>
            <input type="text" value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://" required={mode === "link"} />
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
            {busy ? "Saving…" : mode === "link" ? "Add posting" : "Save and fill in the details"}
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
                {row.kind === "text" ? row.text?.slice(0, 80) : "Image"} <code>{row.path}</code>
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
  const set = (key: keyof typeof fields) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setFields({ ...fields, [key]: e.target.value });

  function submit(event: FormEvent) {
    event.preventDefault();
    const given = Object.fromEntries(Object.entries(fields).filter(([, value]) => value.trim()));
    discovery.finishDraft(draft.draft_id, given).then(onDone, (e: Error) => onError(e.message));
  }

  return (
    <div className="studio">
      <form onSubmit={submit}>
        <p className="small">
          The original is saved in <code>{draft.path}</code>. Fill in what you know; the rest stays unknown.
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
          <Field label="Time zone">
            <input type="text" value={fields.deadline_time_zone} onChange={set("deadline_time_zone")} />
          </Field>
        </div>
        <Field label="Type">
          <select value={fields.engagement_type} onChange={set("engagement_type")}>
            <option value="">Unknown</option>
            {options?.engagement_types
              .filter((value) => value !== "unknown")
              .map((value) => (
                <option key={value} value={value}>
                  {words(value)}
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
