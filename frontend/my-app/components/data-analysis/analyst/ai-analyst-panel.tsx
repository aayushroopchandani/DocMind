"use client";

import { useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { CornerDownRight, PanelRightClose, ShieldCheck, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  canStartFollowUp,
  followedAnswer,
  type FollowUpLink,
  type OpenSheet,
} from "@/lib/data-analysis/follow-up";
import type {
  AnalysisPrivacyMode,
  AnalystMode,
  AnalystRequestContext,
} from "@/lib/data-analysis/types";
import { useSheetSuggestions } from "@/lib/data-analysis/use-sheet-suggestions";
import { activeArtifact } from "@/lib/data-analysis/workspace-state";
import { AnalystComposer } from "@/components/data-analysis/analyst/analyst-composer";
import { ExecutionProgressCard } from "@/components/data-analysis/analyst/execution-progress-card";
import { ProposedActionCard } from "@/components/data-analysis/analyst/proposed-action-card";
import { ResultChartCard } from "@/components/data-analysis/analyst/result-chart-card";
import { ResultPreviewTable } from "@/components/data-analysis/analyst/result-preview-table";
import { RunNotes } from "@/components/data-analysis/analyst/run-notes";
import { RunStatusCard } from "@/components/data-analysis/analyst/run-status-card";
import { useWorkspace } from "@/components/data-analysis/workspace-provider";
import { cn } from "@/lib/utils";
import { useAnalysisRuns } from "@/components/data-analysis/analysis-run-provider";

const MODES: Array<{ value: AnalystMode; label: string }> = [
  { value: "ask", label: "Ask" },
  { value: "analyse", label: "Analyse" },
  { value: "edit", label: "Edit" },
];

const PRIVACY_MODES: Array<{
  value: AnalysisPrivacyMode;
  label: string;
  description: string;
}> = [
  {
    value: "standard",
    label: "Standard",
    description: "Send bounded, non-sensitive examples after redaction.",
  },
  {
    value: "schema_only",
    label: "Schema only",
    description: "Send column types and statistics without example values.",
  },
  {
    value: "local_only",
    label: "Local data",
    description: "Keep all dataset values out of external model payloads.",
  },
];

const SHEET_INTRO =
  "The analyst snapshots your selection, validates a typed plan and asks before risky edits.";

const INTRO: Record<
  "spreadsheet" | "pdf" | "none",
  { heading: string; text: ReactNode }
> = {
  spreadsheet: {
    heading: "Ask questions about the active spreadsheet",
    text: SHEET_INTRO,
  },
  pdf: {
    heading: "Questions about PDFs don't work here yet",
    text: (
      <>
        For now, the analyst only works with spreadsheets. To ask about a PDF, use{" "}
        <Link href="/chat" className="text-foreground underline underline-offset-2">
          Chat with PDF
        </Link>
        .
      </>
    ),
  },
  none: { heading: "Open a spreadsheet to start analysing", text: SHEET_INTRO },
};

interface AiAnalystPanelProps {
  onCollapse?: () => void;
}

/**
 * Right panel for durable analysis runs, typed plans, approval, and privacy.
 */
export function AiAnalystPanel({ onCollapse }: AiAnalystPanelProps) {
  const { state, actions } = useWorkspace();
  const runs = useAnalysisRuns();
  const suggestions = useSheetSuggestions();
  const [draft, setDraft] = useState("");
  const questionRef = useRef<HTMLTextAreaElement>(null);
  const editQuestion = (question: string) => {
    setDraft(question);
    questionRef.current?.focus();
  };

  const artifact = activeArtifact(state);
  const activeType = artifact?.type;
  const surface =
    activeType === "pdf" || activeType === "spreadsheet" ? activeType : "none";

  // A follow-up question builds on an answer (P23 in docs/known-problems.md). The
  // user starts it under an answer, and can drop it above the question box. It
  // also goes off when they open another worksheet or another answer.
  const [followUpLink, setFollowUpLink] = useState<FollowUpLink | null>(null);
  const shownRun = runs.activeRun;
  const openSheet: OpenSheet = {
    artifactId: artifact?.id ?? null,
    worksheetName: state.analystContext.worksheetName,
  };
  const followUp = followedAnswer(shownRun, openSheet, followUpLink);
  const startFollowUp = () => {
    if (!shownRun) return;
    setFollowUpLink({
      runId: shownRun.run_id,
      worksheetName: openSheet.worksheetName,
    });
    questionRef.current?.focus();
  };
  const dropFollowUp = () => {
    setFollowUpLink(null);
    questionRef.current?.focus();
  };
  const send = async (request: AnalystRequestContext) => {
    const run = await runs.submit(request);
    if (run) {
      // The answer to a follow-up question goes on with the thread. Any other
      // question starts without a link.
      setFollowUpLink(
        request.followsRunId
          ? {
              runId: run.run_id,
              worksheetName: request.spreadsheet?.worksheetName ?? null,
            }
          : null,
      );
    }
    return run;
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border px-3">
        <span className="ai-avatar inline-flex size-6 shrink-0 items-center justify-center rounded-md">
          <Sparkles className="size-3.5" />
        </span>
        <h2 className="min-w-0 flex-1 truncate text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          AI Analyst
        </h2>
        <div
          role="radiogroup"
          aria-label="Analyst mode"
          className="flex items-center rounded-lg border border-border bg-card/60 p-0.5"
        >
          {MODES.map((mode) => (
            <button
              key={mode.value}
              type="button"
              role="radio"
              aria-checked={state.analystMode === mode.value}
              onClick={() => actions.setAnalystMode(mode.value)}
              className={cn(
                "rounded-md px-2 py-0.5 text-[11px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/50",
                state.analystMode === mode.value
                  ? "bg-muted text-foreground"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {mode.label}
            </button>
          ))}
        </div>
        {onCollapse ? (
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label="Collapse AI analyst"
                  onClick={onCollapse}
                >
                  <PanelRightClose />
                </Button>
              }
            />
            <TooltipContent>Collapse</TooltipContent>
          </Tooltip>
        ) : null}
      </div>

      <ScrollArea className="min-h-0 flex-1">
        <div className="flex flex-col gap-4 p-3">
          <div className="flex flex-col items-center px-2 pt-8 text-center animate-in fade-in duration-300">
            <span className="ai-avatar inline-flex size-10 items-center justify-center rounded-xl">
              <Sparkles className="size-5" />
            </span>
            <p className="mt-3 text-sm font-medium text-foreground">
              {INTRO[surface].heading}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              {INTRO[surface].text}
            </p>
            {suggestions?.length === 0 ? (
              <p className="mt-4 text-xs leading-relaxed text-muted-foreground">
                Put a name above each column, such as Region and Sales, to see example
                questions here.
              </p>
            ) : null}
            <div className="mt-4 flex flex-wrap justify-center gap-1.5">
              {suggestions?.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  onClick={() => editQuestion(suggestion)}
                  className="rounded-full border border-border bg-card/60 px-2.5 py-1 text-xs text-muted-foreground outline-none transition-colors hover:border-[color:var(--accent-cyan)]/40 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/50"
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>

          <fieldset className="rounded-lg border border-border/70 bg-card/40 p-2.5">
            <legend className="flex items-center gap-1.5 px-1 text-[11px] font-medium text-muted-foreground">
              <ShieldCheck className="size-3.5" />
              Dataset privacy
            </legend>
            <div className="mt-1 grid grid-cols-3 gap-1" role="radiogroup" aria-label="Dataset privacy mode">
              {PRIVACY_MODES.map((mode) => (
                <button
                  key={mode.value}
                  type="button"
                  role="radio"
                  aria-checked={state.analysisPrivacyMode === mode.value}
                  title={mode.description}
                  onClick={() => actions.setAnalysisPrivacyMode(mode.value)}
                  className={cn(
                    "rounded-md border px-1.5 py-1 text-[10px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/50",
                    state.analysisPrivacyMode === mode.value
                      ? "border-[color:var(--accent-cyan)]/50 bg-muted text-foreground"
                      : "border-transparent text-muted-foreground hover:border-border hover:text-foreground",
                  )}
                >
                  {mode.label}
                </button>
              ))}
            </div>
            <p className="mt-1.5 text-[10px] leading-relaxed text-muted-foreground">
              {PRIVACY_MODES.find((mode) => mode.value === state.analysisPrivacyMode)?.description}
            </p>
          </fieldset>

          {runs.activeRun ? (
            <RunStatusCard
              run={runs.activeRun}
              onEditQuestion={editQuestion}
              onTryAgain={() => runs.resumeAsNew()}
            />
          ) : null}
          <RunNotes run={runs.activeRun} />
          <ProposedActionCard
            run={runs.activeRun}
            plan={runs.activePlan}
            onApprove={runs.approvePlan}
            onReject={() => runs.rejectPlan("other")}
          />
          <ExecutionProgressCard
            progress={runs.executionProgress}
            execution={runs.execution}
          />
          {runs.executionPreview ? (
            <ResultPreviewTable
              preview={runs.executionPreview}
              schema={runs.execution?.result_columns}
              runId={runs.activeRun?.run_id}
              question={runs.activeRun?.prompt}
            />
          ) : null}
          {/* Only under its own table. The chart of another result is worse than none. */}
          {runs.executionPreview &&
          runs.executionChart?.content_hash === runs.executionPreview.content_hash ? (
            <ResultChartCard answer={runs.executionChart} />
          ) : null}
          {canStartFollowUp(shownRun, openSheet, followUpLink) ? (
            <div>
              <Button size="xs" variant="outline" onClick={startFollowUp}>
                <CornerDownRight data-icon="inline-start" /> Ask a follow-up
              </Button>
            </div>
          ) : null}
        </div>
      </ScrollArea>

      <AnalystComposer
        draft={draft}
        onDraftChange={setDraft}
        onSubmit={send}
        pending={runs.submitting}
        textareaRef={questionRef}
        followUp={followUp}
        onDropFollowUp={dropFollowUp}
      />
    </div>
  );
}
