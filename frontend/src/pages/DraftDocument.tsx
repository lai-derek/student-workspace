import { useEffect, useRef, useState } from "react";
import { request } from "../api";
import { Button, ErrorNote, Field, Section } from "../kit";
import { setUnsaved } from "../unsaved";

interface DocumentView {
  document: { title: string; text: string; source: string | null; origin?: string } | null;
  files: { path: string }[];
}

/** Text not saved yet, kept while the app is open so leaving the page never loses it. */
const unsaved = new Map<string, { title: string; text: string; original: string | null }>();
export function resetUnsavedForTests() {
  unsaved.clear();
}

export default function DraftDocument({ endpoint, model, hidden, due, revision, onFilesChanged, onDraft, onAttach }: {
  endpoint: string;
  model: string;
  hidden?: boolean;
  /** The form needs a letter that isn't attached yet. */
  due?: boolean;
  /** Changes when the preparation may have drafted a letter. */
  revision?: string;
  onFilesChanged: () => void;
  /** Whether a draft is saved here. */
  onDraft?: (saved: boolean) => void;
  /** Puts the finished PDF in the form's cover letter field, when it has one. */
  onAttach?: (path: string) => void;
}) {
  const [view, setView] = useState<DocumentView>();
  const kept = unsaved.get(endpoint);
  const [title, setTitle] = useState(kept?.title ?? "Cover letter");
  const [text, setText] = useState(kept?.text ?? "");
  const [original, setOriginal] = useState<string | null>(kept?.original ?? null);
  const [instruction, setInstruction] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  // Results show beside the button that was pressed: the text between them can be a page long.
  const [below, setBelow] = useState(false);

  function show(value: DocumentView) {
    setView(value);
    onDraft?.(!!value.document);
    setTitle(value.document?.title ?? "Cover letter");
    setText(value.document?.text ?? "");
    setOriginal(value.document?.source ?? null);
  }

  // A letter drafted meanwhile shows at once, but never replaces what the student has typed here.
  const typing = useRef(false);
  typing.current = text !== (view?.document?.text ?? "");
  useEffect(() => {
    if (typing.current) unsaved.set(endpoint, { title, text, original });
    else unsaved.delete(endpoint);
    setUnsaved(endpoint, "your cover letter", typing.current);
  }, [endpoint, title, text, original, view]);
  useEffect(() => {
    request<DocumentView>("GET", endpoint).then((value) => {
      if (!typing.current) return show(value);
      setView(value);
      onDraft?.(!!value.document);
    }, (reason: Error) => setError(reason.message));
  }, [endpoint, revision]);

  async function perform(work: () => Promise<void>, atEnd = false) {
    setBelow(atEnd);
    setBusy(true);
    setError(null);
    setNotice("");
    try { await work(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "The document could not be updated."); }
    finally { setBusy(false); }
  }

  const saved = !!original && view?.document?.origin === "student" && view.document.text === text;

  const result = (
    <>
      <ErrorNote error={error} />
      {notice && <p role="status">{notice}</p>}
    </>
  );

  const withAi = (
    <>
      <Field label="What should AI write?">
        <textarea rows={2} maxLength={1500} value={instruction} onChange={(event) => setInstruction(event.target.value)} />
      </Field>
      <Button disabled={!model || !instruction.trim() || busy} onClick={() => void perform(async () => {
        show(await request<DocumentView>("POST", endpoint + "/draft", { instruction }));
        setNotice("AI draft ready to edit.");
      })}>Draft with AI</Button>
    </>
  );

  return (
    <div hidden={hidden}>
    <Section id="documents" title="Cover letter or other document" note={view?.document ? (due ? "Read it, then attach it" : "Draft saved") : undefined} done={!due}>
      {!below && result}
      {!!view?.files?.length && <Field label="Document">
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
          {view?.files?.map((item) => <option key={item.path} value={item.path}>{item.path.split("/").pop()}</option>)}
        </select>
      </Field>}
      {view?.document ? <details className="field"><summary>Draft it again with AI</summary>{withAi}</details> : withAi}
      <Field label="Title">
        <input value={title} maxLength={160} onChange={(event) => setTitle(event.target.value)} />
      </Field>
      <Field label="Text">
        <textarea value={text} rows={10} maxLength={100000} onChange={(event) => setText(event.target.value)} />
      </Field>
      <div className="row">
      <Button disabled={busy || !title.trim() || !text.trim()} onClick={() => void perform(async () => {
        show(await request<DocumentView>("POST", endpoint + "/save", { title, text, source: original }));
        onFilesChanged();
        setNotice("Saved.");
      }, true)}>Save</Button>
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
      }, true)}>{onAttach ? "Attach to the form" : "Make a PDF"}</Button>
      </div>
      {below && result}
    </Section>
    </div>
  );
}
