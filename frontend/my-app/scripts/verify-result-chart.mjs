/**
 * Check how the chart under a result table is laid out (P22 in docs/known-problems.md,
 * and P45 for areas, pies, scatter charts and histograms).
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
  share?: number | null; name?: string | number | boolean | null;
}
export type ChartType = "bar" | "line" | "area" | "pie" | "scatter" | "histogram";
export interface ResultChart {
  type: ChartType; title: string; x_label: string; x_type: PlanDataType;
  x_unit?: string | null;
  value_type: PlanDataType; value_unit: string | null; value_label?: string | null;
  series: ChartSeries[]; points: ChartPoint[]; notes: string[];
  stacked?: boolean; total?: number | null; rest?: number;
  group_width?: number | null;
  name_label?: string | null; name_type?: PlanDataType | null;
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
  DOT_INSET,
  DOT_REACH,
  HISTOGRAM_GAP,
  LABEL_GAP,
  OTHER_COLOR,
  PIE_GAP,
  SERIES_COLORS,
  barLayout,
  chartData,
  chartRows,
  chartSeries,
  formatChartValue,
  histogramLayout,
  lineLayout,
  nearestDot,
  niceTicks,
  pickLabels,
  pieLayout,
  pieSlices,
  readoutWidth,
  rowTotal,
  scatterDots,
  scatterLayout,
  standsAlone,
  tickFormatter,
  withUnit,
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

/* ------------------------------------------------------------------ */
/* P45: areas, pies, scatter charts and histograms.                    */
/* ------------------------------------------------------------------ */

/** No two labels touch, and none leaves the chart. Each is [left, right]. */
function fitBesideEachOther(boxes, width) {
  return (
    boxes.every(([left], index) => index === 0 || left - boxes[index - 1][1] >= 8) &&
    boxes.length > 0 &&
    boxes[0][0] >= 0 &&
    boxes[boxes.length - 1][1] <= width
  );
}

/* Areas that lie on top of each other reach as high as their sum. */
const byMonth = (overrides) =>
  chartOf(
    [["2025-01", 100, 50], ["2025-02", 80, 0], ["2025-03", 0, 0], ["2025-04", 700, 400]],
    {
      type: "area",
      x_type: "period",
      series: [{ name: "North", data_type: "string" }, { name: "South", data_type: "string" }],
      ...overrides,
    },
  );
check(
  "areas on top of each other: the scale holds their sum",
  lineLayout(byMonth({ stacked: true }), chartRows(byMonth({ stacked: true })), NARROW, measure).yTicks,
  [0, 500, 1000, 1500],
);
check(
  "lines: the scale holds the highest number",
  lineLayout(byMonth({ type: "line" }), chartRows(byMonth({ type: "line" })), NARROW, measure).yTicks,
  [0, 200, 400, 600, 800],
);
check(
  "one area: the scale is the one of a line",
  lineLayout(byMonth(), chartRows(byMonth()), NARROW, measure).yTicks,
  [0, 200, 400, 600, 800],
);
check(
  "a 0 that the backend filled in is drawn as 0, and not as a gap",
  chartData(chartRows(byMonth({ stacked: true })))[2],
  { key: "r2", at: 2, s0: 0, s1: 0 },
);
check(
  "areas on top of each other: the read-out names their total at each place",
  chartRows(byMonth({ stacked: true })).map(rowTotal),
  [150, 80, 0, 1100],
);
check("a gap adds nothing to a total", rowTotal({ key: "r0", label: "a", at: 0, values: [5, null, 2.5] }), 7.5);

/* A scale that doesn't start at 0, for the dots of a scatter chart. */
check("a scale from where the numbers start", niceTicks(812, 1088, { fromZero: false }), [800, 900, 1000, 1100]);
check("a scale that starts near 0 starts at 0", niceTicks(212, 1088, { fromZero: false }), [0, 250, 500, 750, 1000, 1250]);
check("a scale of whole numbers", niceTicks(3, 12, { fromZero: false, whole: true }), [3, 6, 9, 12]);
check("a scale below zero", niceTicks(-40, -12, { fromZero: false }), [-40, -30, -20, -10]);
check("one number alone still has a scale", niceTicks(50, 50, { fromZero: false }), [50, 52, 54, 56]);
check("zero alone still has a scale", niceTicks(0, 0, { fromZero: false }), [0, 0.25, 0.5, 0.75, 1]);
check("bars and lines still start at 0", niceTicks(212, 1088), [0, 500, 1000, 1500]);

/* A pie: a list of every name, its number and its share. */
const pieOf = (points, overrides = {}) =>
  chartOf(points, {
    type: "pie",
    points: points.map(([x, value, share], at) => ({ x, at, values: [value], share })),
    total: points.reduce((sum, [, value]) => sum + value, 0),
    ...overrides,
  });
const regionsPie = pieOf([["North", 2600, 43.3], ["East", 1600, 26.7], ["South", 1200, 20], ["West", 600, 10]]);
const slices = pieSlices(regionsPie);
check("a pie: the names", slices.map((slice) => slice.label), ["North", "East", "South", "West"]);
check("a pie: the numbers read like the table", slices.map((slice) => slice.amount), ["2,600", "1,600", "1,200", "600"]);
check("a pie: every share has one decimal", slices.map((slice) => slice.share), ["43.3%", "26.7%", "20.0%", "10.0%"]);
check("a pie: the colors, in their order", slices.map((slice) => slice.color), SERIES_COLORS.slice(0, 4));
check(
  "a pie of money reads like the table",
  pieSlices(pieOf([["North", 98211.5, 60], ["South", 65474.33, 40]], { value_type: "currency" })).map((slice) => slice.amount),
  [inTheTable(98211.5, "currency"), inTheTable(65474.33, "currency")],
);
const withRest = pieOf(
  [["2025-04", 70, 25], ["2025-06", 60, 21.4], ["2025-01", 50, 17.9], ["2025-02", 40, 14.3], ["Other", 60, 21.4]],
  { x_type: "period", rest: 3 },
);
check(
  "a pie: months are written as months, and the rest keeps its name",
  pieSlices(withRest).map((slice) => slice.label),
  ["Apr 2025", "Jun 2025", "Jan 2025", "Feb 2025", "Other"],
);
check(
  "a pie: the rest is gray, and no fifth color",
  pieSlices(withRest).map((slice) => slice.color),
  [...SERIES_COLORS.slice(0, 4), OTHER_COLOR],
);
check("what that gray is", /--chart-other:\s*([^;]+);/.exec(styles)?.[1], "#737373");
check(
  "a pie of five names has five colors",
  pieSlices(pieOf([["a", 5, 33.3], ["b", 4, 26.7], ["c", 3, 20], ["d", 2, 13.3], ["e", 1, 6.7]])).map((slice) => slice.color),
  [...SERIES_COLORS],
);
check(
  "a sixth slice is never drawn",
  pieSlices(pieOf([["a", 6, 1], ["b", 5, 1], ["c", 4, 1], ["d", 3, 1], ["e", 2, 1], ["f", 1, 1]])).length,
  5,
);
const withNothing = pieSlices(pieOf([["North", 300, 75], ["East", 100, 25], ["South", 0, 0], [null, 0, 0]]));
check("a name with nothing is still in the list", withNothing.map((slice) => [slice.label, slice.amount, slice.share]), [
  ["North", "300", "75.0%"],
  ["East", "100", "25.0%"],
  ["South", "0", "0.0%"],
  ["—", "0", "0.0%"],
]);
check("and it has no slice", withNothing.map((slice) => slice.value > 0), [true, true, false, false]);

/** How wide the list of a pie is: the texts of its three columns and the room around them. */
function listWidth(names) {
  const widest = (texts) => Math.max(...texts.map(measure));
  return 52 + Math.min(160, widest(names.map((slice) => slice.label))) +
    widest(names.map((slice) => slice.amount)) + widest(names.map((slice) => slice.share));
}
// A wide panel has room for the list beside the pie. In a narrow one, the pie would
// become too small for that, so the list goes under it.
for (const [width, beside] of [[NARROW, false], [WIDE, true]]) {
  const layout = pieLayout(regionsPie, slices, width, measure);
  check(`a pie in ${width} pixels: the list is ${beside ? "beside" : "under"} it`, layout.beside, beside);
  check(`a pie in ${width} pixels: how large it is`, layout.size, 152);
  checkThat(
    `a pie in ${width} pixels: the pie and its list fit in the width`,
    (beside ? layout.size + PIE_GAP + listWidth(slices) : Math.max(layout.size, listWidth(slices))) <= width,
    `${layout.size} and ${listWidth(slices)}`,
  );
  checkThat(
    `a pie in ${width} pixels: the ring has a hole`,
    layout.innerRadius > 0 && layout.innerRadius < layout.outerRadius && layout.outerRadius * 2 <= layout.size,
  );
  check(`a pie in ${width} pixels: the whole is in the middle`, [layout.center, layout.totalRow], [
    { total: "6,000", label: "Total sales" },
    null,
  ]);
  checkThat(
    `a pie in ${width} pixels: the whole fits in the hole`,
    measure(layout.center.total) * 1.25 <= layout.innerRadius * 2,
  );
}
const longNames = pieSlices(pieOf(
  Array.from({ length: 4 }, (_, n) => [`Wireless noise-cancelling over-ear headphones, model ${n}`, 100 - n, 25]),
));
const underIt = pieLayout(regionsPie, longNames, NARROW, measure);
check("long names in a narrow panel: the list is under the pie", [underIt.beside, underIt.size], [false, 152]);
const besideIt = pieLayout(regionsPie, longNames, WIDE, measure);
check("long names in a wide panel: the list is beside it, and the names wrap", besideIt.beside, true);
checkThat(
  "long names in a wide panel: the pie and its list fit in the width",
  besideIt.size + PIE_GAP + listWidth(longNames) <= WIDE,
  `${besideIt.size} + ${listWidth(longNames)}`,
);
const large = pieOf([["North", 123456789.5, 50], ["South", 123456789.5, 50]], { value_type: "currency" });
check("a whole that doesn't fit in the middle is the last row of the list", (({ center, totalRow }) => [center, totalRow])(pieLayout(large, pieSlices(large), NARROW, measure)), [
  null,
  inTheTable(246913579, "currency"),
]);
const shares = pieOf([["North", 62.5, 62.5], ["South", 37.5, 37.5]], { value_type: "percentage", total: 100 });
const sharesLayout = pieLayout(shares, pieSlices(shares), NARROW, measure);
check("percentages are their own shares: one number per name, and no whole", [sharesLayout.shares, sharesLayout.center, sharesLayout.totalRow], [false, null, null]);
check("a percentage in the list reads like the table", pieSlices(shares)[0].amount, inTheTable(62.5, "percentage"));
const smallPie = pieLayout(regionsPie, pieSlices(pieOf([["Northern region", 2600, 60], ["South", 1200, 40]])), 350, measure);
check("a pie gives room to its list, down to 120 pixels", [smallPie.beside, smallPie.size], [true, 132]);
check(
  "a long name of the numbers is left out of the middle",
  pieLayout(pieOf([["a", 1, 50], ["b", 1, 50]], { series: [{ name: "Number of orders in the last year", data_type: null }] }), slices, NARROW, measure).center,
  { total: "2", label: null },
);

/* A scatter chart: a dot for each row, and scales that start where the numbers do. */
const scatterOf = (points, overrides = {}) =>
  chartOf(points, {
    type: "scatter",
    title: "Units against price (USD)",
    x_label: "Price",
    x_type: "currency",
    x_unit: "USD",
    value_type: "integer",
    value_label: "Units",
    series: [{ name: "Units", data_type: null }],
    name_label: "Product",
    name_type: "string",
    points: points.map(([x, name, ...values]) => ({ x, at: x, values, name })),
    ...overrides,
  });
const products = scatterOf([[300, "Tablet", 12], [800, "Phone", 8], [1200, "Laptop", 3]]);
check("a scatter chart: its dots", scatterDots(products), [
  { key: "r0", x: 300, y: 12, series: 0, name: "Tablet" },
  { key: "r1", x: 800, y: 8, series: 0, name: "Phone" },
  { key: "r2", x: 1200, y: 3, series: 0, name: "Laptop" },
]);
const colored = scatterOf(
  [[10, null, null, 9, null], [20, null, 6, null, null], [40, null, null, null, 1]],
  { series: ["South", "North", null].map((name) => ({ name, data_type: "string" })), name_label: null, name_type: null },
);
check("a dot has the color of its series", scatterDots(colored).map((dot) => [dot.x, dot.y, dot.series]), [[10, 9, 1], [20, 6, 0], [40, 1, 2]]);
check("a dot without a name has none", scatterDots(colored).map((dot) => dot.name), [null, null, null]);
check("a series without a name reads like an empty cell", chartSeries(colored).map((series) => series.name), ["South", "North", "—"]);
check(
  "a date that names a dot reads like the table",
  scatterDots(scatterOf([[1, "2025-06-02", 2], [3, "2025-06-03", 4]], { name_type: "date" }))[0].name,
  inTheTable("2025-06-02", "date"),
);
check(
  "a point without a number is no dot",
  scatterDots(scatterOf([[1, "a", null], [2, "b", Number.NaN], [3, "c", 4]])).map((dot) => dot.key),
  ["r2"],
);
check(
  "a number for a color that the chart doesn't have is no dot",
  scatterDots(scatterOf([[1, "a", null, 7], [3, "c", 4, null]])).map((dot) => dot.key),
  ["r1"],
);
for (const width of [NARROW, WIDE]) {
  const dots = scatterDots(products);
  const layout = scatterLayout(products, dots, width, measure);
  checkThat(
    `a scatter chart in ${width} pixels: the scales hold every dot`,
    layout.xTicks[0] <= 300 && layout.xTicks.at(-1) >= 1200 && layout.yTicks[0] <= 3 && layout.yTicks.at(-1) >= 12,
    JSON.stringify([layout.xTicks, layout.yTicks]),
  );
  const plot = width - layout.yAxisWidth - layout.margin.left - layout.margin.right;
  check(`a scatter chart in ${width} pixels: the layout says how wide the plot is`, layout.plotWidth, plot);
  const span = layout.xTicks.at(-1) - layout.xTicks[0];
  // The first and the last number of the scale lie a little inside the plot.
  const boxes = layout.xLabels.map((tick) => {
    const center = layout.yAxisWidth + layout.margin.left + DOT_INSET +
      ((tick - layout.xTicks[0]) / span) * (plot - 2 * DOT_INSET);
    return [center - measure(layout.formatX(tick)) / 2, center + measure(layout.formatX(tick)) / 2];
  });
  checkThat(`a scatter chart in ${width} pixels: the numbers along the bottom fit`, fitBesideEachOther(boxes, width), JSON.stringify(boxes));
  checkThat(`a scatter chart in ${width} pixels: at least two of them have a label`, layout.xLabels.length >= 2);
  checkThat(`a scatter chart in ${width} pixels: every label is a number of the scale`, layout.xLabels.every((tick) => layout.xTicks.includes(tick)));
  check(`a scatter chart in ${width} pixels: what the scales are`, [layout.xTitle, layout.yTitle], ["Price (USD)", "Units"]);
  checkThat(`a scatter chart in ${width} pixels: the read-out fits`, readoutWidth(layout.plotWidth).max <= layout.plotWidth);
}
check("a scatter chart: the scale up the side starts where the numbers do", scatterLayout(products, scatterDots(products), NARROW, measure).yTicks, [3, 6, 9, 12]);
check(
  "the scale along the bottom ends close to the dots, in a narrow panel too",
  [NARROW, WIDE].map((width) => scatterLayout(products, scatterDots(products), width, measure).xTicks),
  [[200, 400, 600, 800, 1000, 1200], [200, 400, 600, 800, 1000, 1200]],
);
// Six numbers such as "1,000.5" don't fit beside each other in a narrow panel.
const manyTicks = scatterOf([[1000.01, "a", 3], [1002.49, "b", 5]], { x_type: "decimal", x_unit: null });
const fewLabels = scatterLayout(manyTicks, scatterDots(manyTicks), NARROW, measure);
check("every number of the scale has its line", fewLabels.xTicks, [1000, 1000.5, 1001, 1001.5, 1002, 1002.5]);
check("and only the numbers that fit have a label: every second one, with the last", fewLabels.xLabels, [1000.5, 1001.5, 1002.5]);
check("a wide panel has room for all of them", scatterLayout(manyTicks, scatterDots(manyTicks), WIDE, measure).xLabels, fewLabels.xTicks);
checkThat("a dot on the first number of a scale stays inside the chart", DOT_INSET >= 6, String(DOT_INSET));
const bigNumbers = scatterOf([[1_200_000, "a", 3], [9_900_000, "b", 5]]);
check(
  "large numbers along the bottom are written short",
  (({ xTicks, formatX }) => xTicks.map(formatX))(scatterLayout(bigNumbers, scatterDots(bigNumbers), WIDE, measure)),
  ["0", "2M", "4M", "6M", "8M", "10M"],
);
check("a unit is named once", [
  withUnit("Price", "USD", "currency"),
  withUnit("Price (USD)", "USD", "currency"),
  withUnit("Sales in usd", "USD", "currency"),
  withUnit("Margin", "%", "percentage"),
  withUnit("Units", null, "integer"),
  withUnit("Weight", "kg (net)", "decimal"),
], ["Price (USD)", "Price (USD)", "Sales in usd", "Margin", "Units", "Weight (kg (net))"]);

/* The pointer only has to be closest to a dot. */
const places = [{ x: 10, y: 10 }, { x: 100, y: 10 }, { x: 100, y: 10 }, { x: 200, y: 150 }];
check("the nearest dot", nearestDot(places, 14, 12), 0);
check("of two dots in one place, the one on top", nearestDot(places, 96, 14), 2);
check("a dot within reach", nearestDot(places, 200 + DOT_REACH, 150), 3);
check("no dot within reach", nearestDot(places, 200 + DOT_REACH + 1, 150), -1);
check("no dots at all", nearestDot([], 5, 5), -1);
checkThat("a dot can be reached from 24 pixels away", DOT_REACH >= 24);

/* A histogram: groups with round edges, and labels under the edges. */
const histogramOf = (starts, counts, overrides = {}) =>
  chartOf([], {
    type: "histogram",
    title: "Number of rows by sales (USD)",
    x_label: "Sales",
    x_type: "currency",
    x_unit: "USD",
    value_type: "integer",
    value_label: "Rows",
    series: [{ name: "Rows", data_type: null }],
    points: starts.map((start, index) => ({ x: start, at: start, values: [counts[index]] })),
    group_width: starts[1] - starts[0],
    ...overrides,
  });
const sales = histogramOf([10, 20, 30, 40, 50], [2, 2, 1, 2, 1]);
for (const width of [NARROW, WIDE]) {
  const layout = histogramLayout(sales, chartRows(sales), width, measure);
  check(`a histogram in ${width} pixels: what each group holds`, layout.ranges, [
    "10 to under 20",
    "20 to under 30",
    "30 to under 40",
    "40 to under 50",
    // The last group also holds its upper edge.
    "50 to 60",
  ]);
  check(`a histogram in ${width} pixels: a label under every edge`, layout.xLabels.map((label) => label.text), ["10", "20", "30", "40", "50", "60"]);
  check(`a histogram in ${width} pixels: the scale counts whole rows`, layout.yTicks, [0, 1, 2]);
  check(`a histogram in ${width} pixels: what the scales are`, [layout.xTitle, layout.yTitle, layout.centred], ["Sales (USD)", "Rows", false]);
  const plot = width - layout.yAxisWidth - layout.margin.left - layout.margin.right;
  check(`a histogram in ${width} pixels: the layout says how wide the plot is`, layout.plotWidth, plot);
  const boxes = layout.xLabels.map(({ edge, text }) => {
    const center = layout.yAxisWidth + layout.margin.left + (edge / 5) * plot;
    return [center - measure(text) / 2, center + measure(text) / 2];
  });
  checkThat(`a histogram in ${width} pixels: the labels fit`, fitBesideEachOther(boxes, width), JSON.stringify(boxes));
  checkThat(`a histogram in ${width} pixels: the read-out fits`, readoutWidth(layout.plotWidth).max <= layout.plotWidth);
}
const manyGroups = histogramOf(
  Array.from({ length: 22 }, (_, n) => 1000 + n * 250),
  Array.from({ length: 22 }, (_, n) => (n * 7) % 13),
);
for (const width of [NARROW, WIDE]) {
  const layout = histogramLayout(manyGroups, chartRows(manyGroups), width, measure);
  const plot = layout.plotWidth;
  const boxes = layout.xLabels.map(({ edge, text }) => {
    const center = layout.yAxisWidth + layout.margin.left + (edge / 22) * plot;
    return [center - measure(text) / 2, center + measure(text) / 2];
  });
  checkThat(`22 groups in ${width} pixels: the labels fit`, fitBesideEachOther(boxes, width), JSON.stringify(boxes));
  checkThat(`22 groups in ${width} pixels: the first edge has its label`, layout.xLabels[0].edge === 0);
  checkThat(`22 groups in ${width} pixels: at least three edges have one`, layout.xLabels.length >= 3, `${layout.xLabels.length}`);
  checkThat(
    `22 groups in ${width} pixels: the labels are evenly apart`,
    new Set(layout.xLabels.slice(1).map((label, index) => label.edge - layout.xLabels[index].edge)).size === 1,
  );
  checkThat(`22 groups in ${width} pixels: a bar is at least 3 pixels wide`, plot / 22 - HISTOGRAM_GAP >= 3, `${plot / 22}`);
  checkThat(`22 groups in ${width} pixels: a thin bar is less round`, layout.radius >= 1 && layout.radius <= 4 && layout.radius * 3 <= plot / 22);
}
const ratings = histogramOf([1, 2, 3, 4, 5], [1, 2, 0, 1, 3], { x_label: "Rating", x_type: "integer", x_unit: null });
const ratingsLayout = histogramLayout(ratings, chartRows(ratings), NARROW, measure);
check("whole numbers with a group each: the group is the number", ratingsLayout.ranges, ["1", "2", "3", "4", "5"]);
check("whole numbers with a group each: a label under each bar", [ratingsLayout.centred, ratingsLayout.xLabels], [
  true,
  [1, 2, 3, 4, 5].map((rating, edge) => ({ edge, text: String(rating) })),
]);
check("a group with no rows is still a group", chartData(chartRows(ratings))[2].s0, 0);
const ages = histogramOf([0, 20, 40, 60, 80], [1, 2, 3, 1, 1], { x_label: "Age", x_type: "integer", x_unit: null });
check("wider groups of whole numbers are named by their first and last number", histogramLayout(ages, chartRows(ages), NARROW, measure).ranges, [
  "0 to 19",
  "20 to 39",
  "40 to 59",
  "60 to 79",
  "80 to 99",
]);
const small = histogramOf([0, 0.1, 0.2, 0.3, 0.4], [1, 1, 0, 2, 1], { x_type: "decimal", x_unit: null });
check("small numbers keep their decimals", histogramLayout(small, chartRows(small), WIDE, measure).ranges, [
  "0 to under 0.1",
  "0.1 to under 0.2",
  "0.2 to under 0.3",
  "0.3 to under 0.4",
  "0.4 to 0.5",
]);
const millions = histogramOf([0, 2_000_000, 4_000_000], [5, 3, 9]);
check("large numbers are written short", histogramLayout(millions, chartRows(millions), WIDE, measure).ranges, [
  "0 to under 2M",
  "2M to under 4M",
  "4M to 6M",
]);
const percents = histogramOf([0, 25, 50, 75], [5, 3, 9, 1], { x_label: "Margin", x_type: "percentage", x_unit: null });
check("percentages have their sign", histogramLayout(percents, chartRows(percents), WIDE, measure).ranges[0], "0% to under 25%");
check("and no unit after their name", histogramLayout(percents, chartRows(percents), WIDE, measure).xTitle, "Margin");
check(
  "many rows in one group are written short on the scale",
  (({ yTicks, formatTick }) => yTicks.map(formatTick))(histogramLayout(histogramOf([0, 10], [42_000, 9_000]), chartRows(histogramOf([0, 10], [42_000, 9_000])), NARROW, measure)),
  ["0", "20K", "40K", "60K"],
);

for (const message of failures) console.error(message);

if (failures.length > 0) {
  console.error(`\n${failures.length} of ${checks} result-chart checks failed.`);
  process.exit(1);
}

console.log(`All ${checks} result-chart checks passed.`);
