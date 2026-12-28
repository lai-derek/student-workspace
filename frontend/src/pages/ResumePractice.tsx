import { useEffect, useId, useRef, useState } from "react";
import { api, type RecallMaterial } from "../api";
import { Button, Field, versionLabel } from "../kit";
import { day } from "../opportunities/parts";
import { GuidedPractice } from "./GuidedPractice";
import { PracticeNotes } from "./PracticeNotes";

type Section = Extract<RecallMaterial, { kind: "outline" }>["sections"][number];

function enteredLines(text: string) {
  return text.split("\n").map((line) => line.trim()).filter(Boolean);
}

function enteredSections(answer: string): Section[] {
  const sections: Section[] = [];
  for (const line of enteredLines(answer)) {
    const entry = /^[-–—•]\s+(.+)$/.exec(line);
    if (entry) {
      sections.at(-1)?.entries.push(entry[1]);
    } else {
      sections.push({ title: line, entries: [] });
    }
  }
  return sections;
}

function comparable(label: string) {
  // Case, spaces, and typographic punctuation can vary. Keep technical symbols such as + and #.
  return label.normalize("NFKC").toLowerCase().replace(/(?!#)[\p{P}\s]/gu, "");
}

function matchOrder(expected: string[], entered: string[]) {
  const positions = new Map<string, number[]>();
  // Store each label's positions in reverse so repeated labels match one occurrence at a time.
  for (let index = expected.length - 1; index >= 0; index--) {
    const key = comparable(expected[index]);
    const indexes = positions.get(key) ?? [];
    indexes.push(index);
    positions.set(key, indexes);
  }

  const enteredAt = new Map<number, number>();
  let reordered = false;
  let previous = -1;
  entered.forEach((label, index) => {
    const position = positions.get(comparable(label))?.pop();
    if (position === undefined) return;
    enteredAt.set(position, index);
    if (position < previous) reordered = true;
    previous = position;
  });
  return { enteredAt, reordered };
}

function Missed() {
  return <span className="badge badge-warning">Missed</span>;
}

function Reveal({ material, answer }: { material: RecallMaterial; answer: string }) {
  if (material.kind === "lines") {
    const { enteredAt, reordered } = matchOrder(material.lines, enteredLines(answer));
    return (
      <>
        {reordered && <p className="warning-text">Some recalled lines were in a different order.</p>}
        <ol className="practice-order">
          {material.lines.map((line, index) => <li key={index}>{line} {!enteredAt.has(index) && <Missed />}</li>)}
        </ol>
      </>
    );
  }

  const attempted = enteredSections(answer);
  const sections = matchOrder(material.sections.map((section) => section.title), attempted.map((section) => section.title));
  return (
    <>
      {sections.reordered && <p className="warning-text">Some recalled sections were in a different order.</p>}
      <ol className="practice-order">
        {material.sections.map((section, index) => {
          const attemptedIndex = sections.enteredAt.get(index);
          const entries = matchOrder(section.entries, attemptedIndex === undefined ? [] : attempted[attemptedIndex].entries);
          return (
            <li key={index}>
              <strong>{section.title}</strong> {attemptedIndex === undefined && <Missed />}
              {entries.reordered && <div className="warning-text small">Some recalled entries were in a different order.</div>}
              <ol>
                {section.entries.map((entry, entryIndex) => (
                  <li key={entryIndex}>{entry} {!entries.enteredAt.has(entryIndex) && <Missed />}</li>
                ))}
              </ol>
            </li>
          );
        })}
      </ol>
    </>
  );
}

function Recall({ material, applicationId, submissionId }: {
  material: RecallMaterial;
  applicationId: string;
  submissionId: string;
}) {
  const [answer, setAnswer] = useState("");
  const [revealed, setRevealed] = useState(false);
  const [addingNote, setAddingNote] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const result = useRef<HTMLHeadingElement>(null);
  useEffect(() => (revealed ? result.current : input.current)?.focus(), [revealed]);

  const isOutline = material.kind === "outline";
  const lineLabel = material.kind === "lines" && material.corrected ? "Corrected PDF lines" : "Extracted PDF lines";
  return (
    <>
      {!isOutline && (
        <p className="small muted">
          {lineLabel} are saved in plain text. Recall the lines in their saved order. A PDF’s columns and formatting may be lost in extraction.
        </p>
      )}
      {revealed ? (
        <>
          <h3 ref={result} tabIndex={-1}>{isOutline ? "Submitted outline" : lineLabel}</h3>
          <Reveal material={material} answer={answer} />
          {answer.trim() && (
            <details className="practice-attempt">
              <summary>Your attempt</summary>
              <p className="prewrap">{answer}</p>
            </details>
          )}
          <div className="toolbar">
            <Button variant="primary" onClick={() => { setAnswer(""); setRevealed(false); setAddingNote(false); }}>Try again</Button>
            {!addingNote && <Button onClick={() => setAddingNote(true)}>Add a private note</Button>}
          </div>
          {addingNote && <PracticeNotes applicationId={applicationId} submissionId={submissionId}
            draft={{}} onDone={() => setAddingNote(false)} />}
        </>
      ) : (
        <form onSubmit={(event) => { event.preventDefault(); setRevealed(true); }}>
          <Field
            label={isOutline ? "Sections and entries in order" : "PDF lines in order"}
            hint={isOutline ? "Put each section on its own line. Start each entry beneath it with a dash and a space." : "Write one line at a time."}
          >
            <textarea ref={input} value={answer} onChange={(event) => setAnswer(event.target.value)} rows={8} autoComplete="off" spellCheck={false} />
          </Field>
          <div className="toolbar">
            <Button type="submit" variant="primary">{isOutline ? "Reveal outline" : "Reveal lines"}</Button>
            <span className="small muted">Your attempt stays in this dialog.</span>
          </div>
        </form>
      )}
    </>
  );
}

export function ResumePractice({ applicationId, submissionId, label, date, notesOnly = false, onClose }: {
  applicationId: string;
  submissionId: string;
  label: string;
  date: string;
  notesOnly?: boolean;
  onClose: () => void;
}) {
  const heading = useId();
  const [mode, setMode] = useState<"recall" | "guided" | "notes">(notesOnly ? "notes" : "recall");
  const dialog = useRef<HTMLDialogElement>(null);
  const [material, setMaterial] = useState<RecallMaterial | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  useEffect(() => {
    if (notesOnly) return;
    const controller = new AbortController();
    api.recallMaterial(applicationId, submissionId, controller.signal).then(
      (response) => { if (!controller.signal.aborted) setMaterial(response); },
      (failure: Error) => { if (!controller.signal.aborted) setError(failure.message); },
    );
    return () => controller.abort();
  }, [applicationId, submissionId, notesOnly]);

  function closePractice() {
    dialog.current?.close();
    onClose();
  }

  return (
    <dialog ref={dialog} aria-labelledby={heading} className="practice-dialog" onCancel={(event) => {
      event.preventDefault();
      closePractice();
    }}>
      <header className="card-header">
        <h2 id={heading}>{notesOnly ? "Review practice notes" : "Practice this résumé"}</h2>
        <Button variant="ghost" size="small" onClick={closePractice}>Close practice</Button>
      </header>
      <p className="practice-source muted small"><strong>{versionLabel(label)}</strong> · Sent {day(date)}</p>
      {!notesOnly && <div className="toolbar practice-modes" role="group" aria-label="Practice mode">
        <Button variant={mode === "recall" ? "primary" : "secondary"} aria-pressed={mode === "recall"} onClick={() => setMode("recall")}>From memory</Button>
        <Button variant={mode === "guided" ? "primary" : "secondary"} aria-pressed={mode === "guided"} disabled={!material} onClick={() => setMode("guided")}>Guided practice</Button>
        <Button variant={mode === "notes" ? "primary" : "secondary"} aria-pressed={mode === "notes"} onClick={() => setMode("notes")}>Private notes</Button>
      </div>}
      {mode === "notes" ? <PracticeNotes applicationId={applicationId} submissionId={submissionId} />
        : error ? <p className="error-note" role="alert">{error}</p>
        : !material ? <p role="status">Loading the archived résumé…</p>
        : mode === "guided" ? <GuidedPractice applicationId={applicationId} submissionId={submissionId} />
        : <Recall material={material} applicationId={applicationId} submissionId={submissionId} />}
    </dialog>
  );
}
