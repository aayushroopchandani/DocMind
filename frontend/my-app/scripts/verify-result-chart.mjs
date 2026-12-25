/**
 * Check how the chart under a result table is laid out (P22 in docs/known-problems.md).
 *
 * The backend decides if there is a chart and takes every number from the full result.
 * The page only draws it, in a panel that is 320 to 480 pixels wide. What can still go
 * wrong there is how it reads: labels that overlap, a long name that is cut off, a gap
 * drawn as 0, or a number that is written differently than in the table above it.
 *
 * The fixtures mirror what `draw_chart` in
 * `backend/.../execution/results/charts.py` sends.
 *
 * Run with:  npm run verify:result-chart
 */

import { execFileSync } from "node:child_process";
import { mkdtempSync, cpSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

// A day is the same everywhere (P31 in docs/known-problems.md).
process.env.TZ = "America/New_York";

/* ------------------------------------------------------------------ */

const workspace = mkdtempSync(join(tmpdir(), "result-chart-"));
for (const [from, to] of [
  ["lib/data-analysis/execution/result-chart.ts", "result-chart.ts"],
  ["lib/data-analysis/execution/result-preview.ts", "result-preview.ts"],
  ["lib/data-analysis/format.ts", "format.ts"],
]) {
  cpSync(from, join(workspace, to));
}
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
export interface ChartSeries {
  name: string | number | boolean | null; data_type: PlanDataType | null;
}
export interface ChartPoint {
  x: string | number | boolean | null; at: number; values: Array<number | null>;
}
export interface ResultChart {
  type: "bar" | "line"; title: string; x_label: string; x_type: PlanDataType;
  value_type: PlanDataType; value_unit: string | null;
  series: ChartSeries[]; points: ChartPoint[]; notes: string[];
}
`,
  "utf8",
);

// tsc runs here without the app's tsconfig paths, so aliases become relative.
for (const name of ["result-chart.ts", "result-preview.ts"]) {
  const source = join(workspace, name);
  writeFileSync(
    source,
    readFileSync(source, "utf8")
      .replace("@/lib/data-analysis/execution/execution-types", "./execution-types")
      .replace("@/lib/data-analysis/execution/result-preview", "./result-preview")
      .replace("@/lib/data-analysis/format", "./format"),
    "utf8",
  );
}

execFileSync(
  "./node_modules/.bin/tsc",
  [
    "--target", "es2022",
    "--module", "es2022",
    "--moduleResolution", "bundler",
    "--lib", "es2022,dom",
    "--strict",
    "--outDir", join(workspace, "out"),
    join(workspace, "result-chart.ts"),
    join(workspace, "result-preview.ts"),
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

const load = (name) => import(pathToFileURL(join(workspace, "out", name)).href);
const {
  LABEL_GAP,
  SERIES_COLORS,
  barLayout,
  chartData,
  chartRows,
  chartSeries,
  formatChartValue,
  lineLayout,
  niceTicks,
  pickLabels,
  readoutWidth,
  standsAlone,
  tickFormatter,
  wrapLabel,
} = await load("result-chart.js");
const { buildPreviewTable } = await load("result-preview.js");

const failures = [];
let checks = 0;

function check(label, actual, expected) {
  checks += 1;
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) failures.push(`${label}\n  expected: ${e}\n  actual:   ${a}`);
}

function checkThat(label, holds, detail = "") {
  checks += 1;
  if (!holds) failures.push(`${label}${detail ? `\n  ${detail}` : ""}`);
}

/**
 * How wide the drawing is when the panel is as narrow as it goes (320 pixels) and as
 * wide (480). Measured in the page: the panel, less its padding and the card's.
 */
const NARROW = 273;
const WIDE = 433;

/** Every character is 6 pixels wide here. The browser measures the real text. */
const measure = (text) => text.length * 6;

/** What the table above the chart writes for a value of a column. */
function inTheTable(value, dataType) {
  return buildPreviewTable(
    { row_count: 1, preview_row_count: 1, truncated: false, columns: ["c"], rows: [{ c: value }] },
    [{ key: "c", label: "C", data_type: dataType, unit: null, nullable: true }],
  ).rows[0][0].text;
}

function chartOf(points, overrides = {}) {
  return {
    type: "bar",
    title: "Total sales by region",
    x_label: "Region",
    x_type: "string",
    value_type: "decimal",
    value_unit: null,
    series: [{ name: "Total sales", data_type: null }],
    points: points.map(([x, ...values], at) => ({ x, at, values })),
    notes: [],
    ...overrides,
  };
}

/* Names, numbers, dates, % and currencies are written like the table. */
for (const [dataType, value] of [
  ["integer", 4300],
  ["decimal", 26.2333333],
  ["decimal", -120.5],
  ["currency", 140],
  ["currency", 98211.5],
  ["percentage", 33.35],
]) {
  const chart = chartOf([["North", value]], { value_type: dataType });
  check(
    `${dataType} ${value} reads like the table`,
    formatChartValue(chart, value),
    inTheTable(value, dataType),
  );
  check(
    `${dataType} ${value} at the end of its bar`,
    barLayout(chart, chartRows(chart), NARROW, measure).ends[0][0],
    inTheTable(value, dataType),
  );
}
for (const [dataType, value] of [
  ["string", "North"],
  ["string", "ana@example.com"],
  ["date", "2025-06-02"],
  ["period", "2025-06"],
  ["period", "2025 Q1"],
  ["period", "month-02"],
  ["integer", 7],
  ["boolean", true],
  ["string", null],
]) {
  const chart = chartOf([[value, 1], ["x", 2]], { x_type: dataType });
  check(
    `a ${dataType} along the bottom reads like the table`,
    chartRows(chart)[0].label,
    inTheTable(value, dataType),
  );
  const split = chartOf([["North", 1, 2]], {
    series: [
      { name: value, data_type: dataType },
      { name: "South", data_type: "string" },
    ],
  });
  check(
    `a ${dataType} in the legend reads like the table`,
    chartSeries(split)[0].name,
    inTheTable(value, dataType),
  );
}

/* A month is its label. Only a real day is written with its day. */
check("a month", chartRows(chartOf([["2025-06", 1]], { x_type: "period" }))[0].label, "Jun 2025");
check("a day", chartRows(chartOf([["2025-06-01", 1]], { x_type: "date" }))[0].label, "Jun 1, 2025");
check("a column label names its color", chartSeries(chartOf([["North", 1]]))[0].name, "Total sales");

/* An empty value is a gap, never a 0. */
const withGap = chartOf([["North", 2600], ["West", null], ["East", 0]]);
const gapRows = chartRows(withGap);
check("a gap stays empty", gapRows.map((row) => row.values[0]), [2600, null, 0]);
check("the drawing gets no 0 for it", chartData(gapRows).map((row) => row.s0), [2600, null, 0]);
check(
  "a gap reads like an empty cell, a 0 like a 0",
  barLayout(withGap, gapRows, NARROW, measure).ends.map((end) => end[0]),
  ["2,600", "—", "0"],
);
check(
  "a number that isn't one is a gap",
  chartRows(chartOf([["North", Number.NaN], ["South", undefined]])).map((row) => row.values[0]),
  [null, null],
);
check("rows never share a key", chartRows(chartOf([["a", 1], ["a", 2]])).map((row) => row.key), ["r0", "r1"]);

/* Bars start at 0, and so does the scale of a line. */
check("bars start at 0", barLayout(withGap, gapRows, NARROW, measure).domain, [0, 2600]);
const withLoss = chartOf([["North", 300], ["South", -150.5], ["East", -40]]);
const lossBars = barLayout(withLoss, chartRows(withLoss), NARROW, measure);
check("a loss goes below 0", lossBars.domain, [-150.5, 300]);
checkThat("a number left of its bar has room", lossBars.padding.left >= measure("-150.5"));
checkThat("a number right of its bar has room", lossBars.padding.right >= measure("300"));
check("no room is kept for losses that aren't there", barLayout(withGap, gapRows, NARROW, measure).padding.left, 0);
check("only zeros still make a scale", barLayout(chartOf([["a", 0], ["b", 0]]), chartRows(chartOf([["a", 0], ["b", 0]])), NARROW, measure).domain, [0, 1]);
check("a scale from 0", niceTicks(1200, 2000), [0, 500, 1000, 1500, 2000]);
check("a scale across 0", niceTicks(-150.5, 300), [-200, 0, 200, 400]);
check("a scale below 0", niceTicks(-40, -10), [-40, -30, -20, -10, 0]);
check("a scale of small numbers", niceTicks(0.1, 0.42), [0, 0.2, 0.4, 0.6]);
check("a scale of counts has no halves", niceTicks(1, 2, { whole: true }), [0, 1, 2]);
check("a scale of nothing but 0", niceTicks(0, 0), [0, 0.25, 0.5, 0.75, 1]);
check("counts of nothing but 0", niceTicks(0, 0, { whole: true }), [0, 1]);
for (const [low, high] of [[3, 17], [0, 1], [120, 98211.5], [-7, 3], [1e6, 4.2e7], [0.002, 0.009]]) {
  const ticks = niceTicks(low, high);
  checkThat(
    `the scale for ${low} to ${high} holds every number and 0`,
    ticks.includes(0) && ticks[0] <= low && ticks[ticks.length - 1] >= high && ticks.length <= 8,
    JSON.stringify(ticks),
  );
}

/* The numbers of a scale: short from 10,000, one way for the whole scale. */
const written = (ticks, dataType) => ticks.map(tickFormatter(ticks, dataType));
check("a small scale in full", written([0, 500, 1000, 1500], "decimal"), ["0", "500", "1,000", "1,500"]);
check("a scale of money without cents", written([0, 2500, 5000], "currency"), ["0", "2,500", "5,000"]);
check("a large scale is short", written([0, 25000, 50000, 1250000], "decimal"), ["0", "25K", "50K", "1.25M"]);
check("a scale in percent", written([0, 10, 20], "percentage"), ["0%", "10%", "20%"]);
check("a scale of fractions", written([0, 0.25, 0.5], "decimal"), ["0", "0.25", "0.5"]);

/* Labels along the bottom never touch, in a narrow and in a wide panel. */
check("every label fits", pickLabels([0, 100, 200], 40), [0, 1, 2]);
check("every second label fits, and the last one is there", pickLabels([0, 30, 60, 90, 120], 40), [0, 2, 4]);
check("one label", pickLabels([0], 40), [0]);
function monthsFrom(count, kind = "line") {
  return chartOf(
    Array.from({ length: count }, (_, month) => [
      `${2020 + Math.floor(month / 12)}-${String((month % 12) + 1).padStart(2, "0")}`,
      1000 + month * 37,
    ]),
    { type: kind, x_type: "period", x_label: "Month", title: "Total sales by month" },
  );
}
for (const width of [NARROW, WIDE]) {
  for (const count of [2, 5, 12, 36, 89, 500]) {
    const chart = monthsFrom(count);
    const rows = chartRows(chart);
    const layout = lineLayout(chart, rows, width, measure);
    const plot = width - layout.yAxisWidth - layout.margin.left - layout.margin.right;
    const span = rows[rows.length - 1].at - rows[0].at;
    const shown = rows.filter((row) => layout.xTicks.includes(row.at));
    const boxes = shown.map((row) => {
      const center = layout.yAxisWidth + layout.margin.left + ((row.at - rows[0].at) / span) * plot;
      return [center - measure(row.label) / 2, center + measure(row.label) / 2];
    });
    checkThat(
      `${count} months in ${width} pixels: no two labels touch`,
      boxes.every(([left], index) => index === 0 || left - boxes[index - 1][1] >= 8),
      JSON.stringify(boxes),
    );
    checkThat(
      `${count} months in ${width} pixels: no label leaves the chart`,
      boxes[0][0] >= 0 && boxes[boxes.length - 1][1] <= width,
      JSON.stringify([boxes[0], boxes[boxes.length - 1], width]),
    );
    checkThat(
      `${count} months in ${width} pixels: the newest month has its label`,
      layout.xTicks[layout.xTicks.length - 1] === rows[rows.length - 1].at,
    );
    checkThat(
      `${count} months in ${width} pixels: the line keeps most of the width`,
      plot >= width * 0.6,
      `${plot} of ${width}`,
    );
    check(`${count} months in ${width} pixels: the layout says how wide the plot is`, layout.plotWidth, plot);
    checkThat(
      `${count} months in ${width} pixels: the read-out fits beside the scale`,
      readoutWidth(layout.plotWidth).max <= layout.plotWidth,
      `${readoutWidth(layout.plotWidth).max} in ${layout.plotWidth}`,
    );
  }
}
const year = lineLayout(monthsFrom(12), chartRows(monthsFrom(12)), NARROW, measure);
check("a year in a narrow panel", year.xTicks, [3, 7, 11]);
check("its scale", year.yTicks, [0, 500, 1000, 1500]);
checkThat("a few points get a dot each", lineLayout(monthsFrom(5), chartRows(monthsFrom(5)), NARROW, measure).dots);
checkThat("500 points don't", !lineLayout(monthsFrom(500), chartRows(monthsFrom(500)), NARROW, measure).dots);

/* A point without neighbours is only visible as a dot. */
const broken = chartRows(chartOf([["a", 1], ["b", null], ["c", 3], ["d", null], ["e", 5], ["f", 6]]));
check(
  "which points stand alone",
  broken.map((_, index) => standsAlone(broken, 0, index)),
  [true, false, true, false, false, false],
);

/* A long name wraps, and every line fits its column. */
const LONG = "Wireless noise-cancelling over-ear headphones, second generation, model 07";
for (const width of [90, 132, 204]) {
  const lines = wrapLabel(LONG, width, measure);
  checkThat(
    `a long name in ${width} pixels: every line fits`,
    lines.every((line) => measure(line) <= width),
    JSON.stringify(lines),
  );
  checkThat(`a long name in ${width} pixels: at most 4 lines`, lines.length <= 4, JSON.stringify(lines));
  checkThat(
    `a long name in ${width} pixels: its end can be read`,
    lines[lines.length - 1].endsWith("model 07"),
    JSON.stringify(lines),
  );
  checkThat(
    `a long name in ${width} pixels: its start can be read`,
    lines[0].startsWith("Wireless"),
    JSON.stringify(lines),
  );
}
check(
  "a name that fits loses nothing",
  wrapLabel(LONG, 204, measure).join(" "),
  LONG,
);
check("a short name stays on one line", wrapLabel("North", 132, measure), ["North"]);
check("a name breaks after a hyphen", wrapLabel("North-East", 40, measure), ["North-", "East"]);
check("a word without a break is cut", wrapLabel("ABCDEFGHIJ", 30, measure), ["ABCDE", "FGHIJ"]);
check("an empty cell", wrapLabel("—", 132, measure), ["—"]);
const cut = wrapLabel(`${LONG}, with a note that nobody needs to read in full`, 90, measure);
checkThat("a name that needs more than 4 lines says so", cut.length === 4 && cut[3].startsWith("…"), JSON.stringify(cut));
checkThat("and keeps its end", cut[3].endsWith("in full"), JSON.stringify(cut));

/* The names never take the room of the bars. */
for (const width of [NARROW, WIDE]) {
  const many = chartOf(
    Array.from({ length: 20 }, (_, product) => [`${LONG.slice(0, -2)}${String(product).padStart(2, "0")}`, 144 - product]),
    { title: "Total sales by product", notes: ["The 20 highest of 45."] },
  );
  const rows = chartRows(many);
  const layout = barLayout(many, rows, width, measure);
  checkThat(
    `long names in ${width} pixels: the names get at most 45% of it`,
    layout.labelWidth <= width * 0.45,
    String(layout.labelWidth),
  );
  checkThat(
    `long names in ${width} pixels: the bars keep their room`,
    width - layout.labelWidth - LABEL_GAP - layout.padding.left - layout.padding.right >= 48,
  );
  // A read-out that is wider than the room beside the names would leave the panel.
  check(
    `long names in ${width} pixels: the layout says how wide the plot is`,
    layout.plotWidth,
    width - layout.labelWidth - LABEL_GAP,
  );
  checkThat(
    `long names in ${width} pixels: the read-out fits beside the names`,
    readoutWidth(layout.plotWidth).max <= layout.plotWidth,
    `${readoutWidth(layout.plotWidth).max} in ${layout.plotWidth}`,
  );
  checkThat(
    `long names in ${width} pixels: every name can be told apart`,
    new Set(layout.labels.map((lines) => lines.join(" "))).size === 20,
    JSON.stringify(layout.labels[0]),
  );
  checkThat(
    `long names in ${width} pixels: a row is as high as its name`,
    layout.rowHeight >= Math.max(...layout.labels.map((lines) => lines.length)) * 14,
  );
  check(`long names in ${width} pixels: the height holds every row`, layout.height, 20 * layout.rowHeight + 8);
}
const regions = chartOf([["North", 2600, 1450], ["South", 1200, 750]], {
  series: [{ name: "Total sales", data_type: null }, { name: "Total costs", data_type: null }],
});
const grouped = barLayout(regions, chartRows(regions), NARROW, measure);
check("short names only take the room they need", grouped.labelWidth, measure("North"));
check("two bars per group are thinner", [grouped.barSize, grouped.barGap], [10, 2]);
checkThat("a group is as high as its bars", grouped.rowHeight >= 2 * 10 + 2);
check("one bar per group", barLayout(withGap, gapRows, NARROW, measure).barSize, 14);

/* The read-out under the pointer is never wider than its room. */
check("a read-out in a wide plot", readoutWidth(380), { min: 128, max: 240 });
check("a read-out beside long names", readoutWidth(143.6), { min: 128, max: 143 });
check("a read-out in a small plot", readoutWidth(100), { min: 100, max: 100 });

/* The five colors, in the order that was checked on the page's background. */
check("the colors of a chart", [...SERIES_COLORS], [1, 2, 3, 4, 5].map((n) => `var(--chart-${n})`));
const styles = readFileSync("app/globals.css", "utf8");
check(
  "what those colors are",
  [1, 2, 3, 4, 5].map((n) => new RegExp(`--chart-${n}:\\s*([^;]+);`).exec(styles)?.[1]),
  ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b"],
);
check(
  "a sixth color is never made up",
  chartSeries(chartOf([["a", 1, 2, 3, 4, 5, 6]], {
    series: Array.from({ length: 6 }, (_, n) => ({ name: `S${n}`, data_type: null })),
  })).length,
  5,
);

for (const message of failures) console.error(message);

if (failures.length > 0) {
  console.error(`\n${failures.length} of ${checks} result-chart checks failed.`);
  process.exit(1);
}

console.log(`All ${checks} result-chart checks passed.`);
