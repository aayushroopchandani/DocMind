/**
 * Check how a published result sample is presented.
 *
 * The sample arrives already bounded, so nothing here decides what a user may see
 * — only how it reads. That still matters: a currency column rendered with six
 * decimals, an email address rendered as "[redacted]", or a truncated result
 * described as complete would each be wrong in a way no type checker catches.
 *
 * The fixture mirrors what `build_preview` in
 * `backend/.../execution/results/previews.py` actually emits.
 *
 * Run with:  npm run verify:result-preview
 */

import { execFileSync } from "node:child_process";
import { mkdtempSync, cpSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

// A day is the same everywhere, but in America's time zones it used to be shown as the
// day before (P31 in docs/known-problems.md).
process.env.TZ = "America/New_York";

const SCHEMA = [
  { key: "region", label: "Region", data_type: "string", unit: null, nullable: false },
  { key: "orders", label: "Orders", data_type: "integer", unit: null, nullable: false },
  { key: "revenue", label: "Revenue", data_type: "currency", unit: "USD", nullable: false },
  { key: "margin", label: "Margin", data_type: "percentage", unit: null, nullable: true },
  { key: "opened_on", label: "Opened", data_type: "date", unit: null, nullable: true },
  { key: "contact", label: "Contact", data_type: "string", unit: null, nullable: true },
];

const PREVIEW = {
  row_count: 3420,
  preview_row_count: 3,
  truncated: true,
  columns: ["region", "orders", "revenue", "margin", "opened_on", "contact"],
  rows: [
    { region: "North", orders: 1204, revenue: 98211.5, margin: 12.5, opened_on: "2026-01-15T00:00:00", contact: "+49 170 1234567" },
    { region: "South", orders: 87, revenue: 1200, margin: null, opened_on: "2026-02-01T00:00:00", contact: "ana@example.com" },
    // A sparse row: the publisher omits a key when a column had no value.
    { region: "", orders: 0, revenue: 0, opened_on: null },
  ],
  // About all 3,420 rows, so its value isn't in the sample.
  sentence: [
    { value: "West", data_type: "string" },
    { value: " has the highest revenue (USD): ", data_type: null },
    { value: 120500, data_type: "currency" },
    { value: ".", data_type: null },
  ],
};

/* ------------------------------------------------------------------ */

const workspace = mkdtempSync(join(tmpdir(), "result-preview-"));
cpSync("lib/data-analysis/execution/result-preview.ts", join(workspace, "result-preview.ts"));
// The module formats through the shared, locale-pinned helpers.
cpSync("lib/data-analysis/format.ts", join(workspace, "format.ts"));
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
`,
  "utf8",
);

const source = join(workspace, "result-preview.ts");
// tsc runs here without the app's tsconfig paths, so aliases become relative.
writeFileSync(
  source,
  readFileSync(source, "utf8")
    .replace("@/lib/data-analysis/execution/execution-types", "./execution-types")
    .replace("@/lib/data-analysis/format", "./format"),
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
    source,
    join(workspace, "execution-types.ts"),
    join(workspace, "format.ts"),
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

const { buildPreviewTable, columnHeading, describeBytes, describeResultShape } =
  await import(pathToFileURL(join(workspace, "out", "result-preview.js")).href);

const failures = [];
let checks = 0;

function check(label, actual, expected) {
  checks += 1;
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) failures.push(`${label}\n  expected: ${e}\n  actual:   ${a}`);
}

const table = buildPreviewTable(PREVIEW, SCHEMA);
const cellAt = (row, key) =>
  table.rows[row][table.columns.findIndex((column) => column.key === key)];

/* Headers read as labels, with the unit stated once. */
check("labels", table.columns.map((c) => c.label), [
  "Region", "Orders", "Revenue", "Margin", "Opened", "Contact",
]);
check("revenue heading carries its unit", columnHeading(table.columns[2]), "Revenue (USD)");
check("plain heading has no unit", columnHeading(table.columns[0]), "Region");

/* Numbers align right; text aligns left. */
check("alignment", table.columns.map((c) => c.align), [
  "start", "end", "end", "end", "start", "start",
]);

/* Type-directed formatting. */
check("integer has no decimals", cellAt(0, "orders").text, "1,204");
check("currency keeps two", cellAt(0, "revenue").text, "98,211.50");
check("percentage is suffixed", cellAt(0, "margin").text, "12.5%");
check("units stay out of cells", cellAt(0, "revenue").text.includes("USD"), false);

/* Absent values read as absent, not as zero or blank. */
check("null is em-dashed", cellAt(1, "margin").text, "—");
check("null is muted", cellAt(1, "margin").muted, true);
check("a missing key is em-dashed", cellAt(2, "margin").text, "—");
check("empty text is em-dashed", cellAt(2, "region").text, "—");
check("a real zero is not muted", cellAt(2, "orders").muted, false);
check("a real zero shows as zero", cellAt(2, "orders").text, "0");

/* It's the user's own data, so nothing is hidden (P38 in docs/known-problems.md). */
check("a phone number is shown", cellAt(0, "contact").text, "+49 170 1234567");
check("an email address is shown", cellAt(1, "contact").text, "ana@example.com");

/* Dates are reformatted, not echoed as ISO, and stay on the same day. */
check("a date reads as a date", cellAt(0, "opened_on").text, "Jan 15, 2026");
const shownAs = (dataType, value) =>
  buildPreviewTable(
    { ...PREVIEW, columns: ["when"], rows: [{ when: value }] },
    [{ key: "when", label: "When", data_type: dataType, unit: null, nullable: false }],
  ).rows[0][0].text;
check("the first of a month", shownAs("date", "2025-01-01"), "Jan 1, 2025");
check(
  "labels of months, quarters and years",
  ["2025-01", "month-02", "2025 Q1", "2025", "FY2025", "2025-13"].map((label) =>
    shownAs("period", label),
  ),
  ["Jan 2025", "February", "2025 Q1", "2025", "FY2025", "2025-13"],
);

/* The sentence above the table (P21 in docs/known-problems.md). */
check("sentence", table.sentence, "West has the highest revenue (USD): 120,500.00.");
check(
  "a sentence doesn't need the schema",
  buildPreviewTable(PREVIEW).sentence,
  table.sentence,
);
check("no sentence", buildPreviewTable({ ...PREVIEW, sentence: [] }).sentence, "");
check(
  "an older backend doesn't send one",
  buildPreviewTable({ ...PREVIEW, sentence: undefined }).sentence,
  "",
);
for (const [dataType, value, text] of [
  ["integer", 4300, "4,300"],
  ["decimal", 26.2333333, "26.233333"],
  ["currency", 140, "140.00"],
  ["percentage", 33.35, "33.35%"],
  ["date", "2025-01-01", "Jan 1, 2025"],
  ["period", "2025-01", "Jan 2025"],
  ["period", "month-01", "January"],
  ["boolean", false, "false"],
  ["string", "ana@example.com", "ana@example.com"],
]) {
  const { sentence } = buildPreviewTable({
    ...PREVIEW,
    sentence: [{ value, data_type: dataType }],
  });
  check(`${dataType} in a sentence`, sentence, text);
  check(`${dataType} in the table`, shownAs(dataType, value), text);
}

/* The summary must not imply the whole result is on screen. */
check("truncated summary", table.summary, "Showing 3 of 3,420 rows");
check("shownRows", table.shownRows, 3);
check("totalRows", table.totalRows, 3420);

const whole = buildPreviewTable(
  { ...PREVIEW, row_count: 3, truncated: false },
  SCHEMA,
);
check("complete summary", whole.summary, "3 rows");
check("empty summary", buildPreviewTable({ ...PREVIEW, row_count: 0, preview_row_count: 0, truncated: false, rows: [] }, SCHEMA).summary, "No rows");

/* Without a schema the table still renders, using raw keys. */
const bare = buildPreviewTable(PREVIEW);
check("bare labels fall back to keys", bare.columns.map((c) => c.label), PREVIEW.columns);
check("bare alignment is textual", new Set(bare.columns.map((c) => c.align)).size, 1);
check("bare numbers still render", cellAtOf(bare, 0, "orders").text, "1,204");

function cellAtOf(t, row, key) {
  return t.rows[row][t.columns.findIndex((c) => c.key === key)];
}

/* Shape and size helpers. */
check("shape", describeResultShape(24, 4), "24 rows × 4 columns");
check("singular shape", describeResultShape(1, 1), "1 row × 1 column");
check("shape without columns", describeResultShape(24, null), "24 rows");
check("no shape without rows", describeResultShape(null, 4), null);
check("bytes under a kilobyte", describeBytes(512), "512 B");
check("bytes in kilobytes", describeBytes(4308), "4.2 KB");
check("bytes in megabytes", describeBytes(5 * 1024 * 1024), "5.0 MB");
check("no size when unknown", describeBytes(null), null);

/* Every row must be as wide as the header. */
checks += 1;
if (table.rows.some((row) => row.length !== table.columns.length)) {
  failures.push("a row does not line up with the header");
}

for (const message of failures) console.error(message);

if (failures.length > 0) {
  console.error(`\n${failures.length} of ${checks} result-preview checks failed.`);
  process.exit(1);
}

console.log(`All ${checks} result-preview checks passed.`);
