/**
 * Check the larger view of a result, and the name of a downloaded file.
 *
 * This is P23 in docs/known-problems.md. The page only got the first 20 rows of a
 * result. Now the user can open the full result, which is read some rows at a time,
 * and download it as a file.
 *
 * The page calculates nothing here. So these checks are about what it puts under each
 * other: every row once, in the order of the result, written like the sample.
 *
 * The replies mirror what `page_of_rows` in
 * `backend/.../execution/results/full_result.py` sends.
 *
 * Run with:  npm run verify:full-result
 */

import { execFileSync } from "node:child_process";
import { mkdtempSync, cpSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

/* ---------------- compile the real modules for Node ---------------- */

const workspace = mkdtempSync(join(tmpdir(), "full-result-"));
const SOURCES = {
  "full-result.ts": "lib/data-analysis/execution/full-result.ts",
  "result-preview.ts": "lib/data-analysis/execution/result-preview.ts",
  "format.ts": "lib/data-analysis/format.ts",
  "download.ts": "lib/data-analysis/sheet/download.ts",
};
// tsc runs here without the app's tsconfig paths, so aliases become relative.
const ALIASES = {
  "@/lib/data-analysis/execution/execution-types": "./execution-types",
  "@/lib/data-analysis/execution/result-preview": "./result-preview",
  "@/lib/data-analysis/format": "./format",
  "@/lib/data-analysis/sheet/download": "./download",
};
for (const [name, path] of Object.entries(SOURCES)) {
  cpSync(path, join(workspace, name));
  let source = readFileSync(join(workspace, name), "utf8");
  for (const [alias, relative] of Object.entries(ALIASES)) {
    source = source.replaceAll(alias, relative);
  }
  if (source.includes('"@/')) throw new Error(`${name} now needs another module`);
  writeFileSync(join(workspace, name), source, "utf8");
}
// The real file needs the type of a run, which needs half of the page.
writeFileSync(
  join(workspace, "execution-types.ts"),
  `export type PlanDataType =
  | "string" | "integer" | "decimal" | "currency" | "percentage"
  | "date" | "datetime" | "period" | "boolean" | "category";
export interface PlanColumn {
  key: string; label: string; data_type: PlanDataType;
  unit: string | null; nullable: boolean;
}
export interface SentencePart {
  value: string | number | boolean | null; data_type: PlanDataType | null;
}
export interface ResultPreview {
  row_count: number; preview_row_count: number; truncated: boolean;
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
  sentence?: SentencePart[];
}
export interface ResultRowsPage {
  row_count: number; offset: number; next_offset: number | null;
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
}
`,
  "utf8",
);

execFileSync(
  "./node_modules/.bin/tsc",
  [
    "--target", "es2022",
    "--module", "es2022",
    "--moduleResolution", "bundler",
    "--lib", "es2022,dom",
    "--strict",
    "--outDir", join(workspace, "out"),
    ...Object.keys(SOURCES).map((name) => join(workspace, name)),
    join(workspace, "execution-types.ts"),
  ],
  { stdio: "inherit" },
);

// tsc emits extensionless relative imports; Node's ESM loader requires them.
for (const name of readdirSync(join(workspace, "out")).filter((f) => f.endsWith(".js"))) {
  const file = join(workspace, "out", name);
  writeFileSync(
    file,
    readFileSync(file, "utf8").replace(/from "(\.\/[\w.-]+)"/g, (whole, path) =>
      path.endsWith(".js") ? whole : `from "${path}.js"`,
    ),
    "utf8",
  );
}
writeFileSync(join(workspace, "out", "package.json"), '{ "type": "module" }');

const {
  MAX_CELLS_ON_THE_PAGE,
  RESULT_FILES,
  addRows,
  canShowMore,
  describeFullResult,
  resultFileName,
  resultProblem,
  stoppedEarly,
} = await import(pathToFileURL(join(workspace, "out", "full-result.js")).href);
const { buildPreviewTable } = await import(
  pathToFileURL(join(workspace, "out", "result-preview.js")).href
);

const failures = [];
let checks = 0;

function check(label, actual, expected) {
  checks += 1;
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) failures.push(`${label}\n  expected: ${e}\n  actual:   ${a}`);
}

/* ---------------- made-up replies ---------------- */

const SCHEMA = [
  { key: "c_0001", label: "Region", data_type: "string", unit: null, nullable: false },
  { key: "c_0002", label: "Orders", data_type: "integer", unit: null, nullable: false },
  { key: "c_0003", label: "Revenue", data_type: "currency", unit: "USD", nullable: true },
  { key: "c_0004", label: "Opened", data_type: "date", unit: null, nullable: true },
];
const KEYS = SCHEMA.map((column) => column.key);

/** Row `index` of the made-up result. Every row is different, so a mix-up shows. */
const rowAt = (index) => ({
  c_0001: `Region ${index + 1}`,
  c_0002: 1000 + index,
  c_0003: index % 7 === 3 ? null : index * 1.5,
  c_0004: "2026-01-15",
});

/** One reply: `count` rows from `offset` on, of a result with `total` rows. */
function reply(offset, count, total, columns = KEYS, row = rowAt) {
  return {
    row_count: total,
    offset,
    next_offset: offset + count < total ? offset + count : null,
    columns,
    rows: Array.from({ length: count }, (_, index) => row(offset + index)),
  };
}

const textOf = (result) => result.rows.map((row) => row.map((cell) => cell.text));

/* ---------------- the first rows ---------------- */

let result = addRows(null, reply(0, 200, 450), SCHEMA);
check("the first reply holds the first rows", result.rows.length, 200);
check("the columns read as labels", result.columns.map((c) => c.label), [
  "Region", "Orders", "Revenue", "Opened",
]);
check("numbers are on the right", result.columns.map((c) => c.align), [
  "start", "end", "end", "start",
]);
check("a row is written for its columns", textOf(result)[1], [
  "Region 2", "1,001", "1.50", "Jan 15, 2026",
]);
check("an empty cell is a dash", result.rows[3][2], { text: "—", align: "end", muted: true });
check("it says how much is on the screen", describeFullResult(result), "Showing 200 of 450 rows");
check("there is more to show", canShowMore(result), true);
check("the page didn't stop by itself", stoppedEarly(result), false);

// The sample and the larger view must show a value in the same way.
const sample = buildPreviewTable(
  { row_count: 450, preview_row_count: 20, truncated: true, columns: KEYS, rows: reply(0, 20, 450).rows },
  SCHEMA,
);
check("the first 20 rows read like the sample", textOf(result).slice(0, 20), textOf(sample));
check("under the same columns", result.columns, sample.columns);

/* ---------------- more rows ---------------- */

const firstRow = result.rows[0];
result = addRows(result, reply(200, 200, 450), SCHEMA);
check("the next rows go under them", result.rows.length, 400);
check("in the order of the result", [199, 200, 399].map((i) => result.rows[i][0].text), [
  "Region 200", "Region 201", "Region 400",
]);
check("the rows that were there are left alone", result.rows[0] === firstRow, true);
check("still not all of them", describeFullResult(result), "Showing 400 of 450 rows");

check("the same rows twice are added once", addRows(result, reply(200, 200, 450), SCHEMA) === result, true);
check("rows from further on are left out", addRows(result, reply(600, 50, 700), SCHEMA) === result, true);
check("and so are rows from the start", addRows(result, reply(0, 200, 450), SCHEMA) === result, true);

result = addRows(result, reply(400, 50, 450), SCHEMA);
check("the last rows", result.rows.length, 450);
check("the last one is the last of the result", result.rows[449][0].text, "Region 450");
check("then it only says how many there are", describeFullResult(result), "450 rows");
check("and there is nothing more to show", canShowMore(result), false);
check("that isn't stopping early", stoppedEarly(result), false);

/* ---------------- small and odd results ---------------- */

const small = addRows(null, reply(0, 45, 45), SCHEMA);
check("a result that fits in one reply", describeFullResult(small), "45 rows");
check("has nothing more", canShowMore(small), false);
check("one row", describeFullResult(addRows(null, reply(0, 1, 1), SCHEMA)), "1 row");
check("no rows", describeFullResult(addRows(null, reply(0, 0, 0), SCHEMA)), "No rows");
check("no rows have nothing more", canShowMore(addRows(null, reply(0, 0, 0), SCHEMA)), false);

// The stored result decides, not the number that came with it.
const shorter = addRows(null, { ...reply(0, 30, 30), row_count: 45 }, SCHEMA);
check("a result that ends before its count says what is there", describeFullResult(shorter), "30 rows");
const longer = addRows(null, { ...reply(0, 200, 450), row_count: 450 }, SCHEMA);
const grown = addRows(longer, { ...reply(200, 200, 900), row_count: 900 }, SCHEMA);
check("a count that grows is followed", describeFullResult(grown), "Showing 400 of 900 rows");

const bare = addRows(null, reply(0, 2, 2));
check("without the schema, the keys are the headers", bare.columns.map((c) => c.label), KEYS);
check("and a value is shown as it came", textOf(bare)[0], ["Region 1", "1,000", "0", "2026-01-15"]);

const cut = `${"x".repeat(120)}…`;
check(
  "text that the backend cut keeps its mark",
  addRows(null, reply(0, 1, 1, ["c_0001"], () => ({ c_0001: cut })), SCHEMA).rows[0][0].text,
  cut,
);
check(
  "text that looks like a formula is text",
  addRows(null, reply(0, 1, 1, ["c_0001"], () => ({ c_0001: "'=1+1" })), SCHEMA).rows[0][0].text,
  "'=1+1",
);
// A sheet without years stores February as "month-02". A downloaded file names it too.
const MONTHS = [{ key: "m", label: "Month", data_type: "period", unit: null, nullable: true }];
const months = ["month-02", "2025-02", "2025 Q1"];
check(
  "a month is written like in the sample",
  textOf(addRows(null, reply(0, 3, 3, ["m"], (index) => ({ m: months[index] })), MONTHS)),
  [["February"], ["Feb 2025"], ["2025 Q1"]],
);

/* ---------------- a result that is too big for the page ---------------- */

// 100 columns, so one reply of 200 rows is 20,000 cells.
const WIDE = Array.from({ length: 100 }, (_, index) => `w_${index}`);
const wideRow = (index) => Object.fromEntries(WIDE.map((key) => [key, index]));
let wide = addRows(null, reply(0, 200, 5000, WIDE, wideRow));
check("a wide result starts like any other", canShowMore(wide), true);
wide = addRows(wide, reply(200, 200, 5000, WIDE, wideRow));
check("the page holds this many cells at most", wide.rows.length * WIDE.length, MAX_CELLS_ON_THE_PAGE);
check("then it stops asking", canShowMore(wide), false);
check("and says so", stoppedEarly(wide), true);
check(
  "with what to do instead",
  describeFullResult(wide),
  "Showing 400 of 5,000 rows. The page stops here. Download the file to get all 5,000.",
);

let exact = addRows(null, reply(0, 200, 400, WIDE, wideRow));
exact = addRows(exact, reply(200, 200, 400, WIDE, wideRow));
check("a result that ends right there didn't stop early", stoppedEarly(exact), false);
check("it is simply all there", describeFullResult(exact), "400 rows");

// 5 columns: 40 replies of 200 rows.
const FIVE = ["a", "b", "c", "d", "e"];
const fiveRow = (index) => Object.fromEntries(FIVE.map((key) => [key, index]));
let narrow = null;
let replies = 0;
while (narrow === null || canShowMore(narrow)) {
  narrow = addRows(narrow, reply(narrow?.rows.length ?? 0, 200, 50_000, FIVE, fiveRow));
  replies += 1;
  if (replies > 100) break;
}
check("5 columns stop at 8,000 rows", [narrow.rows.length, replies], [8000, 40]);
check("every one of them once, in order", narrow.rows.every((row, index) => row[0].text === index.toLocaleString("en-US")), true);

/* ---------------- the file ---------------- */

check("the menu offers Excel first, then CSV", RESULT_FILES, [
  { kind: "xlsx", label: "Excel file (.xlsx)" },
  { kind: "csv", label: "CSV file (.csv)" },
]);
check("a file is named after its question", resultFileName("Compare sales by region", "xlsx"), "Compare sales by region.xlsx");
check("a question mark can't be in a name", resultFileName("Which region has the highest sales?", "csv"), "Which region has the highest sales.csv");
check(
  "nor can a slash, a colon or quotes",
  resultFileName('Sales 2024/2025: "North" & South', "xlsx"),
  "Sales 2024 2025 North South.xlsx",
);
check("a dot at the end doesn't double", resultFileName("Show sales by region.", "xlsx"), "Show sales by region.xlsx");
check("a path can't be made", resultFileName("../../etc/passwd", "csv"), "etc passwd.csv");
check("a new line is a space", resultFileName("sales\nby region", "csv"), "sales by region.csv");
check("a question in another script gets a plain name", resultFileName("क्षेत्र के अनुसार बिक्री", "xlsx"), "result.xlsx");
check("so does an empty one", resultFileName("   ", "csv"), "result.csv");
check("and only dots", resultFileName("...", "csv"), "result.csv");
check("a dot at the start would hide the file", resultFileName(".sales", "csv"), "sales.csv");
check("a long question is cut", resultFileName("sales ".repeat(60), "xlsx").length, 85);
check(
  "and a cut after a space doesn't leave the space",
  resultFileName(`${"x".repeat(79)} and more`, "xlsx"),
  `${"x".repeat(79)}.xlsx`,
);

/* ---------------- when it can't be read ---------------- */

const TOO_BIG = "This result is too big for an Excel file. Download it as CSV.";
check("the backend's words about a file that is too big are shown", resultProblem("file", 413, TOO_BIG), TOO_BIG);
check("without words, it says what failed", resultProblem("file", 413, ""), "The file couldn't be downloaded. Try again.");
for (const status of [404, 409]) {
  for (const what of ["rows", "file"]) {
    check(
      `a result that is gone (${status}, ${what})`,
      resultProblem(what, status, "this execution has not published a result"),
      "This result isn't stored anymore. Ask the question again.",
    );
  }
}
check(
  "words that aren't for the user stay out",
  resultProblem("rows", 503, "Analysis execution history is temporarily unavailable"),
  "The rows couldn't be loaded. Try again.",
);
check("no answer at all, for the rows", resultProblem("rows", null), "The rows couldn't be loaded. Try again.");
check("no answer at all, for the file", resultProblem("file", null), "The file couldn't be downloaded. Try again.");

/* ------------------------------------------------------------------ */

for (const failure of failures) console.error(`FAIL ${failure}\n`);
if (failures.length > 0) {
  console.error(`${failures.length} of ${checks} full-result checks failed.`);
  process.exit(1);
}
console.log(`All ${checks} full-result checks passed.`);
