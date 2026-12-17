import { useEffect, useState } from "react";
import { request } from "../api";
import { Button, ErrorNote, Field, Section } from "../kit";

interface DocumentView {
  document: { title: string; text: string; source: string | null; origin?: string } | null;
  files: { path: string }[];
}

export default function DraftDocument({ endpoint, source, model, onFilesChanged }: {
  endpoint: string;
  source: "chatgpt" | "api_key";
  model: string;
  onFilesChanged: () => void;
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

  const canRender = !!original && view?.document?.origin === "student" && view.document.text === text;

  return (
    <Section id="documents" title="Application document" note={view?.document ? "Draft saved" : "No draft yet"} done>
      <ErrorNote error={error} />
      {notice && <p role="status">{notice}</p>}
      <Field label="Open a text or Markdown document">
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
      <Field label="Instructions for an AI draft">
        <textarea rows={2} maxLength={1500} value={instruction} onChange={(event) => setInstruction(event.target.value)} />
      </Field>
      <Button disabled={!model || !instruction.trim() || busy} onClick={() => void perform(async () => {
        show(await request<DocumentView>("POST", endpoint + "/draft", { source, model, instruction }));
        setNotice("AI draft ready to edit.");
      })}>Draft document</Button>
      <Field label="Document title">
        <input value={title} maxLength={160} onChange={(event) => setTitle(event.target.value)} />
      </Field>
      <Field label="Document text">
        <textarea value={text} rows={10} maxLength={100000} onChange={(event) => setText(event.target.value)} />
      </Field>
      <Button disabled={busy || !title.trim() || !text.trim()} onClick={() => void perform(async () => {
        show(await request<DocumentView>("POST", endpoint + "/save", { title, text, source: original }));
        onFilesChanged();
        setNotice("Saved a new revision.");
      })}>Save new revision</Button>
      <Button disabled={busy || !canRender} onClick={() => void perform(async () => {
        const pdf = await request<{ path: string }>("POST", endpoint + "/pdf", { source: original });
        onFilesChanged();
        setNotice("PDF saved to " + pdf.path);
      })}>Render saved revision to PDF</Button>
    </Section>
  );
}
