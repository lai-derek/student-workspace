// Turning a résumé made elsewhere (a file or pasted text) into a Studio résumé.
import { useEffect, useRef, useState, type DragEvent, type FormEvent } from "react";
import { api, type ResumeImport } from "../api";
import { Button, ErrorNote, Field } from "../kit";
import { notify } from "../notifications";

const ACCEPT = ".pdf,.docx,.txt,.md,.markdown,.tex";
const MAX_BYTES = 25_000_000;
const PASTED_NAME = "pasted-resume.txt";

/** The dialog is mounted only while open; `onImported` leaves it. Closed during an import, the import goes on. */
export default function ImportResume({
  defaultName,
  defaultTemplate,
  onImported,
  onClose,
}: {
  defaultName: string;
  defaultTemplate: string;
  onImported: (result: ResumeImport, inBackground: boolean) => Promise<void> | void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closed = useRef(false);
  const [mode, setMode] = useState<"file" | "paste">("file");
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [name, setName] = useState(defaultName);
  const [named, setNamed] = useState(Boolean(defaultName));
  const [template, setTemplate] = useState(defaultTemplate);
  const [connected, setConnected] = useState(false);
  const [useAi, setUseAi] = useState(true);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    dialog.current?.showModal();
    let active = true;
    // Without an answer the import still works, read on this computer.
    api.aiSettings().then(
      (settings) => active && setConnected(Boolean(settings.chatgpt || settings.api_key)),
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, []);

  const latex = mode === "file" && file?.name.toLowerCase().endsWith(".tex");
  const withAi = connected && useAi && !latex;

  function choose(next: File | null) {
    setError(null);
    setFile(next);
    if (next && !named) setName(next.name.replace(/\.[^.]+$/, ""));
  }

  function drop(event: DragEvent) {
    event.preventDefault(); // otherwise the browser opens the file in place of the app
    setOver(false);
    if (busy) return;
    const { files } = event.dataTransfer;
    if (files.length !== 1) {
      setError("Drop one résumé file.");
      return;
    }
    setMode("file");
    choose(files[0]);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    const content = mode === "file" ? file : new Blob([text], { type: "text/plain" });
    if (!content) return;
    if (content.size > MAX_BYTES) {
      setError("This file is too large to import. Keep it under 25 MB.");
      return;
    }
    setBusy(true);
    try {
      await onImported(
        await api.importResume(
          { name: name.trim(), file_name: mode === "file" && file ? file.name : PASTED_NAME, template, use_ai: withAi },
          content,
        ),
        closed.current,
      );
    } catch (e) {
      if (closed.current) return notify(`${name.trim()} wasn't imported: ${(e as Error).message}`, { tone: "error" });
      setError((e as Error).message);
      setBusy(false);
    }
  }

  function close() {
    closed.current = true;
    onClose();
  }

  const ready = Boolean(name.trim()) && (mode === "file" ? Boolean(file) : Boolean(text.trim()));

  return (
    <dialog
      ref={dialog}
      className="practice-dialog"
      aria-labelledby="import-resume-title"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={drop}
    >
      <h2 id="import-resume-title">Import a résumé</h2>
      <form onSubmit={submit}>
        <div className="row" role="radiogroup" aria-label="Import from" style={{ marginBottom: 10 }}>
          {(["file", "paste"] as const).map((value) => (
            <label key={value}>
              <input
                type="radio"
                name="import-from"
                checked={mode === value}
                disabled={busy}
                onChange={() => {
                  setError(null);
                  setMode(value);
                }}
              />{" "}
              {value === "file" ? "File" : "Paste text"}
            </label>
          ))}
        </div>
        {mode === "file" ? (
          <label className={`drop-zone ${over ? "over" : ""}`}>
            <span>{file ? file.name : "Drop a PDF, Word, text, Markdown or LaTeX file here, or choose one."}</span>
            <input
              type="file"
              aria-label="Résumé file"
              accept={ACCEPT}
              disabled={busy}
              onChange={(e) => choose(e.target.files?.[0] ?? null)}
            />
            <span className="field-hint">Scanned pages and pictures aren't supported yet.</span>
          </label>
        ) : (
          <Field label="Résumé text">
            <textarea rows={10} value={text} disabled={busy} onChange={(e) => setText(e.target.value)} />
          </Field>
        )}
        <Field label="Résumé name">
          <input
            type="text"
            value={name}
            maxLength={120}
            required
            disabled={busy}
            onChange={(e) => {
              setNamed(true);
              setName(e.target.value);
            }}
          />
        </Field>
        <Field label="Template">
          <select value={template} disabled={busy} onChange={(e) => setTemplate(e.target.value)}>
            <option value="jake">Technical</option>
            <option value="classic">Classic (Harvard-style)</option>
            <option value="modern">Modern</option>
          </select>
        </Field>
        {latex ? (
          <p className="small muted">LaTeX files are read on this computer.</p>
        ) : connected ? (
          <>
            <label className="small">
              <input type="checkbox" checked={useAi} disabled={busy} onChange={(e) => setUseAi(e.target.checked)} />{" "}
              Sort into sections with AI
            </label>
            <p className="field-hint">
              {useAi
                ? "Your name and contact lines are read on this computer. The other lines go to your AI connection, with recognized private details hidden."
                : "The file is read on this computer. Nothing is sent."}
            </p>
          </>
        ) : (
          <p className="small muted">
            The file is read on this computer. AI mapping is better when connected (in Assistant).
          </p>
        )}
        <ErrorNote error={error} />
        {busy && (
          <p role="status" className="small">
            {withAi ? "Importing with AI. This usually takes under a minute." : "Importing…"} <progress />
          </p>
        )}
        <div className="row">
          <Button variant="primary" type="submit" disabled={busy || !ready}>
            Import résumé
          </Button>
          <Button onClick={close}>
            {busy ? "Continue in the background" : "Cancel"}
          </Button>
        </div>
      </form>
    </dialog>
  );
}

/** What the import left out or wasn't sure of, shown once on the new résumé. */
export function ImportNotice({ result, onClose }: { result: ResumeImport; onClose: () => void }) {
  return (
    <div className="card small" role="status">
      <div className="row">
        <span className="grow">
          <strong>Imported. Check it against your original.</strong>
        </span>
        <Button size="small" variant="ghost" aria-label="Dismiss import notice" onClick={onClose}>
          ×
        </Button>
      </div>
      {result.notes.map((note) => (
        <p key={note}>{note}</p>
      ))}
      {result.omitted.length > 0 && (
        <details>
          <summary>
            {result.omitted.length} {result.omitted.length === 1 ? "line wasn't" : "lines weren't"} placed
          </summary>
          <ul>
            {result.omitted.map((line, index) => (
              <li key={index}>{line}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
