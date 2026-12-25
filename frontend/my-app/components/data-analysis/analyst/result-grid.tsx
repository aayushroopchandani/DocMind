"use client";

import { memo } from "react";
import {
  columnHeading,
  type PreviewCell,
  type PreviewColumn,
} from "@/lib/data-analysis/execution/result-preview";
import { cn } from "@/lib/utils";

/**
 * The rows of a result as a table. The sample under an answer and the larger view of
 * the full result both use it, so that they can't show a value in two ways.
 *
 * The column names stay at the top while the rows scroll. They need a background for
 * that, and it has to be the one of the surface that the table is on.
 */

interface Props {
  columns: readonly PreviewColumn[];
  rows: readonly PreviewCell[][];
  /** The background of the column names: the one of the card, or of the dialog. */
  headClassName?: string;
  /** How wide a cell can get before its text is cut. The larger view has more room. */
  cellClassName?: string;
}

export function ResultGrid({
  columns,
  rows,
  headClassName = "bg-card",
  cellClassName = "max-w-56",
}: Props) {
  return (
    <table className="w-full border-collapse text-xs">
      <thead className={cn("sticky top-0 z-10", headClassName)}>
        <tr>
          {columns.map((column) => (
            <th
              key={column.key}
              scope="col"
              className={cn(
                "whitespace-nowrap border-b border-border px-2.5 py-1.5 font-medium text-muted-foreground",
                column.align === "end" ? "text-right" : "text-left",
              )}
            >
              {columnHeading(column)}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, rowIndex) => (
          // The rows have no key of their own. They are an ordered part of a
          // result, so the place of a row is its identity.
          <ResultGridRow
            key={rowIndex}
            cells={row}
            columns={columns}
            cellClassName={cellClassName}
          />
        ))}
      </tbody>
    </table>
  );
}

/**
 * One row. The larger view puts new rows under thousands of old ones, and the old
 * ones are the same arrays as before, so React can leave them alone.
 */
const ResultGridRow = memo(function ResultGridRow({
  cells,
  columns,
  cellClassName,
}: {
  cells: readonly PreviewCell[];
  columns: readonly PreviewColumn[];
  cellClassName: string;
}) {
  return (
    <tr className="even:bg-muted/20">
      {cells.map((cell, cellIndex) => (
        <td
          key={columns[cellIndex].key}
          className={cn(
            "truncate px-2.5 py-1.5",
            cellClassName,
            cell.align === "end" ? "text-right tabular-nums" : "text-left",
            cell.muted ? "text-muted-foreground/60" : "text-foreground",
          )}
          title={cell.text}
        >
          {cell.text}
        </td>
      ))}
    </tr>
  );
});
