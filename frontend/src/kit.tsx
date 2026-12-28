// The small shared component kit: every section builds from these.
import { useEffect, useId, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { useLocation } from "react-router";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "normal" | "small";
};

export function Button({ variant = "secondary", size = "normal", className = "", ...rest }: ButtonProps) {
  return <button type="button" className={`btn btn-${variant} btn-${size} ${className}`} {...rest} />;
}

export function Card({ title, actions, children }: { title?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-header">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

/**
 * A card that can be folded. It starts folded when `done` is true and open otherwise. It opens
 * again when it stops being done, and when a link points to `#id`. Only the student folds an open
 * one: the last required answer being typed must not close the section around it.
 */
export function Section({
  id,
  title,
  note,
  done = false,
  children,
}: {
  id: string;
  title: string;
  note?: ReactNode;
  done?: boolean;
  children: ReactNode;
}) {
  const { hash, key } = useLocation();
  const [open, setOpen] = useState(!done);
  useEffect(() => {
    if (!done) setOpen(true);
  }, [done]);
  useEffect(() => {
    if (hash === `#${id}`) setOpen(true);
  }, [hash, key, id]);
  return (
    <details
      id={id}
      className="card section"
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary className="disclosure-summary">
        <h2 className="section-title">{title}</h2>
        {note && <span className="section-note">{note}</span>}
      </summary>
      <div className="section-body">{children}</div>
    </details>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children}
    </div>
  );
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

const statusTone = { offered: "ok", interview: "ok", rejected: "neutral", withdrawn: "neutral" } as const;

/** A status or state in plain words, such as "in progress". */
export function words(value: string) {
  return value.replace(/[-_]/g, " ").replace(/\bco op\b/g, "co-op");
}

/** Today as YYYY-MM-DD in local time. */
export const today = () => new Date().toLocaleDateString("en-CA");

/** The same text starting with a capital. */
export const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** An error as a sentence. One that starts with a file name keeps the name as it is. */
export const errorText = (text: string) => (/^[a-z]+\s/.test(text) ? sentence(text) : text);

const preparationLabels: Record<string, string> = {
  running: "Preparing",
  waiting_for_student: "Needs input",
  ready_for_review: "Ready for review",
  paused: "Paused",
  interrupted: "Interrupted",
  failed: "Failed",
  cancelled: "Cancelled",
};

/** The one name for a preparation status, on every surface that shows it. */
export function preparationLabel(status: string) {
  return preparationLabels[status] ?? words(status);
}

/** What a prepared application still needs from the student. */
export function preparationNeeds({ questions, files = 0 }: { questions: number; files?: number }) {
  if (questions) return `Answer ${questions} question${questions === 1 ? "" : "s"}`;
  if (files) return `Attach ${files} file${files === 1 ? "" : "s"}`;
  return "Needs your input";
}

export function StatusBadge({ status, archived }: { status: string; archived?: boolean }) {
  const tone = statusTone[status as keyof typeof statusTone] ?? "neutral";
  return (
    <Badge tone={tone}>
      {sentence(words(status))}
      {archived ? ", archived" : ""}
    </Badge>
  );
}

/** Asks for a typed word before something that can't be undone, after showing what it affects. */
export function ConfirmWord({ word, label, onConfirm }: { word: string; label: string; onConfirm: () => void }) {
  const [typed, setTyped] = useState("");
  return (
    <div className="row">
      <input
        type="text"
        value={typed}
        onChange={(e) => setTyped(e.target.value)}
        aria-label={`Type ${word} to confirm`}
        placeholder={`Type ${word} to confirm`}
        autoComplete="off"
      />
      <Button variant="danger" size="small" disabled={typed !== word} onClick={onConfirm}>
        {label}
      </Button>
    </div>
  );
}

/** The less common actions of a row or a page, behind one "⋯" button. */
export function Menu({ label, children }: { label: string; children: ReactNode }) {
  const id = useId();
  return (
    <>
      <button type="button" className="icon-btn" popoverTarget={id} aria-label={label} title="More actions">⋯</button>
      <div id={id} popover="auto" className="menu" role="group" aria-label={label}
        onClick={(event) => event.currentTarget.hidePopover?.()}>
        {children}
      </div>
    </>
  );
}

/** One short piece of text to change in place, such as a name. */
export function NameForm({ label, initial, onSave, onCancel }: {
  label: string;
  initial: string;
  onSave: (name: string) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(initial);
  const clean = name.trim();
  return (
    <form className="row" onSubmit={(event) => { event.preventDefault(); if (clean === initial) onCancel(); else if (clean) onSave(clean); }}
      onKeyDown={(event) => { if (event.key === "Escape") onCancel(); }}>
      <input type="text" style={{ width: "auto" }} autoFocus maxLength={120} aria-label={label} value={name}
        onFocus={(event) => event.target.select()} onChange={(event) => setName(event.target.value)} />
      <Button type="submit" size="small" variant="primary" disabled={!clean}>Save</Button>
      <Button size="small" variant="ghost" onClick={onCancel}>Cancel</Button>
    </form>
  );
}

/** A version's name for reading: the automatic "resume-2026-12-24-2" becomes "Dec 24, 2026 (2)".
    After the résumé's own name it reads as when that version was saved. */
export function versionLabel(name: string): string {
  return name.replace(/ · (?=resume-\d{4}-\d{2}-\d{2})/, ", saved ").replace(/\bresume-(\d{4})-(\d{2})-(\d{2})(?:-(\d+))?\b/g, (_all, year, month, day, copy) =>
    new Date(+year, +month - 1, +day).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" })
    + (copy ? ` (${copy})` : ""));
}

/** What is sent, one point per line. */
export function NoticeList({ text }: { text?: string }) {
  return <ul className="notice-list">{(text ?? "").split("\n").filter(Boolean).map((line) => <li key={line}>{line}</li>)}</ul>;
}

export function Toolbar({ children }: { children: ReactNode }) {
  return <div className="toolbar">{children}</div>;
}

/** A 0..1 value with a label; turns to a warning from `warnAbove` on, if given. */
export function Meter({ value, label, warnAbove = Infinity }: { value: number; label: string; warnAbove?: number }) {
  const percent = Math.round(Math.min(Math.max(value, 0), 1) * 100);
  return (
    <div className={`meter ${value >= warnAbove ? "meter-warn" : ""}`} title={label}>
      <div className="meter-track">
        <div className="meter-fill" style={{ width: `${percent}%` }} />
      </div>
      <span className="meter-label">{label}</span>
    </div>
  );
}

export function Badge({ tone, children }: { tone: "ok" | "warning" | "error" | "neutral"; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function ErrorNote({ error, onClose }: { error: string | null; onClose?: () => void }) {
  if (!error) return null;
  return (
    <div className="error-note" role="alert">
      <span>{errorText(error)}</span>
      {onClose && (
        <Button variant="ghost" size="small" onClick={onClose} aria-label="Dismiss">
          ×
        </Button>
      )}
    </div>
  );
}
