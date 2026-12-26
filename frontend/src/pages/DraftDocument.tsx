import { useEffect, useState } from "react";
import { request } from "../api";
import { Button, ErrorNote, Field, Section } from "../kit";

interface DocumentView {
  document: { title: string; text: string; source: string | null; origin?: string } | null;
  files: { path: string }[];
}

export default function DraftDocument({ endpoint, model, onFilesChanged, onDraft, onAttach }: {
  endpoint: string;
  model: string;
  onFilesChanged: () => void;
  /** Whether a draft is saved here. */
  onDraft?: (saved: boolean) => void;
  /** Puts the finished PDF in the form's cover letter field, when it has one. */
  onAttach?: (path: string) => void;
}) {
  const [view, setView] = useState<DocumentView>();
  const [title, setTitle] = useState("Cover letter");
  const [text, setText] = useState("");
  const [original, setOriginal] = useState<string | null>(null);
  const [instruction, setInstruction] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  function show(value: DocumentView) {
    setView(value);
    onDraft?.(!!value.document);
    setTitle(value.document?.title ?? "Cover letter");
    setText(value.document?.text ?? "");
    setOriginal(value.document?.source ?? null);
  }

  useEffect(() => {
    request<DocumentView>("GET", endpoint).then(show, (reason: Error) => setError(reason.message));
  }, [endpoint]);

  async function perform(work: () => Promise<void>) {
    setBusy(true);
    setError(null);
    setNotice("");
    try { await work(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "The document could not be updated."); }
    finally { setBusy(false); }
  }

  const saved = !!original && view?.document?.origin === "student" && view.document.text === text;

  return (
    <Section id="documents" title="Cover letter or other document" note={view?.document ? "Draft saved" : undefined} done>
      <ErrorNote error={error} />
      {notice && <p role="status">{notice}</p>}
      <Field label="Document">
        <select disabled={busy} value={original ?? ""} onChange={(event) => {
          const path = event.target.value;
          if (!path) {
            setOriginal(null);
            setText("");
            setTitle("Cover letter");
            return;
          }
          void perform(async () => show(await request<DocumentView>("GET", endpoint + "?source=" + encodeURIComponent(path))));
        }}>
          <option value="">New document</option>
          {view?.files?.map((item) => <option key={item.path} value={item.path}>{item.path}</option>)}
        </select>
      </Field>
      <Field label="What should AI write?">
        <textarea rows={2} maxLength={1500} value={instruction} onChange={(event) => setInstruction(event.target.value)} />
      </Field>
      <Button disabled={!model || !instruction.trim() || busy} onClick={() => void perform(async () => {
        show(await request<DocumentView>("POST", endpoint + "/draft", { instruction }));
        setNotice("AI draft ready to edit.");
      })}>Draft with AI</Button>
      <Field label="Title">
        <input value={title} maxLength={160} onChange={(event) => setTitle(event.target.value)} />
      </Field>
      <Field label="Text">
        <textarea value={text} rows={10} maxLength={100000} onChange={(event) => setText(event.target.value)} />
      </Field>
      <Button disabled={busy || !title.trim() || !text.trim()} onClick={() => void perform(async () => {
        show(await request<DocumentView>("POST", endpoint + "/save", { title, text, source: original }));
        onFilesChanged();
        setNotice("Saved.");
      })}>Save</Button>
      <Button variant={onAttach ? "primary" : undefined} disabled={busy || !title.trim() || !text.trim()} onClick={() => void perform(async () => {
        let source = original;
        if (!saved) {
          const next = await request<DocumentView>("POST", endpoint + "/save", { title, text, source: original });
          show(next);
          source = next.document?.source ?? null;
        }
        const pdf = await request<{ path: string }>("POST", endpoint + "/pdf", { source });
        onFilesChanged();
        onAttach?.(pdf.path);
        const name = pdf.path.split("/").pop();
        setNotice(onAttach ? `Attached to the form as ${name}.` : `Saved ${name} in the application's folder.`);
      })}>{onAttach ? "Attach to the form" : "Make a PDF"}</Button>
    </Section>
  );
}
