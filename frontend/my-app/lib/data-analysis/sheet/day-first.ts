/**
 * Dates that start with the day, such as 05/01/2025 for 5 January.
 *
 * Kept apart from Univer, so that it can be checked on its own.
 */

const DAY_FIRST =
  /^(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})(\s+\d{1,2}:\d{2}(?::\d{2})?)?$/;

/**
 * Whether people with this language write the day before the month.
 *
 * The backend has the same rule for dates that are text, in `sheet_dates.py`.
 */
export function writesDayFirst(language: string): boolean {
  const [name, ...others] = language.split("-");
  const monthFirst =
    others.some((part) => ["US", "CA", "PH"].includes(part.toUpperCase())) ||
    ["ja", "ko", "zh"].includes(name) ||
    language === "en";
  return !monthFirst;
}

/** Write 05/01/2025 as 2025-01-05, which can only mean one day. Other text stays. */
export function clearDate(text: string): string {
  const [, day, , month, year, time = ""] = DAY_FIRST.exec(text.trim()) ?? [];
  if (!year) return text;
  // 25 is 2025 and 85 is 1985, as in Excel.
  const century = year.length === 4 ? "" : Number(year) < 30 ? "20" : "19";
  const written = `${century}${year}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
  const date = new Date(`${written}T00:00:00Z`);
  // 31 February rolls over to March, so it isn't the same day any more.
  const exists = !Number.isNaN(date.getTime()) && date.toISOString().startsWith(written);
  return exists ? written + time : text;
}
