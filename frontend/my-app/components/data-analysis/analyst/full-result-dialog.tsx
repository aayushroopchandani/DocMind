"use client";

import { useEffect, useRef, useState } from "react";
import { LoaderCircle, Maximize2, Rows3 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { AnalysisApiError } from "@/lib/data-analysis/api-client";
import { getRunExecutionRows } from "@/lib/data-analysis/execution/execution-api";
import type { PlanColumn } from "@/lib/data-analysis/execution/execution-types";
import {
  addRows,
  canShowMore,
  describeFullResult,
  resultProblem,
  type FullResult,
} from "@/lib/data-analysis/execution/full-result";
import { formatCount } from "@/lib/data-analysis/format";
import { ResultDownloadMenu } from "@/components/data-analysis/analyst/result-download-menu";
import { ResultGrid } from "@/components/data-analysis/analyst/result-grid";

/**
 * The button under the sample that opens the full result, and the larger view itself
 * (P23 in docs/known-problems.md).
 *
 * The sample stops at 20 rows. This reads the stored result some rows at a time: the
 * first ones when the view opens, the next ones when the user asks for more. It stops
 * at about 40,000 cells, because more of them make the page slow. The file has every
 * row.
 *
 * The rows are only read once the user opens the view. They stay while the answer is
 * on the screen, so opening it again costs nothing.
 */

interface Props {
  runId: string;
  /** The question that the result answers. */
  question: string;
  /** The result whose sample is on the screen. The rows must come from the same one. */
  contentHash: string | null;
  /** The execution's schema, when it has been read; supplies labels and types. */
  schema: readonly PlanColumn[];
  /** How many rows the whole result has. */
  totalRows: number;
  /** Whether the sample leaves rows out. If not, this is only a larger view. */
  truncated: boolean;
}

export function FullResultDialog({
  runId,
  question,
  contentHash,
  schema,
  totalRows,
  truncated,
}: Props) {
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<FullResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);

  // Stop reading when the answer leaves the screen.
  useEffect(() => () => request.current?.abort(), []);

  const load = async (offset: number) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setProblem(null);
    try {
      const response = await getRunExecutionRows(runId, {
        offset,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (
        contentHash !== null &&
        response.content_hash !== null &&
        response.content_hash !== contentHash
      ) {
        // Rows of another result under these would be worse than no rows.
        setProblem("This result has changed. Open the answer again.");
        return;
      }
      setResult((current) => addRows(current, response.page, schema));
    } catch (error) {
      if (controller.signal.aborted) return;
      const known = error instanceof AnalysisApiError ? error : null;
      setProblem(resultProblem("rows", known?.status ?? null, known?.message));
    } finally {
      if (request.current === controller) setLoading(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next && result === null && !loading) void load(0);
      }}
    >
      <DialogTrigger render={<Button variant="ghost" size="xs" />}>
        {truncated ? (
          <Rows3 data-icon="inline-start" />
        ) : (
          <Maximize2 data-icon="inline-start" />
        )}
        {truncated ? `Show all ${formatCount(totalRows)} rows` : "Larger view"}
      </DialogTrigger>

      {/* As wide as its table needs, but never wider than the window. */}
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-fit min-w-[min(32rem,calc(100%-2rem))] flex-col gap-3 sm:max-w-[min(64rem,calc(100%-2rem))]">
        <DialogHeader className="pr-8">
          <DialogTitle>Result</DialogTitle>
          <DialogDescription className="line-clamp-2 wrap-break-word">
            {question}
          </DialogDescription>
        </DialogHeader>

        {result ? (
          <div
            role="region"
            aria-label="All rows of the result"
            tabIndex={0}
            className="min-h-0 flex-1 overflow-auto rounded-lg border border-border outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            <ResultGrid
              columns={result.columns}
              rows={result.rows}
              headClassName="bg-popover"
              cellClassName="max-w-96"
            />
          </div>
        ) : (
          <div className="flex h-40 items-center justify-center rounded-lg border border-dashed border-border/80 px-4 text-center">
            {problem ? (
              <p role="alert" className="text-xs text-destructive">
                {problem}
              </p>
            ) : (
              <LoaderCircle
                aria-label="Loading the rows"
                className="size-4 animate-spin text-muted-foreground"
              />
            )}
          </div>
        )}

        {result && problem ? (
          <p role="alert" className="text-xs text-destructive">
            {problem}
          </p>
        ) : null}

        <div className="flex flex-wrap items-center justify-end gap-2">
          <p
            role="status"
            className="min-w-0 flex-1 basis-40 text-xs leading-relaxed text-muted-foreground"
          >
            {result ? describeFullResult(result) : null}
          </p>
          {problem && !loading ? (
            <Button
              size="sm"
              variant="outline"
              onClick={() => void load(result?.rows.length ?? 0)}
            >
              Try again
            </Button>
          ) : null}
          {result && !problem && canShowMore(result) ? (
            <Button
              size="sm"
              variant="outline"
              disabled={loading}
              onClick={() => void load(result.rows.length)}
            >
              {loading ? (
                <LoaderCircle data-icon="inline-start" className="animate-spin" />
              ) : null}
              Show more rows
            </Button>
          ) : null}
          <ResultDownloadMenu runId={runId} question={question} size="sm" />
        </div>
      </DialogContent>
    </Dialog>
  );
}
