// One reviewed change, read proposed-first: the proposed text on its own, clean, then the change
// log (what changed and why) and last the original, folded away. The original is never shown side
// by side with the proposal as the main view. Tailoring's View changes, wording reviews, document
// comments and Assistant proposals all use this.
import type { ReactNode } from "react";
import type { WordDiff } from "../api";

/**
 * Changes a reader can follow. A few edits are marked word by word. In a rewrite, a word or two left
 * unchanged between edits joins them, so it reads as the old phrase then the new one.
 */
export function phrases(parts: WordDiff[]): WordDiff[] {
  if (parts.filter((part) => part.change !== "same").length < 5) return parts;
  const out: WordDiff[] = [];
  let before = "";
  let after = "";
  const flush = () => {
    if (before) out.push({ change: "removed", text: before });
    if (after) out.push({ change: "added", text: after });
    before = after = "";
  };
  parts.forEach((part, i) => {
    if (part.change === "removed") before += part.text;
    else if (part.change === "added") after += part.text;
    else if ((before || after) && i < parts.length - 1 && part.text.trim().split(/\s+/).length < 3) {
      before += part.text;
      after += part.text;
    } else {
      flush();
      out.push(part);
    }
  });
  flush();
  return out;
}

/** Inline word changes: added words marked, removed words struck through. */
export function Diff({ parts }: { parts: WordDiff[] }) {
  return (
    <span className="diff">
      {phrases(parts).map((part, i) =>
        part.change === "added" ? (
          <ins key={i}>{part.text}</ins>
        ) : part.change === "removed" ? (
          <del key={i}>{part.text}</del>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </span>
  );
}

const TOKEN = /\s+|[^\s]+/g;

/**
 * A word-level diff of two short texts (a bullet or a sentence), for places where the server sends
 * only the before and after. Whitespace runs are kept as their own tokens so the result reads back
 * exactly as either text.
 */
export function wordDiff(before: string, after: string): WordDiff[] {
  const a = before.match(TOKEN) ?? [];
  const b = after.match(TOKEN) ?? [];
  // Longest common subsequence table, from the end so the walk below goes forward.
  const table: number[][] = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      table[i][j] = a[i] === b[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1]);
  const parts: WordDiff[] = [];
  const push = (change: WordDiff["change"], text: string) => {
    const last = parts[parts.length - 1];
    if (last && last.change === change) last.text += text;
    else parts.push({ change, text });
  };
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      push("same", a[i]);
      i++;
      j++;
    } else if (table[i + 1][j] >= table[i][j + 1]) push("removed", a[i++]);
    else push("added", b[j++]);
  }
  while (i < a.length) push("removed", a[i++]);
  while (j < b.length) push("added", b[j++]);
  return parts;
}

/**
 * One change under review. `proposed` is shown first and plain. `changes` (usually a Diff) and
 * `why` (reasons, flags, evidence) follow as the change log; `original` is folded behind a toggle.
 * `notice` is shown above everything when the reader must see it before the proposal, such as a
 * conflict with wording edited since.
 */
export default function ChangeView({
  proposed,
  proposedLabel = "Proposed",
  changes,
  why,
  original,
  originalLabel = "Original",
  notice,
  children,
}: {
  proposed: ReactNode;
  proposedLabel?: string;
  changes?: ReactNode;
  why?: ReactNode;
  original?: ReactNode;
  originalLabel?: string;
  notice?: ReactNode;
  /** Actions for the change (Use, Undo…), placed after the proposal and its log. */
  children?: ReactNode;
}) {
  const hasLog = Boolean(changes || why || original != null);
  return (
    <div className="change-view">
      {notice}
      <div className="change-proposed" role="group" aria-label={proposedLabel}>
        <span className="change-label">{proposedLabel}</span>
        <div className="change-proposed-text">{proposed}</div>
      </div>
      {hasLog && (
        <div className="change-log" role="group" aria-label="Change log">
          {changes && (
            <div className="change-log-row">
              <span className="change-label">What changed</span>
              <div>{changes}</div>
            </div>
          )}
          {why && (
            <div className="change-log-row">
              <span className="change-label">Why</span>
              <div>{why}</div>
            </div>
          )}
          {original != null && (
            <details className="change-original">
              <summary>{originalLabel}</summary>
              <div className="change-original-text">{original}</div>
            </details>
          )}
        </div>
      )}
      {children}
    </div>
  );
}
