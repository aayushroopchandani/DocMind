/**
 * Every row of a result, for the table that the user opens (P23 in
 * docs/known-problems.md).
 *
 * The sample under an answer stops at 20 rows. The larger view reads the stored
 * result itself, some rows at a time, and puts them under each other here. The
 * backend decides how many rows one reply holds.
 *
 * Nothing is calculated here. The rows arrive written like the sample, so both tables
 * show a value the same way.
 *
 * Kept out of the components so that it can be checked on its own
 * (`npm run verify:full-result`).
 */

import type {
  PlanColumn,
  ResultRowsPage,
} from "@/lib/data-analysis/execution/execution-types";
import {
  describeShownRows,
  previewColumns,
  previewRows,
  type PreviewCell,
  type PreviewColumn,
} from "@/lib/data-analysis/execution/result-preview";
import { formatCount } from "@/lib/data-analysis/format";
import { safeFileName } from "@/lib/data-analysis/sheet/download";

/**
 * The page stops asking for rows at about this many cells: 8,000 rows of 5 columns.
 * More of them make the page slow, and the file has every row anyway.
 */
export const MAX_CELLS_ON_THE_PAGE = 40_000;

/** The rows of a result that the page has read so far. */
export interface FullResult {
  columns: PreviewColumn[];
  rows: PreviewCell[][];
  /** The size of the whole result. */
  totalRows: number;
  /** Where the next rows start, or `null` after the last one. */
  nextOffset: number | null;
}

/**
 * Put the next rows under the ones that are already there.
 *
 * A reply that doesn't start where the table ends is left out, so that a row can
 * never be shown twice: a second click can ask for the same rows again.
 */
export function addRows(
  result: FullResult | null,
  page: ResultRowsPage,
  schema: readonly PlanColumn[] = [],
): FullResult {
  if (result === null) {
    const columns = previewColumns(page.columns, schema);
    return {
      columns,
      rows: previewRows(page.rows, columns),
      totalRows: page.row_count,
      nextOffset: page.next_offset,
    };
  }
  if (page.offset !== result.rows.length) return result;
  return {
    columns: result.columns,
    rows: [...result.rows, ...previewRows(page.rows, result.columns)],
    totalRows: page.row_count,
    nextOffset: page.next_offset,
  };
}

/** Whether the page has as many rows as it shows, although the result has more. */
export function stoppedEarly(result: FullResult): boolean {
  return (
    result.nextOffset !== null &&
    result.rows.length * Math.max(1, result.columns.length) >= MAX_CELLS_ON_THE_PAGE
  );
}

/** Whether the user can ask for more rows. */
export function canShowMore(result: FullResult): boolean {
  return result.nextOffset !== null && !stoppedEarly(result);
}

/** How much of the result is on the screen: "Showing 200 of 1,234 rows". */
export function describeFullResult(result: FullResult): string {
  // The last rows can only be counted once they are read.
  const total =
    result.nextOffset === null ? result.rows.length : result.totalRows;
  const shown = describeShownRows(result.rows.length, total);
  if (!stoppedEarly(result)) return shown;
  return `${shown}. The page stops here. Download the file to get all ${formatCount(total)}.`;
}

/** The files that a result can be downloaded as, in the words of the menu. */
export const RESULT_FILES = [
  { kind: "xlsx", label: "Excel file (.xlsx)" },
  { kind: "csv", label: "CSV file (.csv)" },
] as const;

/** Name a downloaded result after its question: "Compare sales by region.xlsx". */
export function resultFileName(question: string, kind: "xlsx" | "csv"): string {
  const name = safeFileName(question, "result")
    .replace(/\s+/g, " ")
    // Windows refuses a name that ends with a dot or a space, and a name that
    // starts with a dot is a hidden file elsewhere.
    .replace(/^[. ]+|[. ]+$/g, "");
  return `${name || "result"}.${kind}`;
}

/**
 * What to tell the user when the rows or the file can't be read.
 *
 * `status` is the answer's HTTP status, or `null` if no answer came. Only a 413 has
 * words for the user: it says which file to take instead.
 */
export function resultProblem(
  what: "rows" | "file",
  status: number | null,
  message = "",
): string {
  if (status === 413 && message) return message;
  if (status === 404 || status === 409) {
    return "This result isn't stored anymore. Ask the question again.";
  }
  return what === "rows"
    ? "The rows couldn't be loaded. Try again."
    : "The file couldn't be downloaded. Try again.";
}
