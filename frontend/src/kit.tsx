// The small shared component kit: every section builds from these.
import { useState, type ButtonHTMLAttributes, type ReactNode } from "react";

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
  return value.replace(/[-_]/g, " ");
}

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

export function StatusBadge({ status, archived }: { status: string; archived?: boolean }) {
  const tone = statusTone[status as keyof typeof statusTone] ?? "neutral";
  return (
    <Badge tone={tone}>
      {words(status)}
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

export function Toolbar({ children }: { children: ReactNode }) {
  return <div className="toolbar">{children}</div>;
}

/** A 0..1 value with a label; turns to a warning past `warnAbove`. */
export function Meter({ value, label, warnAbove = 1 }: { value: number; label: string; warnAbove?: number }) {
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
      <span>{error}</span>
      {onClose && (
        <Button variant="ghost" size="small" onClick={onClose} aria-label="Dismiss">
          ×
        </Button>
      )}
    </div>
  );
}
