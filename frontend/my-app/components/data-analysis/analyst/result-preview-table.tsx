"use client";

import { useMemo } from "react";
import { Table2 } from "lucide-react";
import type { ExecutionPreviewResponse } from "@/lib/data-analysis/execution/execution-types";
import type { PlanColumn } from "@/lib/data-analysis/execution/execution-types";
import { buildPreviewTable } from "@/lib/data-analysis/execution/result-preview";
import { FullResultDialog } from "@/components/data-analysis/analyst/full-result-dialog";
import { ResultDownloadMenu } from "@/components/data-analysis/analyst/result-download-menu";
import { ResultGrid } from "@/components/data-analysis/analyst/result-grid";

/**
 * The first rows of the published result, and a sentence about the whole result.
 *
 * The sample is bounded server-side at twenty rows and four hundred cells, so
 * this renders all of it without virtualising — there is nothing here large
 * enough to need it. Wide results scroll inside their own container so the
 * analyst panel never scrolls sideways.
 *
 * Under the sample, the user can open the full result in a larger view, or download
 * it as a file (P23 in docs/known-problems.md).
 */

interface Props {
  preview: ExecutionPreviewResponse;
  /** The execution's schema, when it has been read; supplies labels and types. */
  schema?: readonly PlanColumn[];
  /** The run that the result belongs to. Without it, only the sample is shown. */
  runId?: string;
  /** The question that the result answers. A downloaded file is named after it. */
  question?: string;
}

const NO_SCHEMA: readonly PlanColumn[] = [];

export function ResultPreviewTable({
  preview,
  schema = NO_SCHEMA,
  runId,
  question = "",
}: Props) {
  // Formatting every cell is cheap at this size, but it is still pure work
  // proportional to the sample, and the sample only changes when a new result
  // is published.
  const table = useMemo(
    () => buildPreviewTable(preview.preview, schema),
    [preview.preview, schema],
  );

  if (table.columns.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-border/80 p-3">
        <p className="text-xs text-muted-foreground">
          The result has no columns to show.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      {table.sentence ? (
        <p className="wrap-break-word text-sm leading-relaxed text-foreground">
          {table.sentence}
        </p>
      ) : null}

      <div className="rounded-lg border border-border bg-card/60">
        <div className="flex items-center gap-1.5 border-b border-border px-3 py-2">
          <Table2 className="size-3.5 shrink-0 text-[color:var(--accent-cyan)]" />
          <p className="min-w-0 flex-1 truncate text-xs font-medium text-foreground">
            Result
          </p>
          <p className="shrink-0 text-[11px] text-muted-foreground">
            {table.summary}
          </p>
        </div>

        <div className="max-h-72 overflow-auto">
          <ResultGrid columns={table.columns} rows={table.rows} />
        </div>

        {runId && table.totalRows > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-border px-2 py-1.5">
            {/* A new result starts with no rows read, so it gets a view of its own. */}
            <FullResultDialog
              key={`${preview.execution_id}:${preview.content_hash ?? ""}`}
              runId={runId}
              question={question}
              contentHash={preview.content_hash}
              schema={schema}
              totalRows={table.totalRows}
              truncated={table.truncated}
            />
            <ResultDownloadMenu runId={runId} question={question} />
          </div>
        ) : null}
      </div>
    </div>
  );
}
