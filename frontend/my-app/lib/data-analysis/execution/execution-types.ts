/**
 * The shape of a finished execution, mirrored from the backend (Phase 9.14.1).
 *
 * These interfaces track `ExecutionView`, `ExecutionStageView` and the preview
 * models in `backend/apis/analysis_executions.py`. Mirroring by hand across two
 * languages drifts silently — the run type in `analysis-types.ts` had fallen
 * fifteen fields behind before this was written — so
 * `backend/tests/test_analysis_client_contract.py` reads this file and asserts
 * every interface matches the API's published schema.
 *
 * That test parses top-level fields at two-space indent, which is why nothing
 * here uses an inline nested object: each nested shape is its own named type.
 *
 * Deliberately absent, because the API does not send them: the execution key,
 * recipe hash, input signatures, fencing token, worker id and blob references.
 * They are how an execution is addressed and resumed on the server; a client
 * addresses a run.
 */

import type { AnalysisRun } from "@/lib/data-analysis/analysis-types";

export type ExecutionStatus =
  | "reserved"
  | "running"
  | "paused"
  | "succeeded"
  | "failed"
  | "cancelled";

export type ExecutionStageStatus = "pending" | "completed" | "failed";

export type PlanDataType =
  | "string"
  | "integer"
  | "decimal"
  | "currency"
  | "percentage"
  | "date"
  | "datetime"
  | "period"
  | "boolean"
  | "category";

export interface PlanColumn {
  key: string;
  label: string;
  data_type: PlanDataType;
  unit: string | null;
  nullable: boolean;
}

/** Bounded counters. Safe to poll and safe to render; never row data. */
export interface ExecutionMetrics {
  input_rows: number;
  output_rows: number;
  output_columns: number;
  output_bytes: number;
  stages_completed: number;
  stages_reused: number;
  duration_ms: number;
  /** Rows that a top 3 left out, although they are equal to number 3. */
  tied_rows: number;
}

/** One logical stage. The checkpoint that lets a worker resume is not sent. */
export interface ExecutionStageView {
  stage_id: string;
  step_ids: string[];
  status: ExecutionStageStatus;
  input_rows: number;
  output_rows: number;
  output_columns: number;
  duration_ms: number;
}

export interface ExecutionView {
  execution_id: string;
  run_id: string;
  plan_id: string;
  plan_hash: string;
  status: ExecutionStatus;
  engine_version: string;
  semantics_version: string;
  current_stage_id: string | null;
  stages: ExecutionStageView[];
  /** True once a result bundle is published, so a preview can be fetched. */
  has_result: boolean;
  result_content_hash: string | null;
  result_columns: PlanColumn[];
  metrics: ExecutionMetrics;
  failure_code: string | null;
  failure_message: string | null;
  warnings: string[];
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
}

export interface ExecutionResponse {
  execution: ExecutionView;
  run: AnalysisRun;
}

/**
 * Some words of the sentence above the table, or a value from the table.
 *
 * A value has the data type of its column, so it's written like the table. Words
 * have none.
 */
export interface SentencePart {
  value: string | number | boolean | null;
  data_type: PlanDataType | null;
}

/**
 * A bounded sample of the result.
 *
 * `rows` is keyed by column key and capped server-side; `truncated` says the
 * result has more rows than the sample shows. `sentence` is about all of them. It's
 * empty if there is nothing useful to say, and for a result from before P21. A backend
 * that is older than this page doesn't send it at all.
 */
export interface ResultPreview {
  row_count: number;
  preview_row_count: number;
  truncated: boolean;
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
  sentence?: SentencePart[];
}

export interface ExecutionPreviewResponse {
  execution_id: string;
  /** The result's content hash, so a sample can be tied to the result it came from. */
  content_hash: string | null;
  preview: ResultPreview;
}

/**
 * Some rows of the full result, written like the sample (P23).
 *
 * The sample stops at 20 rows. The page asks for these when the user opens the whole
 * result. Text that was cut ends with "…". Only the file has all of it.
 */
export interface ResultRowsPage {
  /** The size of the whole result. */
  row_count: number;
  /** The place of the first of these rows in the result. The first row is 0. */
  offset: number;
  /** Where the next rows start, or `null` after the last one. */
  next_offset: number | null;
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
}

export interface ExecutionRowsResponse {
  execution_id: string;
  /** The result that the rows were read from, so they can be tied to its sample. */
  content_hash: string | null;
  page: ResultRowsPage;
}

/** One color of a chart: a number column, or one value of the column that splits it. */
export interface ChartSeries {
  /** The label of a column, or a value from the table. */
  name: string | number | boolean | null;
  /** A value has the data type of its column, so it's written like the table. */
  data_type: PlanDataType | null;
}

/** One place along the bottom of a line chart, or one group of bars. */
export interface ChartPoint {
  /** The label, as the table has it. `null` is an empty cell. */
  x: string | number | boolean | null;
  /** Where a line chart puts it: 0, 1, 2 for months, or the real distance in days. */
  at: number;
  /** One number for each color. `null` is a gap, never a 0. */
  values: Array<number | null>;
}

/**
 * The chart under the result table (P22).
 *
 * The backend has checked it and taken every number from the full result, so the page
 * calculates nothing. `notes` say what the chart leaves out, such as "The 20 highest
 * of 45."
 */
export interface ResultChart {
  type: "bar" | "line";
  title: string;
  x_label: string;
  x_type: PlanDataType;
  value_type: PlanDataType;
  value_unit: string | null;
  series: ChartSeries[];
  points: ChartPoint[];
  notes: string[];
}

export interface ExecutionChartResponse {
  execution_id: string;
  /** The result that the chart was drawn from, so it can be tied to its table. */
  content_hash: string | null;
  /** `null` if this answer has no chart. */
  chart: ResultChart | null;
  /** Why not, if the user should hear it: "Pie charts aren't available yet." */
  reason: string | null;
}

/** Statuses from which no further execution work will happen. */
const TERMINAL_EXECUTION_STATUSES: ReadonlySet<ExecutionStatus> = new Set([
  "succeeded",
  "failed",
  "cancelled",
]);

export function isExecutionTerminal(execution: ExecutionView): boolean {
  return TERMINAL_EXECUTION_STATUSES.has(execution.status);
}

/**
 * Whether a preview can be fetched for this execution.
 *
 * `has_result` alone is the honest test: the preview endpoint answers 409 for
 * an execution that has not published, so asking first avoids a round trip
 * that is guaranteed to fail.
 */
export function hasReadableResult(execution: ExecutionView): boolean {
  return execution.status === "succeeded" && execution.has_result;
}
