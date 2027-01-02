import { useState } from "react";
import { Link } from "react-router";
import { request, type DraftingFormField } from "../api";
import { Button, ErrorNote, Field } from "../kit";

type Turn = { request: string; reply: string; suggestion: string };

export default function AnswerReview({ base, binding, field, answer, disabled, help, onUse }: {
  base: string;
  binding: string;
  field: DraftingFormField;
  answer: string;
  disabled: boolean;
  help: string;
  onUse: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [instruction, setInstruction] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState(answer);

  async function ask() {
    if (pending || disabled || help || !instruction.trim()) return;
    setPending(true);
    setError(null);
    try {
      const result = await request<Omit<Turn, "request">>("POST", base + "/review-answer", {
        binding, field_id: field.id, answer, instruction: instruction.trim(), history: turns.slice(-5),
      });
      setReviewed(answer);
      setTurns([...turns, { request: instruction.trim(), ...result }]);
      setInstruction("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  const latest = turns.at(-1);
  const guidance = help && <p className="small muted">
    {help.endsWith("…") ? help : <Link to="/assistant?settings=ai">{help}</Link>}
  </p>;
  if (help && !open && !latest) return guidance;
  return (
    <div style={{ marginTop: 8 }}>
      <Button size="small" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Hide discussion" : turns.length ? "Continue with AI" : "Work with AI"}
      </Button>
      {open && <section className="card card-inset" aria-label={"Discuss " + field.label}>
        {turns.length > 1 && <details>
          <summary>Earlier messages ({turns.length - 1})</summary>
          {turns.slice(0, -1).map((turn, i) => <div key={i} className="comment">
            <p><strong>You</strong> · {turn.request}</p>
            <p>{turn.reply}</p>
            {turn.suggestion && <p style={{ whiteSpace: "pre-wrap" }}>{turn.suggestion}</p>}
          </div>)}
        </details>}
        {latest && <div aria-live="polite">
          <p><strong>You</strong> · {latest.request}</p>
          <p style={{ whiteSpace: "pre-wrap" }}>{latest.reply}</p>
          {latest.suggestion && <>
            <strong>Suggested answer</strong>
            <p style={{ whiteSpace: "pre-wrap" }}>{latest.suggestion}</p>
            {answer !== reviewed ? <p role="status">Your answer changed. Ask again to review the latest version.</p> :
              <Button size="small" variant="primary" disabled={pending || disabled} onClick={() => {
                onUse(latest.suggestion);
                setOpen(false);
              }}>Use this answer</Button>}
          </>}
        </div>}
        {guidance}
        <Field label={latest ? "Follow up" : "What would you like to change?"}>
          <textarea rows={3} maxLength={3000} value={instruction} disabled={pending}
            placeholder="What sounds generic here? Ask me about my experience before rewriting."
            onChange={(event) => setInstruction(event.target.value)} />
        </Field>
        <ErrorNote error={error} />
        <div className="row">
          <Button size="small" disabled={disabled || !!help || pending || !instruction.trim()} onClick={() => void ask()}>
            {pending ? "Thinking…" : "Ask AI"}
          </Button>
          <span className="small muted">Suggestions only. Your answer stays put until you use one.</span>
        </div>
      </section>}
    </div>
  );
}
