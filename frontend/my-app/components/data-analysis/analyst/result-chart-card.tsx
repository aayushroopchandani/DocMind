"use client";

import {
  Component,
  useCallback,
  useEffect,
  useMemo,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from "react";
import {
  ChartArea,
  ChartBar,
  ChartColumn,
  ChartLine,
  ChartPie,
  ChartScatter,
  type LucideIcon,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  Pie,
  PieChart,
  ReferenceLine,
  Scatter,
  ScatterChart,
  XAxis,
  YAxis,
  usePlotArea,
  useXAxisScale,
  useYAxisScale,
  type DotItemDotProps,
  type ScatterShapeProps,
} from "recharts";
import {
  ChartContainer,
  ChartTooltip,
  type ChartConfig,
} from "@/components/ui/chart";
import type {
  ChartType,
  ExecutionChartResponse,
  ResultChart,
} from "@/lib/data-analysis/execution/execution-types";
import { EMPTY, formatValue } from "@/lib/data-analysis/execution/result-preview";
import {
  DOT_INSET,
  FONT_SIZE,
  HISTOGRAM_GAP,
  LABEL_GAP,
  LINE_HEIGHT,
  PIE_GAP,
  barLayout,
  chartData,
  chartRows,
  chartSeries,
  formatChartValue,
  histogramLayout,
  lineLayout,
  nearestDot,
  pieLayout,
  pieSlices,
  readoutWidth,
  rowTotal,
  scatterDots,
  scatterLayout,
  standsAlone,
  type BarLayout,
  type DotView,
  type HistogramLayout,
  type Measure,
  type RowView,
  type SeriesView,
} from "@/lib/data-analysis/execution/result-chart";
import { cn } from "@/lib/utils";

/**
 * The chart under the result table (P22, and P45 for more types).
 *
 * The backend has checked the chart and taken every number from the full result. This
 * only draws it. Bars are horizontal: the panel is 320 to 480 pixels wide, so names
 * need a column of their own, and under vertical bars they would overlap. A line and
 * an area run from left to right, with a gap where the table has no value. A pie has
 * a list of its names beside it, with every number. A scatter chart has a dot for each
 * row, and a histogram has a bar for each group of numbers.
 *
 * An answer can also have no chart and a reason that the user should hear, such as
 * "Heatmaps aren't available yet." Then only that line is shown.
 */

interface Props {
  answer: ExecutionChartResponse;
}

export function ResultChartCard({ answer }: Props) {
  if (answer.chart) {
    return (
      <OnlyTheChart chart={answer.chart}>
        <ChartCard chart={answer.chart} />
      </OnlyTheChart>
    );
  }
  if (!answer.reason) return null;
  return (
    <div
      role="note"
      className="rounded-lg border border-dashed border-border/80 px-3 py-2"
    >
      <p className="wrap-break-word text-xs leading-relaxed text-muted-foreground">
        {answer.reason}
      </p>
    </div>
  );
}

/**
 * A mistake in the chart never costs the answer, in the page as in the backend. If
 * drawing fails, the panel has no chart, and the table and its sentence stay. The
 * chart of the next answer is tried again.
 *
 * A plain React boundary: Next's own, `unstable_catchError`, is still marked unstable.
 */
class OnlyTheChart extends Component<
  { chart: ResultChart; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidUpdate(before: { chart: ResultChart }) {
    if (this.state.failed && before.chart !== this.props.chart) {
      this.setState({ failed: false });
    }
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

const LINE_CHART_HEIGHT = 200;
const SCATTER_HEIGHT = 220;
const HISTOGRAM_HEIGHT = 200;
/** What a point is drawn on, so that it stands out from a line that crosses it. */
const SURFACE = "var(--card)";

interface DrawingProps {
  chart: ResultChart;
  rows: RowView[];
  series: SeriesView[];
  width: number;
  measure: Measure;
}

/** How each type is drawn, and the small picture beside its heading. */
const DRAWINGS: Record<
  ChartType,
  { icon: LucideIcon; draw: (props: DrawingProps) => ReactNode }
> = {
  bar: { icon: ChartBar, draw: Bars },
  line: { icon: ChartLine, draw: Lines },
  area: { icon: ChartArea, draw: Lines },
  pie: { icon: ChartPie, draw: Slices },
  scatter: { icon: ChartScatter, draw: Dots },
  histogram: { icon: ChartColumn, draw: Groups },
};

function ChartCard({ chart }: { chart: ResultChart }) {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const width = useWidth(box);
  const measure = useMeasure(box);
  const series = useMemo(() => chartSeries(chart), [chart]);
  const rows = useMemo(() => chartRows(chart), [chart]);
  // A backend that is newer than this page can send a type that it can't draw yet.
  const kind = DRAWINGS[chart.type] as (typeof DRAWINGS)[ChartType] | undefined;
  if (!kind) return null;
  const { icon: Icon, draw: Drawing } = kind;

  return (
    <figure
      aria-label={chart.title}
      className="rounded-lg border border-border bg-card/60"
    >
      <figcaption className="flex items-start gap-1.5 border-b border-border px-3 py-2">
        <Icon className="mt-0.5 size-3.5 shrink-0 text-[color:var(--accent-cyan)]" />
        <p className="min-w-0 flex-1 wrap-break-word text-xs font-medium text-foreground">
          {chart.title}
        </p>
      </figcaption>

      <div className="flex flex-col gap-2 px-2.5 py-2.5">
        {series.length > 1 ? <Legend series={series} type={chart.type} /> : null}
        <div ref={setBox} className="w-full min-w-0">
          {width > 0 && rows.length > 0 ? (
            <Drawing
              chart={chart}
              rows={rows}
              series={series}
              width={width}
              measure={measure}
            />
          ) : null}
        </div>
        {chart.notes.map((note) => (
          <p
            key={note}
            className="wrap-break-word text-[11px] leading-relaxed text-muted-foreground"
          >
            {note}
          </p>
        ))}
      </div>
    </figure>
  );
}

/** The key of a color looks like its mark: a stroke for a line, a dot for a dot. */
function keyShape(type: ChartType): string {
  if (type === "line") return "h-0.5 w-3 rounded-full";
  if (type === "scatter") return "size-2 rounded-full";
  return "size-2 rounded-[2px]";
}

/** Which color is which. A chart with one color has its heading for that. */
function Legend({ series, type }: { series: SeriesView[]; type: ChartType }) {
  return (
    <ul className="flex flex-wrap gap-x-3 gap-y-1">
      {series.map((item) => (
        <li
          key={item.key}
          className="flex min-w-0 items-center gap-1.5 text-[11px] text-foreground"
        >
          <span
            aria-hidden
            className={cn("shrink-0", keyShape(type))}
            style={{ backgroundColor: item.color }}
          />
          <span className="min-w-0 wrap-break-word">{item.name}</span>
        </li>
      ))}
    </ul>
  );
}

function configOf(series: SeriesView[]): ChartConfig {
  return Object.fromEntries(
    series.map((item) => [item.key, { label: item.name, color: item.color }]),
  );
}

/** What the numbers along the bottom or up the side are, such as "Price (USD)". */
function AxisTitle({ children, end }: { children: string; end?: boolean }) {
  if (!children) return null;
  return (
    <p
      className={cn(
        "wrap-break-word text-[11px] leading-tight text-muted-foreground",
        end && "text-end",
      )}
    >
      {children}
    </p>
  );
}

/* ------------------------------------------------------------ lines and areas */

function Lines({ chart, rows, series, width, measure }: DrawingProps) {
  const layout = useMemo(
    () => lineLayout(chart, rows, width, measure),
    [chart, rows, width, measure],
  );
  const data = useMemo(() => chartData(rows), [rows]);
  const labels = useMemo(
    () => new Map(rows.map((row) => [row.at, row.label])),
    [rows],
  );
  const { yTicks } = layout;
  const area = chart.type === "area";
  const Chart: typeof LineChart = area ? AreaChart : LineChart;

  return (
    <ChartContainer
      config={configOf(series)}
      className="aspect-auto w-full"
      style={{ height: LINE_CHART_HEIGHT }}
      initialDimension={{ width, height: LINE_CHART_HEIGHT }}
    >
      <Chart data={data} margin={layout.margin}>
        <CartesianGrid vertical={false} />
        <YAxis
          type="number"
          domain={[yTicks[0], yTicks[yTicks.length - 1]]}
          ticks={yTicks}
          tickFormatter={layout.formatTick}
          width={layout.yAxisWidth}
          tick={{ fontSize: FONT_SIZE }}
          tickLine={false}
          tickSize={0}
          axisLine={false}
          tickMargin={LABEL_GAP}
          interval={0}
        />
        <XAxis
          type="number"
          dataKey="at"
          domain={[rows[0].at, rows[rows.length - 1].at]}
          ticks={layout.xTicks}
          tickFormatter={(at: number) => labels.get(at) ?? ""}
          tick={{ fontSize: FONT_SIZE }}
          tickLine={false}
          tickSize={0}
          axisLine={false}
          // Room for the lowest number of the scale, which sits beside this row.
          tickMargin={LABEL_GAP + 4}
          interval={0}
          height={24}
        />
        {yTicks[0] < 0 ? (
          <ReferenceLine y={0} stroke="var(--muted-foreground)" strokeOpacity={0.6} />
        ) : null}
        <ChartTooltip
          isAnimationActive={false}
          // A month without orders has a read-out too: it says that there is no value.
          filterNull={false}
          cursor={{ stroke: "var(--muted-foreground)", strokeOpacity: 0.6 }}
          content={({ active, label, payload }) => {
            const row = active ? rowAt(rows, label, payload) : undefined;
            if (!row) return null;
            const lines = seriesLines(chart, series, row);
            // The top edge of areas that are stacked is their total, so it is named.
            if (chart.stacked) {
              lines.push({
                key: "total",
                name: "Total",
                value: formatChartValue(chart, rowTotal(row)),
              });
            }
            return (
              <Readout
                heading={row.label}
                lines={lines}
                room={layout.plotWidth}
                type={chart.type}
              />
            );
          }}
        />
        {series.map((item, index) => {
          const marks = {
            dataKey: item.key,
            type: "linear" as const,
            stroke: item.color,
            strokeWidth: 2,
            strokeLinecap: "round" as const,
            strokeLinejoin: "round" as const,
            // An empty value is a gap. Joining its neighbours would draw a number
            // that isn't in the table.
            connectNulls: false,
            isAnimationActive: false,
            activeDot: { r: 4, stroke: SURFACE, strokeWidth: 2 },
            dot: ({ cx, cy, index: at, key }: DotItemDotProps) =>
              typeof cx === "number" &&
              typeof cy === "number" &&
              (layout.dots || standsAlone(rows, index, at)) ? (
                <circle
                  key={key}
                  cx={cx}
                  cy={cy}
                  r={layout.dots ? 3.5 : 4}
                  fill={item.color}
                  stroke={SURFACE}
                  strokeWidth={2}
                />
              ) : (
                <g key={key} />
              ),
          };
          return area ? (
            <Area
              key={item.key}
              {...marks}
              fill={item.color}
              // A light wash down to 0. The line on top carries the number.
              fillOpacity={0.14}
              stackId={chart.stacked ? "stack" : undefined}
            />
          ) : (
            <Line key={item.key} {...marks} />
          );
        })}
      </Chart>
    </ChartContainer>
  );
}

/* ------------------------------------------------------------------- the bars */

function Bars({ chart, rows, series, width, measure }: DrawingProps) {
  const layout = useMemo(
    () => barLayout(chart, rows, width, measure),
    [chart, rows, width, measure],
  );
  const data = useMemo(() => chartData(rows), [rows]);

  return (
    <ChartContainer
      config={configOf(series)}
      className="aspect-auto w-full"
      style={{ height: layout.height }}
      initialDimension={{ width, height: layout.height }}
    >
      <BarChart
        data={data}
        layout="vertical"
        margin={{ top: 4, right: 0, bottom: 4, left: 0 }}
        barGap={layout.barGap}
        barCategoryGap={0}
      >
        <XAxis type="number" hide domain={layout.domain} padding={layout.padding} />
        <YAxis
          type="category"
          dataKey="key"
          width={layout.labelWidth + LABEL_GAP}
          tick={false}
          tickLine={false}
          axisLine={false}
          interval={0}
        />
        <ChartTooltip
          isAnimationActive={false}
          filterNull={false}
          cursor={{ fill: "var(--muted)", fillOpacity: 0.6 }}
          content={({ active, label, payload }) => {
            const row = active ? rowAt(rows, label, payload) : undefined;
            return row ? (
              <Readout
                heading={row.label}
                lines={seriesLines(chart, series, row)}
                room={layout.plotWidth}
                type={chart.type}
              />
            ) : null;
          }}
        />
        {series.map((item) => (
          <Bar
            key={item.key}
            dataKey={item.key}
            fill={item.color}
            barSize={layout.barSize}
            // Round at the end that shows the number, square where the bar starts.
            radius={[0, 4, 4, 0]}
            isAnimationActive={false}
          />
        ))}
        <BarText rows={rows} layout={layout} />
      </BarChart>
    </ChartContainer>
  );
}

/**
 * The names of the groups, the line that every bar starts from, and the number at the
 * end of each bar. A gap gets a dash where its bar would start, like an empty cell.
 */
function BarText({ rows, layout }: { rows: RowView[]; layout: BarLayout }) {
  const x = useXAxisScale();
  const y = useYAxisScale();
  const plot = usePlotArea();
  const zero = x?.(0);
  if (!x || !y || !plot || zero === undefined) return null;
  const count = rows[0]?.values.length ?? 0;
  const pitch = layout.barSize + layout.barGap;
  const nameAt = plot.x - LABEL_GAP;

  return (
    <g fontSize={FONT_SIZE}>
      <line
        x1={zero}
        x2={zero}
        y1={plot.y}
        y2={plot.y + plot.height}
        stroke="var(--muted-foreground)"
        strokeOpacity={0.4}
      />
      {rows.map((row, at) => {
        const middle = y(row.key, { position: "middle" });
        if (middle === undefined) return null;
        const lines = layout.labels[at];
        return (
          <g key={row.key}>
            <text textAnchor="end" className="fill-foreground">
              <title>{row.label}</title>
              {lines.map((line, number) => (
                <tspan
                  key={number}
                  x={nameAt}
                  y={middle + (number - (lines.length - 1) / 2) * LINE_HEIGHT}
                  dy="0.35em"
                >
                  {line}
                </tspan>
              ))}
            </text>
            {row.values.map((value, number) => {
              const below = value !== null && value < 0;
              const end = value === null ? zero : (x(value) ?? zero);
              return (
                <text
                  key={number}
                  x={below ? end - 5 : end + 5}
                  y={middle + (number - (count - 1) / 2) * pitch}
                  dy="0.35em"
                  textAnchor={below ? "end" : "start"}
                  className={
                    value === null ? "fill-muted-foreground/70" : "fill-foreground"
                  }
                >
                  {layout.ends[at][number]}
                </text>
              );
            })}
          </g>
        );
      })}
    </g>
  );
}

/* ----------------------------------------------------------------------- a pie */

/**
 * A ring of slices, with the whole in the middle and a list of every name.
 *
 * The list has each number and each share, so nothing has to be read off a slice, and
 * a name with nothing is still there. Pointing at a slice or at a name shows which
 * two belong together.
 */
function Slices({ chart, width, measure }: DrawingProps) {
  const slices = useMemo(() => pieSlices(chart), [chart]);
  const layout = useMemo(
    () => pieLayout(chart, slices, width, measure),
    [chart, slices, width, measure],
  );
  const [pointed, setPointed] = useState<string | null>(null);
  const drawn = useMemo(
    () =>
      slices
        .filter((slice) => slice.value > 0)
        .map((slice) => ({
          key: slice.key,
          value: slice.value,
          // The other slices step back, so that the one under the pointer stands out.
          fill:
            pointed === null || pointed === slice.key
              ? slice.color
              : `color-mix(in oklch, ${slice.color} 40%, transparent)`,
        })),
    [slices, pointed],
  );

  return (
    <div
      className={cn("flex", layout.beside ? "items-center" : "flex-col items-center")}
      style={{ gap: PIE_GAP }}
    >
      <div
        className="relative shrink-0"
        style={{ width: layout.size, height: layout.size }}
      >
        <ChartContainer
          config={{}}
          className="aspect-auto size-full"
          initialDimension={{ width: layout.size, height: layout.size }}
        >
          <PieChart margin={{ top: 0, right: 0, bottom: 0, left: 0 }}>
            <Pie
              data={drawn}
              dataKey="value"
              nameKey="key"
              innerRadius={layout.innerRadius}
              outerRadius={layout.outerRadius}
              // From the top, clockwise: the largest slice starts at 12 o'clock.
              startAngle={90}
              endAngle={-270}
              // The background shows between two slices. No slice has a border.
              stroke={SURFACE}
              strokeWidth={2}
              isAnimationActive={false}
              onMouseEnter={(slice: { key?: unknown }) =>
                setPointed(typeof slice.key === "string" ? slice.key : null)
              }
              onMouseLeave={() => setPointed(null)}
            />
          </PieChart>
        </ChartContainer>
        {layout.center ? (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-0.5">
            <span className="text-[13px] font-semibold leading-none text-foreground">
              {layout.center.total}
            </span>
            {layout.center.label ? (
              <span className="text-[10px] leading-none text-muted-foreground">
                {layout.center.label}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>

      <ul className="grid w-full min-w-0 grid-cols-[auto_minmax(0,1fr)_auto_auto] gap-x-3 text-[11px]">
        {slices.map((slice) => (
          <li
            key={slice.key}
            className={cn(
              "col-span-4 grid grid-cols-subgrid items-baseline rounded-sm px-1 py-0.5",
              pointed === slice.key && "bg-muted",
            )}
            onMouseEnter={() => setPointed(slice.value > 0 ? slice.key : null)}
            onMouseLeave={() => setPointed(null)}
          >
            <span
              aria-hidden
              className="size-2 translate-y-px rounded-[2px]"
              style={{ backgroundColor: slice.color }}
            />
            <span className="min-w-0 wrap-break-word text-foreground">{slice.label}</span>
            <span className="text-end font-medium tabular-nums text-foreground">
              {slice.amount}
            </span>
            <span className="text-end tabular-nums text-muted-foreground">
              {layout.shares ? slice.share : null}
            </span>
          </li>
        ))}
        {layout.totalRow ? (
          <li className="col-span-4 mt-1 grid grid-cols-subgrid items-baseline border-t border-border px-1 pt-1">
            <span />
            <span className="text-muted-foreground">Total</span>
            <span className="text-end font-medium tabular-nums text-foreground">
              {layout.totalRow}
            </span>
            <span />
          </li>
        ) : null}
      </ul>
    </div>
  );
}

/* --------------------------------------------------------------- a scatter chart */

/** The dot that the pointer or the arrow keys are on, and where it is drawn. */
interface PointedDot {
  index: number;
  x: number;
  y: number;
}

function Dots({ chart, series, width, measure }: DrawingProps) {
  const dots = useMemo(() => scatterDots(chart), [chart]);
  const layout = useMemo(
    () => scatterLayout(chart, dots, width, measure),
    [chart, dots, width, measure],
  );
  const labelled = useMemo(() => new Set(layout.xLabels), [layout]);
  // The same function every time, so that pointing at a dot doesn't draw all of them
  // again.
  const shape = useCallback(
    ({ cx, cy, payload }: ScatterShapeProps) => (
      <Dot cx={cx} cy={cy} fill={series[(payload as DotView).series]?.color} />
    ),
    [series],
  );
  const [pointed, setPointed] = useState<PointedDot | null>(null);
  const { xTicks, yTicks } = layout;
  const dot = pointed ? dots[pointed.index] : undefined;
  const { min, max } = readoutWidth(layout.plotWidth);

  return (
    <div className="flex flex-col gap-1">
      <AxisTitle>{layout.yTitle}</AxisTitle>
      <div className="relative">
        <ChartContainer
          config={configOf(series)}
          className="aspect-auto w-full"
          style={{ height: SCATTER_HEIGHT }}
          initialDimension={{ width, height: SCATTER_HEIGHT }}
        >
          <ScatterChart margin={layout.margin}>
            <CartesianGrid />
            <YAxis
              type="number"
              dataKey="y"
              domain={[yTicks[0], yTicks[yTicks.length - 1]]}
              ticks={yTicks}
              tickFormatter={layout.formatY}
              width={layout.yAxisWidth}
              // A dot on the lowest or the highest number stays inside the chart.
              padding={{ top: DOT_INSET, bottom: DOT_INSET }}
              tick={{ fontSize: FONT_SIZE }}
              tickLine={false}
              tickSize={0}
              axisLine={false}
              tickMargin={LABEL_GAP}
              interval={0}
            />
            <XAxis
              type="number"
              dataKey="x"
              domain={[xTicks[0], xTicks[xTicks.length - 1]]}
              ticks={xTicks}
              padding={{ left: DOT_INSET, right: DOT_INSET }}
              // Every number has its line. Only those that fit have their label.
              tickFormatter={(tick: number) =>
                labelled.has(tick) ? layout.formatX(tick) : ""
              }
              tick={{ fontSize: FONT_SIZE }}
              tickLine={false}
              tickSize={0}
              axisLine={false}
              tickMargin={LABEL_GAP + 4}
              interval={0}
              height={24}
            />
            {/* One layer, in the order of the rows. A layer for each color would put
                the last color on top of the others, wherever dots lie close. */}
            <Scatter data={dots} shape={shape} isAnimationActive={false} />
            <DotPointer
              dots={dots}
              series={series}
              pointed={pointed?.index ?? null}
              onPoint={setPointed}
              label={`${chart.title}. Use the arrow keys to go from dot to dot.`}
            />
          </ScatterChart>
        </ChartContainer>
        {/* What the dot is, beside it. Read aloud when the arrow keys move on. */}
        <div
          aria-live="polite"
          className="pointer-events-none absolute z-10"
          style={
            pointed
              ? {
                  left: Math.min(Math.max(pointed.x, max / 2), width - max / 2),
                  transform: "translateX(-50%)",
                  ...(pointed.y > SCATTER_HEIGHT / 2
                    ? { bottom: SCATTER_HEIGHT - pointed.y + 12 }
                    : { top: pointed.y + 12 }),
                  minWidth: min,
                }
              : undefined
          }
        >
          {dot ? (
            <Readout
              // What names the dot: its row, or else its color.
              heading={dot.name ?? (series.length > 1 ? series[dot.series].name : null)}
              lines={dotLines(chart, series, dot)}
              room={layout.plotWidth}
              type={chart.type}
            />
          ) : null}
        </div>
      </div>
      <AxisTitle end>{layout.xTitle}</AxisTitle>
    </div>
  );
}

/** What a dot shows: its color, if its name is the heading, and its two numbers. */
function dotLines(chart: ResultChart, series: SeriesView[], dot: DotView): ReadoutLine[] {
  const color = series[dot.series];
  const numbers = [
    { key: "x", name: chart.x_label, value: formatValue(dot.x, chart.x_type) ?? EMPTY },
    {
      key: "y",
      name: chart.value_label ?? color.name,
      value: formatChartValue(chart, dot.y),
    },
  ];
  if (dot.name === null || series.length < 2) return numbers;
  return [{ key: "series", color: color.color, name: color.name }, ...numbers];
}

/**
 * A dot of 8 pixels, with a ring of the background so that two dots stay apart.
 *
 * The pointer goes through it. The chart draws its dots above the layer that follows
 * the pointer, so a dot would otherwise take the pointer away from that layer, and
 * pointing exactly at a dot would show nothing.
 */
function Dot({ cx, cy, fill }: { cx?: number; cy?: number; fill?: string }) {
  if (typeof cx !== "number" || typeof cy !== "number") return <g />;
  return (
    <circle
      cx={cx}
      cy={cy}
      r={4}
      fill={fill}
      stroke={SURFACE}
      strokeWidth={2}
      pointerEvents="none"
    />
  );
}

/**
 * Finds the dot that the pointer is closest to, so that nobody has to hit 8 pixels.
 * The arrow keys go from dot to dot, from left to right.
 */
function DotPointer({
  dots,
  series,
  pointed,
  onPoint,
  label,
}: {
  dots: DotView[];
  series: SeriesView[];
  pointed: number | null;
  onPoint: (dot: PointedDot | null) => void;
  label: string;
}) {
  const x = useXAxisScale();
  const y = useYAxisScale();
  const plot = usePlotArea();
  const places = useMemo(
    () =>
      x && y
        ? dots.map((dot) => ({ x: x(dot.x) ?? Number.NaN, y: y(dot.y) ?? Number.NaN }))
        : [],
    [dots, x, y],
  );
  if (!plot || places.length === 0) return null;

  const point = (index: number) => {
    if (index === (pointed ?? -1)) return;
    onPoint(index < 0 ? null : { index, ...places[index] });
  };
  const follow = (event: MouseEvent<SVGRectElement>) => {
    const box = event.currentTarget.ownerSVGElement?.getBoundingClientRect();
    if (!box) return;
    point(nearestDot(places, event.clientX - box.left, event.clientY - box.top));
  };
  const step = (event: KeyboardEvent<SVGRectElement>) => {
    const last = dots.length - 1;
    const from = pointed ?? -1;
    const to = {
      ArrowRight: Math.min(last, from + 1),
      ArrowLeft: Math.max(0, from - 1),
      Home: 0,
      End: last,
      Escape: -1,
    }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    point(to);
  };
  const at = pointed === null ? undefined : places[pointed];

  return (
    <g>
      {at && pointed !== null ? (
        <circle
          cx={at.x}
          cy={at.y}
          r={6}
          fill={series[dots[pointed].series]?.color}
          stroke="var(--foreground)"
          strokeWidth={1.5}
          pointerEvents="none"
        />
      ) : null}
      <rect
        x={plot.x}
        y={plot.y}
        width={plot.width}
        height={plot.height}
        fill="transparent"
        tabIndex={0}
        role="img"
        aria-label={label}
        className="outline-hidden focus-visible:stroke-ring"
        onMouseMove={follow}
        onMouseLeave={() => point(-1)}
        onFocus={() => point(pointed ?? 0)}
        onBlur={() => point(-1)}
        onKeyDown={step}
      />
    </g>
  );
}

/* ------------------------------------------------------------------ a histogram */

function Groups({ chart, rows, series, width, measure }: DrawingProps) {
  const layout = useMemo(
    () => histogramLayout(chart, rows, width, measure),
    [chart, rows, width, measure],
  );
  const data = useMemo(() => chartData(rows), [rows]);
  const { yTicks } = layout;
  const counted = series.slice(0, 1);

  return (
    <div className="flex flex-col gap-1">
      <AxisTitle>{layout.yTitle}</AxisTitle>
      <ChartContainer
        config={configOf(counted)}
        className="aspect-auto w-full"
        style={{ height: HISTOGRAM_HEIGHT }}
        initialDimension={{ width, height: HISTOGRAM_HEIGHT }}
      >
        <BarChart
          data={data}
          margin={layout.margin}
          // On each side of a bar, so two bars are 2 pixels apart.
          barCategoryGap={HISTOGRAM_GAP / 2}
        >
          <CartesianGrid vertical={false} />
          <YAxis
            type="number"
            domain={[yTicks[0], yTicks[yTicks.length - 1]]}
            ticks={yTicks}
            tickFormatter={layout.formatTick}
            width={layout.yAxisWidth}
            tick={{ fontSize: FONT_SIZE }}
            tickLine={false}
            tickSize={0}
            axisLine={false}
            tickMargin={LABEL_GAP}
            interval={0}
          />
          <XAxis
            type="category"
            dataKey="key"
            tick={false}
            tickLine={false}
            axisLine={false}
            interval={0}
            height={24}
          />
          <ChartTooltip
            isAnimationActive={false}
            filterNull={false}
            cursor={{ fill: "var(--muted)", fillOpacity: 0.6 }}
            content={({ active, label, payload }) => {
              const row = active ? rowAt(rows, label, payload) : undefined;
              return row ? (
                <Readout
                  heading={layout.ranges[rows.indexOf(row)]}
                  lines={seriesLines(chart, counted, row)}
                  room={layout.plotWidth}
                  type={chart.type}
                />
              ) : null;
            }}
          />
          {counted.map((item) => (
            <Bar
              key={item.key}
              dataKey={item.key}
              fill={item.color}
              // Round at the top, square where the bar stands.
              radius={[layout.radius, layout.radius, 0, 0]}
              isAnimationActive={false}
            />
          ))}
          <GroupLabels rows={rows} layout={layout} />
        </BarChart>
      </ChartContainer>
      <AxisTitle end>{layout.xTitle}</AxisTitle>
    </div>
  );
}

/** The numbers along the bottom: under the edge between two groups, where one ends. */
function GroupLabels({ rows, layout }: { rows: RowView[]; layout: HistogramLayout }) {
  const x = useXAxisScale();
  const plot = usePlotArea();
  if (!x || !plot) return null;
  const last = rows.length - 1;

  return (
    <g fontSize={FONT_SIZE} textAnchor="middle" className="fill-muted-foreground">
      {layout.xLabels.map(({ edge, text }) => {
        const at = layout.centred
          ? x(rows[edge]?.key, { position: "middle" })
          : edge > last
            ? x(rows[last]?.key, { position: "end" })
            : x(rows[edge]?.key, { position: "start" });
        if (at === undefined) return null;
        return (
          <text key={edge} x={at} y={plot.y + plot.height + LABEL_GAP + 4} dy="0.71em">
            {text}
          </text>
        );
      })}
    </g>
  );
}

/* ---------------------------------------------------------------- the read-out */

/** Find the row under the pointer. A row of gaps has no numbers to find it by. */
function rowAt(
  rows: RowView[],
  label: unknown,
  payload: ReadonlyArray<{ payload?: unknown }> | undefined,
): RowView | undefined {
  const entry = payload?.[0]?.payload as { key?: unknown } | undefined;
  return (
    rows.find((row) => row.key === entry?.key) ??
    rows.find((row) => row.key === label || row.at === label)
  );
}

interface ReadoutLine {
  key: string;
  /** The color of a series, as the same key as in the legend before its name. */
  color?: string;
  name: string;
  value?: string;
}

/** Every number at one place, each after the name of its color. */
function seriesLines(
  chart: ResultChart,
  series: SeriesView[],
  row: RowView,
): ReadoutLine[] {
  return series.map((item, index) => ({
    key: item.key,
    color: item.color,
    name: item.name,
    value: formatChartValue(chart, row.values[index]),
  }));
}

/** What the pointer is on: the place, and every number there. */
function Readout({
  heading,
  lines,
  room,
  type,
}: {
  heading: string | null;
  lines: ReadoutLine[];
  room: number;
  type: ChartType;
}) {
  const { min, max } = readoutWidth(room);
  return (
    <div
      className="grid gap-1.5 rounded-lg border border-border/50 bg-background px-2.5 py-1.5 text-xs shadow-xl"
      style={{ maxWidth: max, minWidth: min }}
    >
      {heading ? (
        <p className="wrap-break-word font-medium text-foreground">{heading}</p>
      ) : null}
      {lines.map((line) => (
        <div key={line.key} className="flex items-center gap-2">
          {line.color ? (
            <span
              aria-hidden
              className={cn("shrink-0", keyShape(type))}
              style={{ backgroundColor: line.color }}
            />
          ) : null}
          <span className="min-w-0 flex-1 wrap-break-word text-muted-foreground">
            {line.name}
          </span>
          {line.value !== undefined ? (
            <span className="shrink-0 font-medium text-foreground">{line.value}</span>
          ) : null}
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ measuring */

/** The width of the chart, also after the panel is made wider or narrower. */
function useWidth(element: HTMLElement | null): number {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      setWidth(Math.floor(entry.contentRect.width));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  return width;
}

/**
 * Measure text the way the chart draws it, so that a label is never wider than its
 * room. Before the page's font has loaded, a text can still become wider, so it counts
 * as a bit wider until then.
 */
function useMeasure(element: HTMLElement | null): Measure {
  const [fontLoaded, setFontLoaded] = useState(false);
  useEffect(() => {
    let current = true;
    void document.fonts.ready.then(() => {
      if (current) setFontLoaded(true);
    });
    return () => {
      current = false;
    };
  }, []);

  return useMemo(() => {
    const spare = fontLoaded ? 1.03 : 1.12;
    const context = element
      ? document.createElement("canvas").getContext("2d")
      : null;
    if (!element || !context) {
      return (text) => Math.ceil(text.length * FONT_SIZE * 0.62 * spare);
    }
    context.font = `${FONT_SIZE}px ${getComputedStyle(element).fontFamily}`;
    const known = new Map<string, number>();
    return (text) => {
      let width = known.get(text);
      if (width === undefined) {
        width = Math.ceil(context.measureText(text).width * spare) + 1;
        known.set(text, width);
      }
      return width;
    };
  }, [element, fontLoaded]);
}
