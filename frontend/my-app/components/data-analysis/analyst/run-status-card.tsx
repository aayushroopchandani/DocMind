"use client";

import { useState } from "react";
import { Pencil, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { AnalysisRun } from "@/lib/data-analysis/analysis-types";
import { followUpLine } from "@/lib/data-analysis/follow-up";
import {
  canTryAgain,
  needsAnotherQuestion,
  runStatusLabel,
  stopReasons,
} from "@/lib/data-analysis/run-status";
import { cn } from "@/lib/utils";

interface Props {
  run: AnalysisRun;
  onEditQuestion: (question: string) => void;
  onTryAgain: () => Promise<void>;
}

/**
 * The question, how far the agent is and, if it stopped, why and what to do next.
 *
 * Everything comes from the saved run, so a run from the history looks the same.
 */
export function RunStatusCard({ run, onEditQuestion, onTryAgain }: Props) {
  const [starting, setStarting] = useState(false);
  const failed = run.status === "failed";
  // A follow-up question is read together with the earlier ones, so they are shown.
  const builtOn = followUpLine(run);

  const tryAgain = async () => {
    setStarting(true);
    try {
      await onTryAgain();
    } finally {
      setStarting(false);
    }
  };

  return (
    <div
      className={cn(
        "rounded-lg border p-2.5",
        failed
          ? "border-destructive/40 bg-destructive/5"
          : "border-border/70 bg-muted/20",
      )}
    >
      {builtOn ? (
        <p
          className="mb-1 line-clamp-3 text-[11px] leading-relaxed text-muted-foreground"
          title={builtOn}
        >
          {builtOn}
        </p>
      ) : null}
      <p className="line-clamp-2 text-xs font-medium text-foreground">
        {run.prompt}
      </p>
      <div role="status">
        <p
          className={cn(
            "mt-1 text-[11px]",
            failed ? "font-medium text-destructive" : "text-muted-foreground",
          )}
        >
          {runStatusLabel(run)}
        </p>
        {stopReasons(run).map((reason) => (
          <p key={reason} className="mt-1.5 text-xs leading-relaxed text-foreground">
            {reason}
          </p>
        ))}
      </div>
      {failed || needsAnotherQuestion(run) ? (
        <div className="mt-2.5 flex items-center gap-1.5">
          {canTryAgain(run) ? (
            <Button size="xs" disabled={starting} onClick={() => void tryAgain()}>
              <RotateCcw data-icon="inline-start" /> Try again
            </Button>
          ) : null}
          <Button
            size="xs"
            variant="outline"
            onClick={() => onEditQuestion(run.prompt)}
          >
            <Pencil data-icon="inline-start" /> Edit question
          </Button>
        </div>
      ) : null}
    </div>
  );
}
