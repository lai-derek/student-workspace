import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { api, type AiConnection, type PracticeMaterial, type PracticeResult, type PracticeTurn } from "../api";
import { Button, Field } from "../kit";
import { PracticeNotes } from "./PracticeNotes";

const connections = { chatgpt: "ChatGPT", api_key: "OpenAI API key" };
const maxAnswer = 1200;
const maxQuestions = 5;

type PracticeSource = { applicationId: string; submissionId: string };
type Session = {
  walkthrough: string;
  turns: PracticeTurn[];
  result: PracticeResult;
};

function GuidedSession({
  applicationId, submissionId, material, settings,
}: PracticeSource & { material: PracticeMaterial; settings: Record<AiConnection, boolean> }) {
  const [source, setSource] = useState<AiConnection>(settings.chatgpt ? "chatgpt" : "api_key");
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState("");
  const [modelError, setModelError] = useState("");
  const [modelRetry, setModelRetry] = useState(0);
  const [line, setLine] = useState<number | null>(null);
  const [answer, setAnswer] = useState("");
  const [session, setSession] = useState<Session | null>(null);
  const [pending, setPending] = useState<"question" | "finish" | null>(null);
  const [error, setError] = useState("");
  const [paused, setPaused] = useState(false);
  const [help, setHelp] = useState(false);
  const [note, setNote] = useState<{ target: string; text: string } | null>(null);
  const active = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    api.practiceModels(source, controller.signal).then(({ models }) => {
      if (controller.signal.aborted) return;
      setModels(models);
      setModel(models[0] ?? "");
      if (!models.length) setModelError("This connection has no available models.");
    }, () => {
      if (!controller.signal.aborted) setModelError("Couldn't load models. Check the connection in Assistant.");
    });
    return () => controller.abort();
  }, [source, modelRetry]);

  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => { if (session || paused) heading.current?.focus(); }, [session, paused]);

  function reset() {
    active.current?.abort();
    active.current = null;
    setPending(null);
    setSession(null);
    setAnswer("");
    setPaused(false);
    setHelp(false);
    setNote(null);
    setError("");
  }

  function loadModels(next: AiConnection) {
    setModel("");
    setModels([]);
    setModelError("");
    setSource(next);
    setModelRetry(modelRetry + 1);
  }

  async function step(action: "question" | "finish") {
    if (active.current || !model) return;
    const current = session?.result.kind === "question" ? session.result : null;
    const walkthrough = session?.walkthrough ?? answer.trim();
    const turns = session && current
      ? [...session.turns, { line: current.line, question: current.question, answer: answer.trim() }]
      : [];
    const controller = new AbortController();
    active.current = controller;
    setPending(action);
    setError("");
    try {
      const result = await api.practiceStep(applicationId, submissionId, {
        source, model, binding: material.binding, line, walkthrough, turns, action,
      }, controller.signal);
      if (controller.signal.aborted) return;
      setSession({ walkthrough, turns, result });
      setAnswer("");
      setHelp(false);
      setPaused(false);
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Couldn't complete the turn.");
    } finally {
      if (active.current === controller) {
        active.current = null;
        setPending(null);
      }
    }
  }

  const result = session?.result;
  const last = (session?.turns.length ?? 0) + 1 === maxQuestions;
  const availableLines = line === null ? material.lines : material.lines.filter((item) => item.line === line);
  const busy = pending !== null;
  const status = pending === "finish" ? "Preparing your debrief…" : "Preparing a question…";

  if (result?.kind === "debrief") {
    return (
      <section className="guided-result">
        <h3 tabIndex={-1} ref={heading}>Practice debrief</h3>
        <ul className="guided-notes">
          {result.items.map((item) => (
            <li key={item.line}>
              <blockquote>{item.quote}</blockquote>
              <p>{item.observation}</p>
              <p><strong>For next time</strong> {item.practice}</p>
              {note?.target !== item.note_target && <Button size="small" onClick={() => {
                setNote({ target: item.note_target, text: item.practice });
              }}>Add as private gap</Button>}
              {note?.target === item.note_target && (
                <PracticeNotes applicationId={applicationId} submissionId={submissionId}
                  draft={note} onDone={() => setNote(null)} />
              )}
            </li>
          ))}
        </ul>
        <Button variant="primary" onClick={reset}>Practice again</Button>
      </section>
    );
  }

  if (paused) {
    return (
      <section className="guided-result">
        <h3 tabIndex={-1} ref={heading}>Practice paused</h3>
        <div className="toolbar">
          <Button variant="primary" onClick={() => setPaused(false)}>Resume practice</Button>
          <Button variant="ghost" onClick={reset}>Stop practice</Button>
        </div>
      </section>
    );
  }

  return (
    <form onSubmit={(event) => {
      event.preventDefault();
      if (last || answer.trim()) void step(last ? "finish" : "question");
    }}>
      {result?.kind === "question" ? (
        <div className="guided-result">
          <h3 tabIndex={-1} ref={heading}>Question {(session?.turns.length ?? 0) + 1} of {maxQuestions}</h3>
          <p>{result.question}</p>
        </div>
      ) : (
        <>
          {settings.chatgpt && settings.api_key && (
            <Field label="AI connection">
              <select disabled={busy} value={source} onChange={(event) => loadModels(event.target.value as AiConnection)}>
                <option value="chatgpt">{connections.chatgpt}</option>
                <option value="api_key">{connections.api_key}</option>
              </select>
            </Field>
          )}
          {modelError ? (
            <div className="toolbar">
              <p role="alert" className="error-note">{modelError}</p>
              <Button onClick={() => loadModels(source)}>Reload models</Button>
            </div>
          ) : (
            <Field label="Model">
              <select disabled={busy || !models.length} value={model} onChange={(event) => setModel(event.target.value)}>
                {!models.length && <option value="">Loading models…</option>}
                {models.map((name) => <option key={name}>{name}</option>)}
              </select>
            </Field>
          )}
          <Field label="Practice focus">
            <select disabled={busy} value={line ?? ""} onChange={(event) => setLine(Number(event.target.value) || null)}>
              <option value="">Walk through this résumé</option>
              {material.lines.map((item) => (
                <option key={item.line} value={item.line}>
                  {item.entry ? item.entry + " · " : ""}{item.text}
                </option>
              ))}
            </select>
          </Field>
          <div className="guided-privacy">
            <p>
              Starting shares the {line === null ? "excerpts below" : "selected excerpt"} and what you type in guided practice with OpenAI through {connections[source]}.
              The app does not save a transcript. Leave out private details.
            </p>
            <details>
              <summary>Review {line === null ? "résumé excerpts" : "the selected excerpt"}</summary>
              <ul className="practice-order">
                {availableLines.map((item) => <li key={item.line}>{item.entry && <strong>{item.entry} · </strong>}{item.text}</li>)}
              </ul>
            </details>
          </div>
        </>
      )}
      <Field
        label={result ? "Your answer" : "Your walkthrough"}
        hint={!result ? (line === null
          ? "In a few sentences, introduce your experience the way you would in an interview."
          : "In a few sentences, explain the selected line and what you personally contributed.") : undefined}
      >
        <textarea ref={input} disabled={busy} rows={4} value={answer} maxLength={maxAnswer}
          autoComplete="off" spellCheck={false} onChange={(event) => setAnswer(event.target.value)} />
      </Field>
      {help && <p className="guided-help">Start with what you personally did. If a result comes up, explain how you measured it and what the measurement left open. It’s fine to say what you don’t remember.</p>}
      {error && <p className="error-note" role="alert">{error}</p>}
      {pending && <p role="status">{status}</p>}
      <div className="toolbar guided-actions">
        <Button type="submit" variant="primary" disabled={busy || !model || (!last && !answer.trim())}>
          {result ? (last ? "Finish and debrief" : "Send answer") : "Start guided practice"}
        </Button>
        {result && <>
          {!last && <Button disabled={busy} onClick={() => void step("finish")}>Finish now</Button>}
          <Button disabled={busy} aria-expanded={help} onClick={() => { setHelp(!help); if (!help) input.current?.focus(); }}>
            {help ? "Hide help" : "Get help"}
          </Button>
          <Button disabled={busy} variant="ghost" onClick={() => setPaused(true)}>Pause</Button>
        </>}
        {(result || pending || error) && <Button variant="ghost" onClick={reset}>{pending ? "Cancel request" : "Stop practice"}</Button>}
      </div>
      {pending && <p className="small muted">Cancelling clears this session. OpenAI may already have received the request.</p>}
    </form>
  );
}

export function GuidedPractice({ applicationId, submissionId }: PracticeSource) {
  const [setup, setSetup] = useState<{ material: PracticeMaterial; settings: Record<AiConnection, boolean> }>();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    // Read connection status locally. Model discovery waits until usable material is available.
    api.practiceSettings(controller.signal).then(async (settings) => {
      if (controller.signal.aborted) return;
      if (!settings.chatgpt && !settings.api_key) {
        setSetup({ material: { binding: "", lines: [] }, settings });
        return;
      }
      const material = await api.practiceMaterial(applicationId, submissionId, controller.signal);
      if (!controller.signal.aborted) setSetup({ material, settings });
    }).catch((reason: Error) => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, [applicationId, submissionId, retry]);

  if (error) return (
    <>
      <p className="error-note" role="alert">{error}</p>
      <Button onClick={() => { setError(""); setRetry(retry + 1); }}>Reload guided practice</Button>
    </>
  );
  if (!setup) return <p role="status">Preparing guided practice…</p>;
  if (!setup.settings.chatgpt && !setup.settings.api_key) return (
    <p>Guided practice uses OpenAI to ask follow-up questions and give a debrief. <Link to="/assistant">Set up an AI connection in Assistant</Link>.</p>
  );
  return <GuidedSession applicationId={applicationId} submissionId={submissionId} {...setup} />;
}
