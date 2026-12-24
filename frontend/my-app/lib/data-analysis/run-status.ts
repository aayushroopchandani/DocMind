import type {
  AnalysisRun,
  AnalysisRunPhase,
} from "@/lib/data-analysis/analysis-types";

type RunState = Pick<AnalysisRun, "status" | "phase" | "outcome">;

const WORKING_ON: Record<AnalysisRunPhase, string> = {
  context_resolution: "Reading your data",
  evidence_preparation: "Reading your data",
  requirements: "Understanding the question",
  normalization: "Preparing your data",
  planning: "Making a plan",
  plan_validation: "Checking the plan",
  approval: "Waiting for approval",
  execution: "Calculating",
  result_validation: "Checking the result",
  proposal: "Preparing the change",
  application: "Changing the sheet",
  completed: "Finishing",
};

/** What a waiting run waits for. In any other phase, it needs a clearer question. */
const WAITING_FOR: Partial<Record<AnalysisRunPhase, string>> = {
  approval: "Waiting for approval",
  execution: "Queued",
  proposal: "Waiting for the sheet",
  application: "Waiting for the sheet",
};

/** How a run ended, if there is more to say than "Completed". */
const ENDED_AS: Record<string, string> = {
  plan_ready: "Plan ready",
  rejected: "Rejected",
  unanswerable: "No answer found",
};

/** The status of a run in plain words, for every place that shows one. */
export function runStatusLabel(run: RunState): string {
  switch (run.status) {
    case "created":
      return "Starting";
    case "active":
      return WORKING_ON[run.phase];
    case "waiting":
      return WAITING_FOR[run.phase] ?? "Needs more detail";
    case "paused":
      return "Paused";
    case "succeeded":
      return ENDED_AS[run.outcome ?? ""] ?? "Completed";
    case "failed":
      return "Failed";
    case "cancelled":
      return "Cancelled";
    case "expired":
      return "Expired";
  }
}

/** Whether the agent is still busy with the run, or will be after a pause. */
export function isWorking(run: Pick<AnalysisRun, "status">): boolean {
  return ["created", "active", "paused"].includes(run.status);
}

/** Whether the run stopped because of the question, so the user has to ask again. */
export function needsAnotherQuestion(run: RunState): boolean {
  return (
    (run.status === "waiting" && !(run.phase in WAITING_FOR)) ||
    (run.status === "succeeded" && run.outcome === "unanswerable")
  );
}

/** Warnings that say why the agent stopped. */
const STOPPED_BY = new Set(["needs_more_detail", "planner_cannot_answer"]);

/** Warnings about the answer. The remaining ones are about the pipeline itself. */
const ABOUT_THE_ANSWER = new Set([
  "empty_result",
  "fixed_amount_per_row",
  "identical_rows",
  "mixed_units",
  "odd_cells",
  "tied_rows",
  "rows_below_empty_row",
  "sheet_not_changed",
  "sheet_table_left_out",
  "total_rows_left_out",
  "unclear_dates",
  "unclear_numbers",
]);

/** Why a run ended without an answer, in the words that the backend saved. */
export function stopReasons(
  run: Pick<AnalysisRun, "status" | "errors_summary" | "warnings_summary">,
): string[] {
  const issues =
    run.status === "failed"
      ? run.errors_summary
      : run.warnings_summary.filter((warning) => STOPPED_BY.has(warning.code));
  return [...new Set(issues.map((issue) => issue.message))];
}

/** What the user should know about an answer, such as identical rows. */
export function answerNotes(
  run: Pick<AnalysisRun, "status" | "warnings_summary">,
): string[] {
  if (run.status === "failed") return [];
  const notes = run.warnings_summary.filter((warning) =>
    ABOUT_THE_ANSWER.has(warning.code),
  );
  return [...new Set(notes.map((note) => note.message))];
}

/** Whether asking the same question again can help, such as after a busy AI service. */
export function canTryAgain(
  run: Pick<AnalysisRun, "status" | "errors_summary">,
): boolean {
  return (
    run.status === "failed" && run.errors_summary.some((error) => error.retryable)
  );
}
