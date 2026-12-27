import { useMemo, useState } from "react";
import type { BoardItem, ExploreItem, RecommendedItem } from "./client";
import { reliablePay, workSummary } from "./cardFormat";
import { day, FitNotes } from "./parts";

type Item = BoardItem | ExploreItem | RecommendedItem;
type Column = "role" | "company" | "pay" | "location" | "date" | "deadline" | "fit";

const COLUMNS: [Column, string][] = [
  ["role", "Role"], ["company", "Company"], ["pay", "Pay"], ["location", "Location"], ["date", "Posted"], ["deadline", "Deadline"], ["fit", "Fit"],
];

function deadlineOf(item: Item): { date: string } | null {
  const any = item as Partial<BoardItem & ExploreItem & RecommendedItem>;
  const date = any.deadline?.date ?? any.stated_deadline ?? any.exact_deadline;
  return date ? { date } : null;
}

/** When it was posted, or else when a check first found it. */
function dateOf(item: Item): string | null {
  const any = item as Partial<BoardItem & ExploreItem & RecommendedItem>;
  return any.posted_on ?? any.found_at ?? any.first_seen ?? null;
}

function shortDay(value: string | null): string {
  return (day(value) ?? "").replace(`, ${new Date().getFullYear()}`, "");
}

function cell(item: Item, column: Column): string {
  const any = item as Partial<BoardItem & ExploreItem & RecommendedItem>;
  switch (column) {
    case "role": return item.title ?? "Untitled opportunity";
    case "company": return item.organization ?? "";
    case "pay": return reliablePay(any.card_pay ?? any.compensation_text) ?? "";
    case "location": return any.card_location ?? any.location_text ?? "";
    case "date": return dateOf(item) ? `${any.posted_on ? "" : "Found "}${shortDay(dateOf(item))}` : "";
    case "deadline": return day(deadlineOf(item)?.date) ?? "";
    case "fit": {
      // "Uncertain" and matched words say little here; the open role gives the reasons.
      if (any.assessment) return any.assessment.assessment === "uncertain" ? "" : `${any.assessment.assessment[0].toUpperCase()}${any.assessment.assessment.slice(1)}`;
      return any.eligibility?.conclusion?.replace(/_/g, " ") ?? "";
    }
  }
}

function summary(item: Item): string | null {
  const any = item as Partial<BoardItem & ExploreItem & RecommendedItem>;
  return workSummary({
    work_summary: any.card_work ?? any.work_summary,
    description_excerpt: any.description_excerpt,
    requirements_text: any.requirements_text,
  });
}

/**
 * Opportunities as a sortable table. Sorting reorders the rows on this page only, and says so:
 * the server's order across the whole result set stays as it is. A row opens the detail pane.
 */
export default function OpportunityTable({ items, selected, total, onSelect }: {
  items: Item[];
  selected: string | null;
  total: number;
  onSelect: (id: string) => void;
}) {
  // A column nothing on this page fills only takes room.
  const columns = COLUMNS.filter(([column]) => column === "role" || items.some((item) => cell(item, column)
    || (column === "fit" && (item.excluded_by || item.plan_overlaps?.length))));
  const [sort, setSort] = useState<{ column: Column; ascending: boolean } | null>(null);
  const rows = useMemo(() => {
    if (!sort) return items;
    const blank = (value: string) => (value ? 0 : 1);
    return [...items].sort((a, b) => {
      const value = (item: Item) => (sort.column === "deadline" ? deadlineOf(item)?.date ?? "" : sort.column === "date" ? dateOf(item) ?? "" : cell(item, sort.column));
      const x = value(a), y = value(b);
      // Missing values stay last in either direction.
      return blank(x) - blank(y) || (sort.ascending ? 1 : -1) * x.localeCompare(y, undefined, { numeric: true });
    });
  }, [items, sort]);
  return (
    <div className="table-wrap opps-table">
      {sort && total > items.length && (
        <p className="small muted" role="status">Sorted within this page ({items.length} of {total}). Other pages keep their order.</p>
      )}
      <table className="data-table">
        <thead>
          <tr>
            {columns.map(([column, label]) => (
              <th key={column} scope="col" data-col={column} aria-sort={sort?.column === column ? (sort.ascending ? "ascending" : "descending") : "none"}>
                <button type="button" className="th-sort" onClick={() => setSort(
                  sort?.column === column ? (sort.ascending ? { column, ascending: false } : null) : { column, ascending: true },
                )}>{label}{sort?.column === column ? (sort.ascending ? " ▲" : " ▼") : ""}</button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((item) => (
            <tr key={item.opportunity_id} className={item.opportunity_id === selected ? "selected" : undefined}
              onClick={() => onSelect(item.opportunity_id)}>
              <td>
                <button type="button" className="row-link card-title-clamp" aria-label={`View ${item.title ?? "untitled opportunity"}`}
                  aria-current={item.opportunity_id === selected ? "true" : undefined}
                  onClick={(event) => { event.stopPropagation(); onSelect(item.opportunity_id); }}>
                  {cell(item, "role")}
                </button>
                {summary(item) && <div className="small muted card-work">{summary(item)}</div>}
              </td>
              {columns.slice(1).map(([column]) => (
                <td key={column} data-col={column} className={column === "company" ? "company-cell" : undefined}>
                  {cell(item, column)}
                  {/* Plan overlaps and exclusion rules stay visible in the list. */}
                  {column === "fit" && <div className="fit-notes"><FitNotes item={item} /></div>}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
