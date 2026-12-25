/**
 * Turning the chart that the backend sends into something to draw (P22, and P45 for
 * areas, pies, scatter charts and histograms).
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

/**
 * The slice of a pie that adds up its smallest names. It is a gray, so that it reads as
 * "the rest" and not as one more name.
 */
export const OTHER_COLOR = "var(--chart-other)";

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
 * Round numbers for the scale, with 0 among them unless `fromZero` is false.
 *
 * Bars start at 0, and a line that starts higher makes a small change look large. The
 * dots of a scatter chart have no length to compare, so their scales start where the
 * numbers do.
 */
export function niceTicks(
  low: number,
  high: number,
  options: { wanted?: number; whole?: boolean; fromZero?: boolean } = {},
): number[] {
  const fromZero = options.fromZero ?? true;
  const from = fromZero ? Math.min(0, low) : Math.min(low, high);
  let to = fromZero ? Math.max(0, high) : Math.max(low, high);
  // Nothing but zeros, or one number alone, still needs a scale to stand on.
  if (to === from) to = from === 0 ? 1 : from + Math.abs(from) / 10;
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

/** What the numbers at one place add up to: the top edge of areas that are stacked. */
export function rowTotal(row: RowView): number {
  return row.values.reduce<number>((sum, value) => sum + (value ?? 0), 0);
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
  // Areas that lie on top of each other reach as high as their sum.
  const tops = chart.stacked ? rows.map(rowTotal) : values;
  const yTicks = niceTicks(Math.min(0, ...values), Math.max(0, ...tops), {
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

/* --------------------------------------------------------------------- a pie */

/** A pie is this wide at most, and never smaller than this beside its list. */
const PIE_MAX = 152;
const PIE_MIN = 120;
/** Between the pie and the list of its names. */
export const PIE_GAP = 16;
/**
 * What a row of the list needs beside its texts: the colored square, the room between
 * its four columns and the room at both ends.
 */
const LIST_ROOM = 8 + 3 * 12 + 2 * 4;
/** A longer name wraps in the list. */
const MAX_NAME = 160;
/** The total in the middle is written larger and bolder than the text that is measured. */
const CENTER_SCALE = 1.25;

const SHARE = new Intl.NumberFormat(UI_LOCALE, {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});

export interface SliceView {
  /** "r0", "r1", ... */
  key: string;
  /** The name, written like the table. */
  label: string;
  /** How large the slice is. A name with nothing has 0, and no slice. */
  value: number;
  /** The number, written like the table. */
  amount: string;
  /** Its part of the whole: "43.3%". The backend makes them add up to 100. */
  share: string;
  color: string;
}

export function pieSlices(chart: ResultChart): SliceView[] {
  const points = chart.points.slice(0, SERIES_COLORS.length);
  const rest = (chart.rest ?? 0) > 0 ? points.length - 1 : -1;
  return points.map((point, index) => {
    const value = point.values[0];
    const size = typeof value === "number" && Number.isFinite(value) ? value : 0;
    return {
      key: `r${index}`,
      // The name of the rest is the backend's, and no value of the column: no date.
      label:
        index === rest ? String(point.x) : (formatValue(point.x, chart.x_type) ?? EMPTY),
      value: Math.max(0, size),
      amount: formatChartValue(chart, size),
      share: `${SHARE.format(point.share ?? 0)}%`,
      color: index === rest ? OTHER_COLOR : SERIES_COLORS[index],
    };
  });
}

export interface PieLayout {
  /** The pie is as wide as it is high. */
  size: number;
  outerRadius: number;
  innerRadius: number;
  /** The list of names stands beside the pie. If not, under it. */
  beside: boolean;
  /** Each name has its share after its number. Not if the numbers are percentages. */
  shares: boolean;
  /** The whole, written in the middle. `null` if it has no room there. */
  center: { total: string; label: string | null } | null;
  /** The whole as the last row of the list, when it has no room in the middle. */
  totalRow: string | null;
}

/**
 * Where the pie and the list of its names go.
 *
 * The list has every name with its number and its share, so nothing has to be read off
 * the slices. It stands beside the pie where the panel is wide enough for both.
 */
export function pieLayout(
  chart: ResultChart,
  slices: readonly SliceView[],
  width: number,
  measure: Measure,
): PieLayout {
  // Percentages are their own shares, and their whole is 100%.
  const percentages = chart.value_type === "percentage";
  const widest = (texts: string[]) => Math.max(0, ...texts.map(measure));
  const list =
    LIST_ROOM +
    Math.min(MAX_NAME, widest(slices.map((slice) => slice.label))) +
    widest(slices.map((slice) => slice.amount)) +
    (percentages ? 0 : widest(slices.map((slice) => slice.share)));
  const beside = width - PIE_GAP - list >= PIE_MIN;
  const size = Math.max(
    1,
    Math.min(PIE_MAX, Math.floor(beside ? width - PIE_GAP - list : width)),
  );
  const outerRadius = size / 2 - 1;
  const innerRadius = Math.round(outerRadius * 0.62);
  const room = innerRadius * 2 - 12;
  const total =
    percentages || typeof chart.total !== "number"
      ? null
      : formatChartValue(chart, chart.total);
  const inTheMiddle = total !== null && measure(total) * CENTER_SCALE <= room;
  const name = formatValue(chart.series[0]?.name ?? null, null);
  return {
    size,
    outerRadius,
    innerRadius,
    beside,
    shares: !percentages,
    center: inTheMiddle
      ? { total, label: name !== null && measure(name) <= room - 6 ? name : null }
      : null,
    totalRow: inTheMiddle ? null : total,
  };
}

/* ----------------------------------------------------------- a scatter chart */

/** How close the pointer has to be to a dot. A dot of 8 pixels is hard to hit. */
export const DOT_REACH = 24;
/**
 * Between the frame and the first and last number of each scale. A dot on the lowest
 * number would otherwise lie half outside the chart, on the numbers of the scale.
 */
export const DOT_INSET = 6;

export interface DotView {
  /** "r0", "r1", ... */
  key: string;
  x: number;
  y: number;
  /** Which color it has: the place of its series. */
  series: number;
  /** What its row is called, written like the table. `null` if nothing names it. */
  name: string | null;
}

/** The dots, from left to right, as the backend sends them. */
export function scatterDots(chart: ResultChart): DotView[] {
  // A dot needs a color that the chart has.
  const colors = Math.min(chart.series.length, SERIES_COLORS.length);
  return chart.points.flatMap((point, index) => {
    const series = point.values.findIndex(
      (value) => typeof value === "number" && Number.isFinite(value),
    );
    if (series < 0 || series >= colors || !Number.isFinite(point.at)) {
      return [];
    }
    return [
      {
        key: `r${index}`,
        x: point.at,
        y: point.values[series] as number,
        series,
        name: formatValue(point.name ?? null, chart.name_type ?? null),
      },
    ];
  });
}

/** A column's name with its unit, as above the table: "Price (USD)". */
export function withUnit(
  label: string,
  unit: string | null | undefined,
  dataType: PlanDataType,
): string {
  // A percentage has its sign on every number of the scale.
  if (!unit || dataType === "percentage") return label;
  const escaped = unit.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  if (new RegExp(`(?<!\\w)${escaped}(?!\\w)`, "i").test(label)) return label;
  return `${label} (${unit})`;
}

export interface ScatterLayout {
  xTicks: number[];
  yTicks: number[];
  formatX: (value: number) => string;
  formatY: (value: number) => string;
  yAxisWidth: number;
  /** The numbers along the bottom that get a label: as many as fit beside each other. */
  xLabels: number[];
  /** Half of the first and of the last label stick out of the plot. */
  margin: { top: number; right: number; bottom: number; left: number };
  plotWidth: number;
  /** What the numbers along the bottom and up the side are: "Price (USD)". */
  xTitle: string;
  yTitle: string;
}

export function scatterLayout(
  chart: ResultChart,
  dots: readonly DotView[],
  width: number,
  measure: Measure,
): ScatterLayout {
  const across = dots.map((dot) => dot.x);
  const up = dots.map((dot) => dot.y);
  const yTicks = niceTicks(Math.min(...up), Math.max(...up), {
    fromZero: false,
    whole: chart.value_type === "integer",
  });
  const formatY = tickFormatter(yTicks, chart.value_type);
  const yAxisWidth =
    Math.max(...yTicks.map((tick) => measure(formatY(tick)))) + LABEL_GAP;
  // Many small steps, so that the scale ends close to the dots. A narrow panel has no
  // room for a label under each of them: `xLabels` has the ones that fit.
  const xTicks = niceTicks(Math.min(...across), Math.max(...across), {
    fromZero: false,
    wanted: 5,
    whole: chart.x_type === "integer",
  });
  const formatX = tickFormatter(xTicks, chart.x_type);
  const label = Math.max(...xTicks.map((tick) => measure(formatX(tick))));
  // The first and the last label are centred on their numbers, which lie `DOT_INSET`
  // inside the plot. What still sticks out needs room.
  const out = Math.ceil(label / 2) - DOT_INSET;
  const left = Math.max(0, out - yAxisWidth);
  const right = Math.max(2, out + 2);
  const plot = Math.max(1, width - yAxisWidth - left - right);
  const span = xTicks[xTicks.length - 1] - xTicks[0] || 1;
  const centers = xTicks.map(
    (tick) => DOT_INSET + ((tick - xTicks[0]) / span) * (plot - 2 * DOT_INSET),
  );
  const value = chart.value_label ?? formatValue(chart.series[0]?.name ?? null, null);
  return {
    xTicks,
    yTicks,
    formatX,
    formatY,
    yAxisWidth,
    xLabels: pickLabels(centers, label).map((index) => xTicks[index]),
    // The top number of the scale is centred on its line, so half of it is above.
    margin: { top: Math.max(0, 10 - DOT_INSET), right, bottom: 0, left },
    plotWidth: plot,
    xTitle: withUnit(chart.x_label, chart.x_unit, chart.x_type),
    yTitle: withUnit(value ?? "", chart.value_unit, chart.value_type),
  };
}

/**
 * The dot that the pointer is closest to, if one is within reach. -1 if none is.
 *
 * The pointer only has to be closest, and not exactly on a dot. Of two dots at the same
 * distance, the later one wins: it is drawn on top.
 */
export function nearestDot(
  places: ReadonlyArray<{ x: number; y: number }>,
  x: number,
  y: number,
  reach = DOT_REACH,
): number {
  let nearest = -1;
  let closest = reach * reach;
  places.forEach((place, index) => {
    const distance = (place.x - x) ** 2 + (place.y - y) ** 2;
    if (distance <= closest) {
      closest = distance;
      nearest = index;
    }
  });
  return nearest;
}

/* --------------------------------------------------------------- a histogram */

/** Between two bars that touch. The page's background shows through. */
export const HISTOGRAM_GAP = 2;

export interface HistogramLayout {
  yTicks: number[];
  formatTick: (value: number) => string;
  yAxisWidth: number;
  /**
   * The labels along the bottom. `edge` 0 is the left end of the first group, 1 is
   * where the first group ends and the second starts, and so on. If `centred`, the
   * label stands under the middle of group `edge` instead.
   */
  xLabels: Array<{ edge: number; text: string }>;
  /** Whole numbers that each have a group of their own, such as ratings from 1 to 5. */
  centred: boolean;
  /** What each group holds, for its read-out: "100 to under 200". */
  ranges: string[];
  margin: { top: number; right: number; bottom: number; left: number };
  plotWidth: number;
  /** How round the top of a bar is. A thin bar is less round. */
  radius: number;
  xTitle: string;
  yTitle: string;
}

/**
 * Where the groups of a histogram and their labels go.
 *
 * A group reaches from its edge to the next one. The backend sends where each group
 * starts and how wide all of them are. A whole number column has groups such as "20 to
 * 39". Any other column has "20 to under 40", and its last group also holds its upper
 * edge.
 */
export function histogramLayout(
  chart: ResultChart,
  rows: readonly RowView[],
  width: number,
  measure: Measure,
): HistogramLayout {
  const step = chart.group_width ?? ((rows[1]?.at ?? 1) - (rows[0]?.at ?? 0) || 1);
  const whole = chart.x_type === "integer";
  const centred = whole && step === 1;
  const round = (value: number) => Number(value.toPrecision(12));
  const edges = [
    ...rows.map((row) => round(row.at)),
    round((rows[rows.length - 1]?.at ?? 0) + step),
  ];
  const formatEdge = tickFormatter(edges, chart.x_type);
  const counts = rows.map((row) => row.values[0] ?? 0);
  const yTicks = niceTicks(0, Math.max(0, ...counts), { whole: true });
  const formatTick = tickFormatter(yTicks, "integer");
  const yAxisWidth =
    Math.max(...yTicks.map((tick) => measure(formatTick(tick)))) + LABEL_GAP;

  const texts = (centred ? edges.slice(0, -1) : edges).map(formatEdge);
  const label = Math.max(...texts.map(measure));
  // A label under an edge is centred on it, so half of it sticks out at both ends.
  const left = centred ? 0 : Math.max(0, Math.ceil(label / 2) - yAxisWidth);
  const right = centred ? 2 : Math.ceil(label / 2) + 2;
  const plot = Math.max(1, width - yAxisWidth - left - right);
  const band = plot / Math.max(1, rows.length);
  // Every label, every second one, every fifth one: as many as fit beside each other.
  const stride =
    [1, 2, 5, 10, 20, 50].find((count) => count * band >= label + TICK_GAP) ??
    Math.max(1, rows.length);
  return {
    yTicks,
    formatTick,
    yAxisWidth,
    xLabels: texts.flatMap((text, edge) => (edge % stride === 0 ? [{ edge, text }] : [])),
    centred,
    ranges: rows.map((_, index) => {
      const from = formatEdge(edges[index]);
      if (centred) return from;
      if (whole) return `${from} to ${formatEdge(round(edges[index + 1] - 1))}`;
      const to = formatEdge(edges[index + 1]);
      return index === rows.length - 1 ? `${from} to ${to}` : `${from} to under ${to}`;
    }),
    margin: { top: 10, right, bottom: 0, left },
    plotWidth: plot,
    radius: Math.max(1, Math.min(4, Math.floor((band - HISTOGRAM_GAP) / 3))),
    xTitle: withUnit(chart.x_label, chart.x_unit, chart.x_type),
    yTitle: chart.value_label ?? "",
  };
}
