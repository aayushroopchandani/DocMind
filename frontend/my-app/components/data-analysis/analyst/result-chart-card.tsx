"use client";

import { useEffect, useMemo, useState } from "react";
import { ChartBar, ChartLine } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  XAxis,
  YAxis,
  usePlotArea,
  useXAxisScale,
  useYAxisScale,
} from "recharts";
import {
  ChartContainer,
  ChartTooltip,
  type ChartConfig,
} from "@/components/ui/chart";
import type {
  ExecutionChartResponse,
  ResultChart,
} from "@/lib/data-analysis/execution/execution-types";
import {
  FONT_SIZE,
  LABEL_GAP,
  LINE_HEIGHT,
  barLayout,
  chartData,
  chartRows,
  chartSeries,
  formatChartValue,
  lineLayout,
  readoutWidth,
  standsAlone,
  type BarLayout,
  type Measure,
  type RowView,
  type SeriesView,
} from "@/lib/data-analysis/execution/result-chart";
import { cn } from "@/lib/utils";

/**
 * The chart under the result table (P22).
 *
 * The backend has checked the chart and taken every number from the full result. This
 * only draws it. Bars are horizontal: the panel is 320 to 480 pixels wide, so names
 * need a column of their own, and under vertical bars they would overlap. A line runs
 * from left to right, with a gap where the table has no value.
 *
 * An answer can also have no chart and a reason that the user should hear, such as
 * "Pie charts aren't available yet." Then only that line is shown.
 */

interface Props {
  answer: ExecutionChartResponse;
}

export function ResultChartCard({ answer }: Props) {
  if (answer.chart) return <ChartCard chart={answer.chart} />;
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

const LINE_CHART_HEIGHT = 200;
/** What a point is drawn on, so that it stands out from a line that crosses it. */
const SURFACE = "var(--card)";

function ChartCard({ chart }: { chart: ResultChart }) {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const width = useWidth(box);
  const measure = useMeasure(box);
  const series = useMemo(() => chartSeries(chart), [chart]);
  const rows = useMemo(() => chartRows(chart), [chart]);
  const Icon = chart.type === "line" ? ChartLine : ChartBar;
  const Drawing = chart.type === "line" ? Lines : Bars;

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

/** Which color is which. A chart with one color has its heading for that. */
function Legend({ series, type }: { series: SeriesView[]; type: ResultChart["type"] }) {
  return (
    <ul className="flex flex-wrap gap-x-3 gap-y-1">
      {series.map((item) => (
        <li
          key={item.key}
          className="flex min-w-0 items-center gap-1.5 text-[11px] text-foreground"
        >
          <span
            aria-hidden
            className={cn(
              "shrink-0",
              type === "line" ? "h-0.5 w-3 rounded-full" : "size-2 rounded-[2px]",
            )}
            style={{ backgroundColor: item.color }}
          />
          <span className="min-w-0 wrap-break-word">{item.name}</span>
        </li>
      ))}
    </ul>
  );
}

interface DrawingProps {
  chart: ResultChart;
  rows: RowView[];
  series: SeriesView[];
  width: number;
  measure: Measure;
}

function configOf(series: SeriesView[]): ChartConfig {
  return Object.fromEntries(
    series.map((item) => [item.key, { label: item.name, color: item.color }]),
  );
}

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

  return (
    <ChartContainer
      config={configOf(series)}
      className="aspect-auto w-full"
      style={{ height: LINE_CHART_HEIGHT }}
      initialDimension={{ width, height: LINE_CHART_HEIGHT }}
    >
      <LineChart data={data} margin={layout.margin}>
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
          content={({ active, label, payload }) => (
            <Readout
              chart={chart}
              series={series}
              row={active ? rowAt(rows, label, payload) : undefined}
              room={layout.plotWidth}
            />
          )}
        />
        {series.map((item, index) => (
          <Line
            key={item.key}
            dataKey={item.key}
            type="linear"
            stroke={item.color}
            strokeWidth={2}
            strokeLinecap="round"
            strokeLinejoin="round"
            // An empty value is a gap. Joining its neighbours would draw a number
            // that isn't in the table.
            connectNulls={false}
            isAnimationActive={false}
            activeDot={{ r: 4, stroke: SURFACE, strokeWidth: 2 }}
            dot={({ cx, cy, index: at, key }) =>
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
              )
            }
          />
        ))}
      </LineChart>
    </ChartContainer>
  );
}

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
          content={({ active, label, payload }) => (
            <Readout
              chart={chart}
              series={series}
              row={active ? rowAt(rows, label, payload) : undefined}
              room={layout.plotWidth}
            />
          )}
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

/** What the pointer is on: the place, and every number there. */
function Readout({
  chart,
  series,
  row,
  room,
}: {
  chart: ResultChart;
  series: SeriesView[];
  row: RowView | undefined;
  room: number;
}) {
  if (!row) return null;
  const { min, max } = readoutWidth(room);
  return (
    <div
      className="grid gap-1.5 rounded-lg border border-border/50 bg-background px-2.5 py-1.5 text-xs shadow-xl"
      style={{ maxWidth: max, minWidth: min }}
    >
      <p className="wrap-break-word font-medium text-foreground">{row.label}</p>
      {series.map((item, index) => (
        <div key={item.key} className="flex items-center gap-2">
          <span
            aria-hidden
            className="h-0.5 w-3 shrink-0 rounded-full"
            style={{ backgroundColor: item.color }}
          />
          <span className="min-w-0 flex-1 wrap-break-word text-muted-foreground">
            {item.name}
          </span>
          <span className="shrink-0 font-medium text-foreground">
            {formatChartValue(chart, row.values[index])}
          </span>
        </div>
      ))}
    </div>
  );
}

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
