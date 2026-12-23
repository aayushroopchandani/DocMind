/**
 * Check how the page reads the dates in a sheet.
 *
 * This is P31 in docs/known-problems.md. A sheet stores 5 January 2025 as 45662, and only
 * the number format says that it's a date. So this runs the real snapshot code on small
 * sheets that are kept in memory, and looks at what the agent would receive.
 *
 * Run with:  npm run verify:sheet-dates
 */

import { execFileSync } from "node:child_process";
import { copyFileSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

/* ---------------- compile the real modules for Node ---------------- */
// `npm run typecheck` checks the types, so this only has to produce JavaScript.

const workspace = mkdtempSync(join(tmpdir(), "sheet-dates-"));
const snapshotCode = readFileSync("lib/data-analysis/workbook-snapshot.ts", "utf8");
const bridgeImport = "@/lib/data-analysis/univer-bridge";
if (!snapshotCode.includes(bridgeImport)) {
  throw new Error(`workbook-snapshot.ts no longer has: ${bridgeImport}`);
}
writeFileSync(
  join(workspace, "workbook-snapshot.ts"),
  snapshotCode.replace(bridgeImport, "./univer-bridge.js"),
);
writeFileSync(
  join(workspace, "univer-bridge.ts"),
  `const bridge: { api: any } = { api: null };
export function getUniverBridge() { return bridge; }
`,
);
copyFileSync("lib/data-analysis/sheet/day-first.ts", join(workspace, "day-first.ts"));
execFileSync(
  "./node_modules/.bin/tsc",
  [
    "--target", "es2022",
    "--module", "es2022",
    "--moduleResolution", "bundler",
    "--lib", "es2022,dom,dom.iterable",
    "--outDir", join(workspace, "out"),
    ...["workbook-snapshot.ts", "univer-bridge.ts", "day-first.ts"].map((name) =>
      join(workspace, name),
    ),
  ],
  { stdio: "inherit" },
);
writeFileSync(join(workspace, "out", "package.json"), '{ "type": "module" }');
const load = (name) => import(pathToFileURL(join(workspace, "out", name)).href);
const { readFirstRows } = await load("workbook-snapshot.js");
const { getUniverBridge } = await load("univer-bridge.js");
const { clearDate, writesDayFirst } = await load("day-first.js");

/* ---------------- a sheet that lives in memory ---------------- */

/** A number with a format, such as 45662 shown as 2025-01-05. */
const shown = (value, format, formula = "") => ({ value, format, formula });

/** Read a sheet with fewer than 27 columns the way the page does before each question. */
function read(rows) {
  const cells = rows.map((row) =>
    row.map((cell) => (typeof cell === "object" && cell ? cell : shown(cell, ""))),
  );
  const range = {
    getA1Notation: () => `A1:${String.fromCharCode(64 + rows[0].length)}${rows.length}`,
    getRawValues: () => cells.map((row) => row.map((cell) => cell.value)),
    getFormulas: () => cells.map((row) => row.map((cell) => cell.formula)),
    getNumberFormats: () => cells.map((row) => row.map((cell) => cell.format)),
    getCellDataGrid: () => cells,
  };
  const worksheet = {
    getDataRange: () => range,
    getRange: () => range,
    getMergedRanges: () => [],
  };
  getUniverBridge().api = {
    getActiveWorkbook: () => ({ getActiveSheet: () => worksheet }),
  };
  return readFirstRows(rows.length);
}

const kindOf = (cell) => read([["Name"], [cell]]).cell_types[1][0];
const namesOf = (rows) => {
  const { header_row_index, column_headers } = read(rows);
  return header_row_index === null ? null : column_headers;
};

let failed = 0;
function check(name, actual, expected) {
  const passed = JSON.stringify(actual) === JSON.stringify(expected);
  console.log(`${passed ? "ok  " : "FAIL"} ${name}`);
  if (passed) return;
  failed += 1;
  console.log(`       expected ${JSON.stringify(expected)}`);
  console.log(`       got      ${JSON.stringify(actual)}`);
}

/* ---------------- which cells are dates ---------------- */

for (const format of ["yyyy-mm-dd", "dd/mm/yyyy", "mmm-yy", "mmmm", "[$-409]d mmm yyyy", "yyyy-mm-dd hh:mm"]) {
  check(`${format} is a date`, kindOf(shown(45662, format)), "date");
}
check("so is a date from a formula", kindOf(shown(45662, "yyyy-mm-dd", "=DATE(2025,1,5)")), "date");
for (const format of ["h:mm", "[mm]:ss", "h:mm AM/PM", '#,##0.0,,"M"', '0 "days"', "[Red]0.00", ""]) {
  check(`${format || "no format"} is a number`, kindOf(shown(1.5, format)), "number");
}

/* ---------------- names that are dates ---------------- */

const month = (number) => shown(number, "mmm yyyy");
check(
  "months across the top are names",
  namesOf([
    ["Region", month(45658), month(45689), month(45717)],
    ["North", 100, 120, 90],
    ["South", 80, 60, 70],
  ]),
  ["Region", "45658", "45689", "45717"],
);
check(
  "a first row with the first sale isn't",
  namesOf([
    [month(45658), "North"],
    [month(45689), "South"],
  ]),
  null,
);

/* ---------------- dates that are typed day first ---------------- */

const typed = {
  "05/01/2025": "2025-01-05",
  "13/01/2025": "2025-01-13",
  "5.1.25": "2025-01-05",
  "5-1-1985": "1985-01-05",
  "05/01/2025 10:30": "2025-01-05 10:30",
  "31/02/2025": "31/02/2025",
  "01/13/2025": "01/13/2025",
  "2025-01-05": "2025-01-05",
  "5/1": "5/1",
  "12.50": "12.50",
  "Order 05/01/2025": "Order 05/01/2025",
};
check(
  "a typed date can only mean one day",
  Object.fromEntries(Object.keys(typed).map((text) => [text, clearDate(text)])),
  typed,
);
// `test_data_analysis_sheet_dates.py` has the same list for the backend.
const dayFirst = {
  "en-GB": true, "en-IN": true, "en-ZA": true, de: true, "pt-BR": true, sv: true,
  "en-US": false, en: false, "en-CA": false, "es-US": false, "en-PH": false, ja: false,
};
check(
  "who writes the day first",
  Object.fromEntries(Object.keys(dayFirst).map((tag) => [tag, writesDayFirst(tag)])),
  dayFirst,
);

if (failed > 0) {
  console.error(`\n${failed} check(s) failed`);
  process.exit(1);
}
console.log("\nThe page knows which cells are dates, and which day they mean.");
