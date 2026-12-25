/**
 * Turning the chart that the backend sends into something to draw (P22).
 *
 * The backend has checked the chart and taken every number from the full result, so
 * nothing is calculated here. This only decides how the chart reads in a panel that is
 * 320 to 480 pixels wide: which labels fit along the bottom, where a long name wraps,
 * and how a number is written. Names, numbers, dates, % and currencies are written like
 * the table, with the same function.
 *
 * Kept out of the component so that it can be checked on its own
 * (`npm run verify:result-chart`), and so that the component only draws.
 */

import type {
  PlanDataType,
  ResultChart,
} from "@/lib/data-analysis/execution/execution-types";
import { EMPTY, formatValue } from "@/lib/data-analysis/execution/result-preview";
import { UI_LOCALE, formatCount } from "@/lib/data-analysis/format";

/** How wide a text is in the chart, in pixels. The browser measures it. */
export type Measure = (text: string) => number;

/** The colors of a chart, in this order. `globals.css` says what they are. */
export const SERIES_COLORS = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
] as const;

/** All text in a chart has this size, so one measurement fits all of it. */
export const FONT_SIZE = 11;
export const LINE_HEIGHT = 14;
/** Between the names of the groups and their bars. */
export const LABEL_GAP = 8;

/** A long name wraps onto this many lines. A longer one keeps its start and its end. */
const MAX_LABEL_LINES = 4;
/** Between two labels along the bottom, so that they never touch. */
const TICK_GAP = 12;
/** Between the end of a bar and its number. */
const END_GAP = 5;

export interface SeriesView {
  /** Where its numbers are in a row of the chart's data: "s0", "s1", ... */
  key: string;
  /** A column label, or a value written like the table. */
  name: string;
  color: string;
}

export interface RowView {
  /** "r0", "r1", ... Two rows can read the same, but they never share a key. */
  key: string;
  at: number;
  /** The place along the bottom, or the name of the group, written like the table. */
  label: string;
  /** One number for each series. `null` is a gap, never a 0. */
  values: Array<number | null>;
}

export function chartSeries(chart: ResultChart): SeriesView[] {
  return chart.series.slice(0, SERIES_COLORS.length).map((series, index) => ({
    key: `s${index}`,
    name: formatValue(series.name, series.data_type) ?? EMPTY,
    color: SERIES_COLORS[index],
  }));
}

export function chartRows(chart: ResultChart): RowView[] {
  const count = Math.min(chart.series.length, SERIES_COLORS.length);
  return chart.points.map((point, index) => ({
    key: `r${index}`,
    at: point.at,
    label: formatValue(point.x, chart.x_type) ?? EMPTY,
    values: Array.from({ length: count }, (_, series) => {
      const value = point.values[series];
      return typeof value === "number" && Number.isFinite(value) ? value : null;
    }),
  }));
}

/** The rows in the shape that Recharts reads: `{ key, at, s0, s1, ... }`. */
export function chartData(
  rows: readonly RowView[],
): Array<Record<string, string | number | null>> {
  return rows.map((row) => {
    const entry: Record<string, string | number | null> = {
      key: row.key,
      at: row.at,
    };
    row.values.forEach((value, index) => {
      entry[`s${index}`] = value;
    });
    return entry;
  });
}

/** A number of the chart, written like the table. A gap is written like an empty cell. */
export function formatChartValue(chart: ResultChart, value: number | null): string {
  return formatValue(value, chart.value_type) ?? EMPTY;
}

/* ------------------------------------------------------------------ the scale */

/**
 * Round numbers for the scale, always with 0 among them.
 *
 * Bars start at 0, and a line that starts higher makes a small change look large.
 */
export function niceTicks(
  low: number,
  high: number,
  options: { wanted?: number; whole?: boolean } = {},
): number[] {
  const from = Math.min(0, low);
  // Nothing but zeros still needs a scale to stand on.
  const to = Math.max(0, high) || (from === 0 ? 1 : 0);
  const rough = (to - from) / (options.wanted ?? 4);
  const power = 10 ** Math.floor(Math.log10(rough));
  let step =
    [1, 2, 2.5, 5, 10].map((size) => size * power).find((size) => size >= rough) ??
    10 * power;
  // Half an order makes no sense on a scale of counts.
  if (options.whole) step = Math.max(1, Math.ceil(step));
  const first = Math.floor(from / step + 1e-9);
  const last = Math.ceil(to / step - 1e-9);
  return Array.from({ length: last - first + 1 }, (_, index) =>
    Number(((first + index) * step).toPrecision(12)),
  );
}

const COMPACT = new Intl.NumberFormat(UI_LOCALE, {
  notation: "compact",
  maximumFractionDigits: 2,
});

/**
 * How the numbers of a scale are written. One way for the whole scale.
 *
 * A scale that reaches 10,000 is written short, as 10K and 1.5M. There is no room for
 * more beside a chart that is 300 pixels wide. The numbers of the chart itself are
 * written in full, like the table.
 */
export function tickFormatter(
  ticks: readonly number[],
  valueType: PlanDataType,
): (value: number) => string {
  const sign = valueType === "percentage" ? "%" : "";
  const reach = Math.max(...ticks.map((tick) => Math.abs(tick)));
  if (reach >= 10_000) return (value) => `${COMPACT.format(value)}${sign}`;
  if (ticks.every(Number.isInteger)) {
    return (value) => `${formatCount(value)}${sign}`;
  }
  return (value) => `${formatValue(value, "decimal") ?? ""}${sign}`;
}

/* ------------------------------------------------------------------- the line */

/**
 * Choose the places along the bottom that get a label, so that no two labels touch.
 *
 * Every label is centred on its place and counts as `width` wide. The last place always
 * gets one: it is the newest month.
 */
export function pickLabels(
  centers: readonly number[],
  width: number,
  gap = TICK_GAP,
): number[] {
  const picked: number[] = [];
  let free = Number.POSITIVE_INFINITY;
  for (let index = centers.length - 1; index >= 0; index -= 1) {
    if (centers[index] + width / 2 + gap > free) continue;
    picked.unshift(index);
    free = centers[index] - width / 2;
  }
  return picked;
}

/** Whether a point has no neighbour on its line, so that only a dot can show it. */
export function standsAlone(
  rows: readonly RowView[],
  series: number,
  index: number,
): boolean {
  const has = (at: number) => (rows[at]?.values[series] ?? null) !== null;
  return has(index) && !has(index - 1) && !has(index + 1);
}

export interface LineLayout {
  yTicks: number[];
  formatTick: (value: number) => string;
  yAxisWidth: number;
  /** The `at` of each place along the bottom that gets a label. */
  xTicks: number[];
  /** Half of the first and of the last label stick out of the plot. */
  margin: { top: number; right: number; bottom: number; left: number };
  /** The room between the scale and the right edge, where the line runs. */
  plotWidth: number;
  /** A dot on every point. If not, only a point without neighbours gets one. */
  dots: boolean;
}

export function lineLayout(
  chart: ResultChart,
  rows: readonly RowView[],
  width: number,
  measure: Measure,
): LineLayout {
  const values = rows.flatMap((row) => row.values).filter((value) => value !== null);
  const yTicks = niceTicks(Math.min(0, ...values), Math.max(0, ...values), {
    whole: chart.value_type === "integer",
  });
  const formatTick = tickFormatter(yTicks, chart.value_type);
  const yAxisWidth =
    Math.max(...yTicks.map((tick) => measure(formatTick(tick)))) + LABEL_GAP;
  const label = Math.max(...rows.map((row) => measure(row.label)));
  const left = Math.max(0, Math.ceil(label / 2) - yAxisWidth);
  const right = Math.ceil(label / 2) + 2;
  const plot = Math.max(1, width - yAxisWidth - left - right);
  const first = rows[0]?.at ?? 0;
  const span = (rows[rows.length - 1]?.at ?? 0) - first || 1;
  const centers = rows.map((row) => ((row.at - first) / span) * plot);
  return {
    yTicks,
    formatTick,
    yAxisWidth,
    xTicks: pickLabels(centers, label).map((index) => rows[index].at),
    // The top number of the scale is centred on its line, so half of it is above.
    margin: { top: 10, right, bottom: 0, left },
    plotWidth: plot,
    dots: rows.length < 2 || plot / (rows.length - 1) >= 14,
  };
}

/**
 * How wide the read-out under the pointer may be.
 *
 * The chart keeps the read-out inside the plot, but only if it fits there. A wider one
 * would leave the panel. So it is never wider than the plot, and a long name wraps.
 */
export function readoutWidth(plotWidth: number): { min: number; max: number } {
  const max = Math.max(96, Math.min(240, Math.floor(plotWidth)));
  return { min: Math.min(128, max), max };
}

/* ------------------------------------------------------------------- the bars */

/**
 * Wrap a name onto lines that fit a width.
 *
 * It breaks after a space, a hyphen, a slash or a comma, and inside a word only if the
 * word alone is too long. A name that needs more lines keeps its start and its end:
 * long product names often differ only at the end.
 */
export function wrapLabel(
  text: string,
  width: number,
  measure: Measure,
  maxLines = MAX_LABEL_LINES,
): string[] {
  const lines: string[] = [];
  let line = "";
  for (let part of text.match(/[^\s\-/,]*[\s\-/,]*/g) ?? []) {
    while (part) {
      if (measure((line + part).trimEnd()) <= width) {
        line += part;
        break;
      }
      if (line.trim()) {
        lines.push(line.trimEnd());
        line = "";
        continue;
      }
      let cut = part.length - 1;
      while (cut > 1 && measure(part.slice(0, cut)) > width) cut -= 1;
      lines.push(part.slice(0, cut));
      part = part.slice(cut);
    }
  }
  if (line.trim()) lines.push(line.trimEnd());
  if (lines.length <= maxLines) return lines.length > 0 ? lines : [text];

  let start = text.length - 1;
  while (start > 0 && measure(`…${text.slice(start - 1).trimStart()}`) <= width) {
    start -= 1;
  }
  return [...lines.slice(0, maxLines - 1), `…${text.slice(start).trimStart()}`];
}

export interface BarLayout {
  /** The name of each group, wrapped to the width of the column of names. */
  labels: string[][];
  labelWidth: number;
  /** The number at the end of each bar, written like the table. */
  ends: string[][];
  barSize: number;
  barGap: number;
  rowHeight: number;
  height: number;
  /** From 0, or from the lowest number if one is below 0. */
  domain: [number, number];
  /** Room at both ends of the scale for the numbers of the bars. */
  padding: { left: number; right: number };
  /** The room beside the names: the bars and their numbers. */
  plotWidth: number;
}

export function barLayout(
  chart: ResultChart,
  rows: readonly RowView[],
  width: number,
  measure: Measure,
): BarLayout {
  const count = rows[0]?.values.length ?? 1;
  const barSize = count === 1 ? 14 : 10;
  const barGap = 2;
  const ends = rows.map((row) =>
    row.values.map((value) => formatChartValue(chart, value)),
  );
  let below = 0;
  let above = 0;
  let low = 0;
  let high = 0;
  rows.forEach((row, at) =>
    row.values.forEach((value, series) => {
      const text = measure(ends[at][series]) + END_GAP + 2;
      if (value !== null && value < 0) below = Math.max(below, text);
      else above = Math.max(above, text);
      low = Math.min(low, value ?? 0);
      high = Math.max(high, value ?? 0);
    }),
  );

  // The names get up to 45% of the width. The bars always keep 48 pixels.
  const widest = Math.max(...rows.map((row) => measure(row.label)));
  const labelWidth = Math.max(
    24,
    Math.min(
      widest,
      Math.floor(width * 0.45),
      width - LABEL_GAP - below - above - 48,
    ),
  );
  const labels = rows.map((row) => wrapLabel(row.label, labelWidth, measure));
  const lines = Math.max(...labels.map((label) => label.length));
  const bars = count * barSize + (count - 1) * barGap;
  const rowHeight = Math.max(lines * LINE_HEIGHT, bars) + 10;
  return {
    labels,
    labelWidth,
    ends,
    barSize,
    barGap,
    rowHeight,
    height: rows.length * rowHeight + 8,
    domain: [low, high === low ? low + 1 : high],
    padding: { left: below, right: above },
    plotWidth: width - labelWidth - LABEL_GAP,
  };
}
