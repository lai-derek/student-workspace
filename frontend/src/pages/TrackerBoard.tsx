import { useState } from "react";
import { Link } from "react-router";
import { api, type Application, type Status } from "../api";
import { Badge, Button, ErrorNote, preparationLabel } from "../kit";
import { setPreferences, usePreferences } from "../shell/prefs";

/**
 * The application tracker as a board. Columns map the actual statuses; moving a card records a
 * status through the ordinary status change, which never sends, submits or makes a receipt.
 * Within a column: pinned cards first, then the student's manual order, then the rest by when
 * the student last opened them. Background updates never reorder the board.
 */
export const COLUMNS: { key: string; label: string; statuses: Status[]; move?: Status }[] = [
  { key: "todo", label: "To start", statuses: ["not-started"], move: "not-started" },
  { key: "active", label: "In progress", statuses: ["in-progress"], move: "in-progress" },
  { key: "applied", label: "Applied", statuses: ["submitted"], move: "submitted" },
  { key: "interview", label: "Interview", statuses: ["interview"], move: "interview" },
  { key: "offer", label: "Offer", statuses: ["offered"], move: "offered" },
  { key: "closed", label: "Closed", statuses: ["rejected", "withdrawn"] },
];

export function columnOf(a: Application): string {
  if (a.archived) return "closed";
  return COLUMNS.find((column) => column.statuses.includes(a.status))?.key ?? "closed";
}

export function ordered(items: Application[], column: string, prefs: {
  tracker_pins: string[]; tracker_order: Record<string, string[]>; tracker_opened: Record<string, string>;
}): Application[] {
  const pins = prefs.tracker_pins;
  const manual = prefs.tracker_order[column] ?? [];
  const rank = (a: Application) => {
    const pinned = pins.indexOf(a.application_id);
    if (pinned >= 0) return [0, pinned] as const;
    const placed = manual.indexOf(a.application_id);
    if (placed >= 0) return [1, placed] as const;
    return [2, 0] as const;
  };
  return [...items].sort((a, b) => {
    const [ga, ia] = rank(a), [gb, ib] = rank(b);
    if (ga !== gb) return ga - gb;
    if (ga < 2) return ia - ib;
    // Unranked: most recently opened by the student first, then a stable order.
    const oa = prefs.tracker_opened[a.application_id] ?? "", ob = prefs.tracker_opened[b.application_id] ?? "";
    return ob.localeCompare(oa) || a.application_id.localeCompare(b.application_id);
  });
}

const today = () => {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
};

export default function TrackerBoard({ items, onChanged, badge }: {
  items: Application[];
  onChanged: () => void;
  badge?: (a: Application) => { text: string; tone: "ok" | "warning" | "error" | "neutral" } | null;
}) {
  const { prefs } = usePreferences();
  const [moved, setMoved] = useState<Record<string, string>>({}); // shown column while a move saves
  const [asking, setAsking] = useState<{ id: string; status: Status } | null>(null);
  const [interviewOn, setInterviewOn] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState<string | null>(null);

  const columnFor = (a: Application) => moved[a.application_id] ?? columnOf(a);

  async function move(a: Application, status: Status, extra: { interview_on?: string } = {}) {
    const target = COLUMNS.find((column) => column.move === status)!.key;
    setError(null);
    setMoved((now) => ({ ...now, [a.application_id]: target }));
    try {
      // A status change only records what the student did; it never sends anything.
      await api.setStatus(a.application_id, { status, on: today(), ...extra });
      onChanged();
    } catch (reason) {
      setError(`${a.title} stayed in its column: ${reason instanceof Error ? reason.message : "the change wasn't saved."}`);
    } finally {
      setMoved(({ [a.application_id]: _done, ...rest }) => rest);
    }
  }

  function request(a: Application, status: Status) {
    if (status === a.status) return;
    if (status === "interview") { setAsking({ id: a.application_id, status }); setInterviewOn(""); return; }
    void move(a, status);
  }

  function reorder(column: string, list: Application[], id: string, delta: number) {
    const ids = list.map((a) => a.application_id).filter((item) => !prefs.tracker_pins.includes(item));
    const from = ids.indexOf(id);
    const to = Math.max(0, Math.min(ids.length - 1, from + delta));
    if (from < 0 || from === to) return;
    ids.splice(to, 0, ...ids.splice(from, 1));
    void setPreferences({ tracker_order: { ...prefs.tracker_order, [column]: ids } });
  }

  function togglePin(id: string) {
    const pins = prefs.tracker_pins.includes(id) ? prefs.tracker_pins.filter((item) => item !== id) : [...prefs.tracker_pins, id];
    void setPreferences({ tracker_pins: pins });
  }

  return (
    <>
      <ErrorNote error={error} onClose={() => setError(null)} />
      <div className="board" role="list" aria-label="Applications board">
        {COLUMNS.map((column) => {
          const list = ordered(items.filter((a) => columnFor(a) === column.key), column.key, prefs);
          return (
            <section key={column.key} className="board-column" role="listitem" aria-label={`${column.label} (${list.length})`}
              onDragOver={(event) => { if (column.move && dragging) event.preventDefault(); }}
              onDrop={(event) => {
                event.preventDefault();
                const a = items.find((item) => item.application_id === dragging);
                setDragging(null);
                if (a && column.move && columnFor(a) !== column.key) request(a, column.move);
              }}>
              <header className="board-column-head">
                <h3>{column.label} <span className="muted">{list.length}</span></h3>
                {!!prefs.tracker_order[column.key]?.length && (
                  <button type="button" className="link small" onClick={() => {
                    const { [column.key]: _reset, ...rest } = prefs.tracker_order;
                    void setPreferences({ tracker_order: rest });
                  }}>Reset to recent</button>
                )}
              </header>
              <ol className="board-cards">
                {list.map((a, position) => {
                  const pinned = prefs.tracker_pins.includes(a.application_id);
                  return (
                    <li key={a.application_id} className="board-card" draggable
                      onDragStart={() => setDragging(a.application_id)} onDragEnd={() => setDragging(null)}
                      onDragOver={(event) => { if (dragging && dragging !== a.application_id && columnFor(items.find((item) => item.application_id === dragging)!) === column.key) event.preventDefault(); }}
                      onDrop={(event) => {
                        const source = list.find((item) => item.application_id === dragging);
                        if (!source) return; // a card from another column is a status move, handled by the column
                        event.preventDefault();
                        event.stopPropagation();
                        setDragging(null);
                        reorder(column.key, list, source.application_id, position - list.indexOf(source));
                      }}>
                      <div className="row">
                        <Link className="grow" to={`/applications/${a.application_id}`}>{a.title}</Link>
                        <button type="button" className="icon-btn" aria-pressed={pinned}
                          aria-label={pinned ? `Unpin ${a.title}` : `Pin ${a.title}`} onClick={() => togglePin(a.application_id)}>
                          {pinned ? "★" : "☆"}
                        </button>
                      </div>
                      {a.opportunity?.organization && <div className="small muted">{a.opportunity.organization}</div>}
                      {a.preparation && (() => {
                        const shown = badge?.(a) ?? { text: preparationLabel(a.preparation.status), tone: "neutral" as const };
                        return <Badge tone={shown.tone}>{shown.text}</Badge>;
                      })()}
                      <div className="row small board-card-actions">
                        <label className="sr-only" htmlFor={`move-${a.application_id}`}>Move {a.title} to</label>
                        <select id={`move-${a.application_id}`} value="" onChange={(event) => {
                          if (event.target.value) request(a, event.target.value as Status);
                        }}>
                          <option value="">Move to…</option>
                          {COLUMNS.filter((target) => target.move && target.key !== columnFor(a)).map((target) => (
                            <option key={target.key} value={target.move}>{target.label}</option>
                          ))}
                        </select>
                        {!pinned && (
                          <>
                            <button type="button" className="icon-btn" aria-label={`Move ${a.title} up`} disabled={position === 0}
                              onClick={() => reorder(column.key, list, a.application_id, -1)}>↑</button>
                            <button type="button" className="icon-btn" aria-label={`Move ${a.title} down`} disabled={position === list.length - 1}
                              onClick={() => reorder(column.key, list, a.application_id, 1)}>↓</button>
                          </>
                        )}
                      </div>
                      {asking?.id === a.application_id && (
                        <form className="row small" onSubmit={(event) => {
                          event.preventDefault();
                          setAsking(null);
                          void move(a, asking.status, interviewOn ? { interview_on: interviewOn } : {});
                        }}>
                          <label>Interview date <input type="date" value={interviewOn} onChange={(event) => setInterviewOn(event.target.value)} /></label>
                          <Button size="small" type="submit">Move</Button>
                          <Button size="small" variant="ghost" onClick={() => setAsking(null)}>Cancel</Button>
                        </form>
                      )}
                    </li>
                  );
                })}
              </ol>
            </section>
          );
        })}
      </div>
    </>
  );
}
