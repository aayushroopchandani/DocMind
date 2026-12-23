import type { IRange } from "@univerjs/core";

/** Converts a zero-based column index to its A1 letter (0 → A, 26 → AA). */
export function columnLabel(index: number): string {
  let label = "";
  let current = index;
  while (current >= 0) {
    label = String.fromCharCode((current % 26) + 65) + label;
    current = Math.floor(current / 26) - 1;
  }
  return label;
}

/** Formats a Univer range as compact A1 notation, e.g. "A1" or "A1:D20". */
export function formatRangeA1(range: IRange): string {
  const start = `${columnLabel(range.startColumn)}${range.startRow + 1}`;
  const end = `${columnLabel(range.endColumn)}${range.endRow + 1}`;
  return start === end ? start : `${start}:${end}`;
}

/**
 * The cells the user picked out, or null when the whole sheet should be used.
 *
 * A sheet always has one cell selected, because that is where the cursor is.
 * Sending it as the table gave the agent a single value, often an empty one. A
 * merged cell is one cell too, so pass it when the selection starts in one.
 */
export function pickedRange(
  range: IRange | undefined,
  mergedCell?: IRange,
): string | null {
  if (!range) return null;
  const endRow = mergedCell?.endRow ?? range.startRow;
  const endColumn = mergedCell?.endColumn ?? range.startColumn;
  const isOneCell = range.endRow <= endRow && range.endColumn <= endColumn;
  return isOneCell ? null : formatRangeA1(range);
}
