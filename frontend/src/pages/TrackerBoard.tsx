import { useState } from "react";
import { Link } from "react-router";
import { api, type Application, type Status } from "../api";
import { Badge, Button, ErrorNote, Menu, preparationLabel } from "../kit";
import { setPreferences, usePreferences } from "../shell/prefs";

/**
 * The application tracker as a board. Columns map the actual statuses; moving a card records a
 * status through the ordinary status change, which never sends, submits or makes a receipt.
 * Within a column: pinned cards first, then the student's manual order, then the rest by when
 * the student last opened them. Background updates never reorder the board.
 */
export const COLUMNS: { key: string; label: string; statuses: Status[]; move?: Status }[] = [
  { key: "todo", label: "Not started", statuses: ["not-started"], move: "not-started" },
  { key: "active", label: "In progress", statuses: ["in-progress"], move: "in-progress" },
  { key: "applied", label: "Submitted", statuses: ["submitted"], move: "submitted" },
  { key: "interview", label: "Interview", statuses: ["interview"], move: "interview" },
  { key: "offer", label: "Offered", statuses: ["offered"], move: "offered" },
  { key: "closed", label: "Closed", statuses: ["rejected", "withdrawn"] },
];

/** Where a card's menu can move it: every column, and the two ways an application closes. */
const MOVES: { status: Status; label: string }[] = [
  ...COLUMNS.flatMap((column) => (column.move ? [{ status: column.move, label: column.label }] : [])),
  { status: "rejected", label: "Rejected" },
  { status: "withdrawn", label: "Withdrawn" },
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

/** Brings the date question clear of the bar at the bottom of the window. */
const intoView = (form: HTMLFormElement | null) => form?.scrollIntoView?.({ block: "center" });

export default function TrackerBoard({ items, onChanged, badge, when }: {
  items: Application[];
  onChanged: () => void;
  when?: (a: Application) => string | null;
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
    const target = COLUMNS.find((column) => column.statuses.includes(status))!.key;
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
      <div className="board" role="list" aria-label="Applications board"
        style={{ gridTemplateColumns: COLUMNS.map((column) => (items.some((a) => columnFor(a) === column.key) ? "minmax(210px, 2fr)" : "minmax(90px, 1fr)")).join(" ") }}>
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
                  }}>Sort by recent</button>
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
                      <div className="board-card-head">
                        <Link className="grow" to={`/applications/${a.application_id}`}>{pinned && <span title="Pinned">★ </span>}{a.title}</Link>
                        <Menu label={`Actions for ${a.title}`}>
                          {MOVES.filter((target) => target.status !== a.status || a.archived).map((target) => (
                            <button key={target.status} type="button" onClick={() => request(a, target.status)}>Move to {target.label}</button>
                          ))}
                          <hr />
                          <button type="button" onClick={() => togglePin(a.application_id)}>{pinned ? "Unpin" : "Pin to the top"}</button>
                          {!pinned && position > 0 && (
                            <button type="button" onClick={() => reorder(column.key, list, a.application_id, -1)}>Move up</button>
                          )}
                          {!pinned && position < list.length - 1 && (
                            <button type="button" onClick={() => reorder(column.key, list, a.application_id, 1)}>Move down</button>
                          )}
                        </Menu>
                      </div>
                      {a.opportunity?.organization && <div className="small muted">{a.opportunity.organization}</div>}
                      {when?.(a) && <div className="small">{when(a)}</div>}
                      {a.archived ? <Badge tone="neutral">Archived</Badge> : a.preparation && (() => {
                        const shown = badge?.(a) ?? { text: preparationLabel(a.preparation.status), tone: "neutral" as const };
                        return <Badge tone={shown.tone}>{shown.text}</Badge>;
                      })()}
                      {asking?.id === a.application_id && (
                        <form className="row small" ref={intoView} onSubmit={(event) => {
                          event.preventDefault();
                          setAsking(null);
                          void move(a, asking.status, interviewOn ? { interview_on: interviewOn } : {});
                        }}>
                          <label>Interview date <input type="date" value={interviewOn} autoFocus onChange={(event) => setInterviewOn(event.target.value)} /></label>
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
