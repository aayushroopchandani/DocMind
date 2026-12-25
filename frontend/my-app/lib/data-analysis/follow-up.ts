/**
 * Follow-up questions, such as "now only North" (P23 in docs/known-problems.md).
 *
 * A follow-up question names the answer that it builds on. The backend then reads it
 * together with the earlier questions of that thread, and calculates the answer from
 * the sheet again.
 *
 * The link is only on because of something that the user did in this panel: they
 * clicked "Ask a follow-up" under an answer, or they just sent a follow-up question,
 * so its answer goes on with the thread. While it is on, it is shown above the
 * question box, with a button that drops it.
 *
 * It goes off by itself when the user opens another worksheet or another answer. A
 * link that stays on unseen could carry "only North" into a question about other data.
 * So an answer from the history, or after the page was loaded again, starts without
 * it.
 *
 * Kept out of the components so that it can be checked on its own
 * (`npm run verify:analyst-panel`).
 */

import type { AnalysisRun } from "@/lib/data-analysis/analysis-types";

type AskedRun = Pick<
  AnalysisRun,
  | "run_id"
  | "prompt"
  | "status"
  | "outcome"
  | "active_artifact_id"
  | "follows_run_id"
  | "earlier_prompts"
>;

/** The answer that the next question builds on. */
export interface FollowedAnswer {
  runId: string;
  /** The question that it answers. */
  question: string;
}

/** What is open in the workspace right now. */
export interface OpenSheet {
  /** The open workbook, as the workspace names it. */
  artifactId: string | null;
  /** The worksheet of it that the user is on. */
  worksheetName: string | null;
}

/**
 * The link that the user made: the run that was on the screen, and the worksheet that
 * was open. It only counts while both are still the same.
 */
export interface FollowUpLink {
  runId: string;
  worksheetName: string | null;
}

/** Whether a run ended with an answer that another question can build on. */
export function hasAnswer(run: Pick<AnalysisRun, "status" | "outcome">): boolean {
  return run.status === "succeeded" && run.outcome === "completed";
}

/**
 * Whether a run is about the workbook that is open now. The next question is answered
 * from what is open, so an answer about something else is not built on.
 */
function isAboutTheOpenWorkbook(
  run: Pick<AnalysisRun, "active_artifact_id">,
  open: OpenSheet,
): boolean {
  return run.active_artifact_id !== null && run.active_artifact_id === open.artifactId;
}

/** The questions that a follow-up question builds on, oldest first. */
export function earlierQuestions(
  run: Pick<AnalysisRun, "earlier_prompts">,
): string[] {
  return run.earlier_prompts ?? [];
}

/**
 * The answer that the next question follows, or `null` if it is a new question.
 *
 * `run` is the one on the screen. If it has no answer, because it failed or needs a
 * clearer question, the next question takes its place: it follows the same answer as
 * that one did.
 */
export function followedAnswer(
  run: AskedRun | null,
  open: OpenSheet,
  link: FollowUpLink | null,
): FollowedAnswer | null {
  if (run === null || !isAboutTheOpenWorkbook(run, open)) return null;
  if (link?.runId !== run.run_id || link.worksheetName !== open.worksheetName) {
    return null;
  }
  if (hasAnswer(run)) return { runId: run.run_id, question: run.prompt };
  const followed = run.follows_run_id ?? null;
  const earlier = earlierQuestions(run);
  if (followed === null || earlier.length === 0) return null;
  return { runId: followed, question: earlier[earlier.length - 1] };
}

/** Whether to offer "Ask a follow-up" under the answer on the screen. */
export function canStartFollowUp(
  run: AskedRun | null,
  open: OpenSheet,
  link: FollowUpLink | null,
): boolean {
  return (
    run !== null &&
    hasAnswer(run) &&
    isAboutTheOpenWorkbook(run, open) &&
    followedAnswer(run, open, link) === null
  );
}

/**
 * The line above a follow-up question that says what it builds on:
 * "Follow-up to: Compare sales by region → now only North". `null` for a new question.
 */
export function followUpLine(
  run: Pick<AnalysisRun, "earlier_prompts">,
): string | null {
  const earlier = earlierQuestions(run);
  return earlier.length > 0 ? `Follow-up to: ${earlier.join(" → ")}` : null;
}
