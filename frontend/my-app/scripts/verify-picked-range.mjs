/**
 * Check which cells a question about a spreadsheet is sent with.
 *
 * A sheet always has one cell selected: it is where the cursor is. That cell used
 * to replace the whole table, so after a click on C7 the agent got one empty cell.
 * This runs the real selection rule and the real snapshot code on a small sheet
 * that is kept in memory, and looks at what the agent would receive.
 *
 * Run with:  npm run verify:picked-range
 */

import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const SHEET = [
  ["Region", "Sales"],
  ["North", 100],
  ["North", 100],
  ["South", 50],
];

/* ---------------- compile the real modules for Node ---------------- */
// `npm run typecheck` checks the types, so this only has to produce JavaScript.

const workspace = mkdtempSync(join(tmpdir(), "picked-range-"));

function copy(name, replacements) {
  let source = readFileSync(`lib/data-analysis/${name}`, "utf8");
  for (const [from, to] of replacements) {
    if (!source.includes(from)) throw new Error(`${name} no longer has: ${from}`);
    source = source.replace(from, to);
  }
  writeFileSync(join(workspace, name), source);
}

copy("range-label.ts", [
  [
    'import type { IRange } from "@univerjs/core";',
    "interface IRange { startRow: number; endRow: number; startColumn: number; endColumn: number }",
  ],
]);
copy("workbook-snapshot.ts", [
  ["@/lib/data-analysis/univer-bridge", "./univer-bridge.js"],
]);
writeFileSync(
  join(workspace, "univer-bridge.ts"),
  `const bridge: { api: any } = { api: null };
export function getUniverBridge() { return bridge; }
`,
);

execFileSync(
  "./node_modules/.bin/tsc",
  [
    "--target", "es2022",
    "--module", "es2022",
    "--moduleResolution", "bundler",
    "--lib", "es2022,dom,dom.iterable",
    "--outDir", join(workspace, "out"),
    ...readdirSync(workspace).map((name) => join(workspace, name)),
  ],
  { stdio: "inherit" },
);

writeFileSync(join(workspace, "out", "package.json"), '{ "type": "module" }');
const load = (name) => import(pathToFileURL(join(workspace, "out", name)).href);
const { pickedRange } = await load("range-label.js");
const { captureWorkbookContext } = await load("workbook-snapshot.js");
const { getUniverBridge } = await load("univer-bridge.js");

/* ---------------- a sheet that lives in memory ---------------- */

function position(a1) {
  const [, letter, row] = /^([A-Z])(\d+)$/.exec(a1);
  return { row: Number(row) - 1, column: letter.charCodeAt(0) - 65 };
}

function rangeOf(a1) {
  const [start, end] = a1.split(":").map(position);
  const cells = Array.from({ length: end.row - start.row + 1 }, (_, row) =>
    Array.from(
      { length: end.column - start.column + 1 },
      (_, column) => SHEET[start.row + row]?.[start.column + column] ?? null,
    ),
  );
  return {
    getA1Notation: () => a1,
    getRawValues: () => cells,
    getFormulas: () => cells.map((row) => row.map(() => "")),
    getCellDataGrid: () => cells.map((row) => row.map((value) => ({ v: value }))),
  };
}

const worksheet = {
  getDataRange: () => rangeOf("A1:B4"),
  getRange: rangeOf,
  getMergedRanges: () => [],
  getSheetId: () => "sheet-1",
  getSheetName: () => "Sheet1",
};
getUniverBridge().api = {
  getActiveWorkbook: () => ({
    getId: () => "workbook-1",
    getName: () => "Sales",
    getActiveSheet: () => worksheet,
  }),
};

/* ---------------- what the agent receives ---------------- */

const failures = [];
function check(name, actual, expected) {
  const passed = JSON.stringify(actual) === JSON.stringify(expected);
  console.log(`${passed ? "ok  " : "FAIL"} ${name}`);
  if (!passed) {
    failures.push(name);
    console.log(`     expected ${JSON.stringify(expected)}`);
    console.log(`     received ${JSON.stringify(actual)}`);
  }
}

function cells(a1) {
  const [start, end = start] = a1.split(":").map(position);
  return {
    startRow: start.row,
    startColumn: start.column,
    endRow: end.row,
    endColumn: end.column,
  };
}

async function received(selection, mergedCell) {
  const { snapshot, context } = await captureWorkbookContext({
    preferredRange: pickedRange(
      selection && cells(selection),
      mergedCell && cells(mergedCell),
    ),
    revision: 1,
  });
  return { picked: context.selected_range, values: snapshot.values };
}

const wholeTable = { picked: null, values: SHEET };
check("an empty cell below the table: the whole table", await received("C7"), wholeTable);
check("a cell inside the table: the whole table", await received("B2"), wholeTable);
check("nothing selected yet: the whole table", await received(undefined), wholeTable);
check("one merged cell: the whole table", await received("A1:B1", "A1:B1"), wholeTable);
check("some cells picked out: only those cells", await received("A1:B3"), {
  picked: "A1:B3",
  values: SHEET.slice(0, 3),
});
check(
  "cells picked out from a merged one onwards: only those cells",
  await received("A1:B3", "A1:B1"),
  { picked: "A1:B3", values: SHEET.slice(0, 3) },
);

if (failures.length > 0) {
  console.error(`\n${failures.length} check(s) failed`);
  process.exit(1);
}
console.log("\nA question is sent with the right cells.");
